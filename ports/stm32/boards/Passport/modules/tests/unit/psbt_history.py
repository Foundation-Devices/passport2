# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

import common
import gc
import history
import pages
import stash
import trezorcrypto
import uasyncio as asyncio
from uio import BytesIO
from ustruct import pack
from ubinascii import b2a_base64, unhexlify

from constants import PSBT_MAX_INPUTS
from exceptions import FatalPSBTIssue, IncorrectUTXOAmount
from flows import ClearUTXOCacheFlow, SignPsbtCommonFlow
from passport import mem
from history import OutptValueCache as Cache
from psbt import psbtInputProxy, psbtObject
from public_constants import PSBT_IN_BIP32_DERIVATION, PSBT_IN_WITNESS_UTXO
from public_constants import PSBT_IN_NON_WITNESS_UTXO, PSBT_IN_TAP_BIP32_DERIVATION
from serializations import COutPoint, CTxIn, CTxOut, hash160, ser_compact_size, sha256
from serializations import uint256_from_bytes
from taproot import output_script
from tasks.sign_psbt_task import sign_psbt_task


MY_XFP = 0x12345678
PUBKEY = unhexlify('0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798')


class MockSettings:
    def get(self, key, default=None):
        return default


class MockFlashCache:
    def __init__(self):
        self.data = {}
        self.writes = 0
        self.saves = 0

    def get(self, key):
        value = self.data.get(key)
        # A packed value comes back as it would be loaded from flash.
        if hasattr(value, 'json_items'):
            return list(value.json_items())
        return value

    def replace(self, key, value):
        # In memory only: nothing is written.
        self.data[key] = value

    def set(self, key, value):
        self.writes += 1
        # As saved and loaded again.
        self.data[key] = list(value.json_items())

    def remove(self, key):
        self.writes += 1
        self.data.pop(key, None)

    def save(self):
        self.saves += 1


class MockNode:
    def public_key(self):
        return PUBKEY

    # Signing derives each input's key from a cached parent.
    def clone(self):
        return MockNode()

    def derive(self, index):
        assert index == 0

    def private_key(self):
        return b'\x00' * 31 + b'\x01'


class MockSensitiveValues:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def derive_path(self, path, register=True):
        # Only a cached parent is left for SensitiveValues to wipe. Every other
        # node is wiped where it is used.
        assert path == ('m' if register else 'm/0')
        return MockNode()


def field(kind, value, key=b''):
    key = bytes([kind]) + key
    return ser_compact_size(len(key)) + key + ser_compact_size(len(value)) + value


def make_input(amount, owned=True, pubkey=PUBKEY, taproot=False, prev_tx=None):
    script = output_script(pubkey[1:], None) if taproot else b'\x00\x14' + hash160(pubkey)
    txout = CTxOut(amount, script)
    data = field(PSBT_IN_NON_WITNESS_UTXO, prev_tx) if prev_tx else b''
    data += field(PSBT_IN_WITNESS_UTXO, txout.serialize())
    if owned:
        if taproot:
            data += field(PSBT_IN_TAP_BIP32_DERIVATION, b'\x00' + pack('<II', MY_XFP, 0), pubkey[1:])
        else:
            data += field(PSBT_IN_BIP32_DERIVATION, pack('<II', MY_XFP, 0), pubkey)
    return psbtInputProxy(BytesIO(data + b'\x00'), 0)


def funding_tx(amount):
    # A transaction whose output 0 pays PUBKEY's P2WPKH amount, and that outpoint.
    tx = pack('<i', 2) + b'\x01' + (b'\x00' * 36) + b'\x00' + pack('<I', 0xffffffff)
    tx += b'\x01' + CTxOut(amount, b'\x00\x14' + hash160(PUBKEY)).serialize() + pack('<I', 0)
    return tx, COutPoint(uint256_from_bytes(sha256(sha256(tx))), 0)


def old_entry(prevout, amount):
    # An entry as firmware before verified amounts saved it.
    key = b2a_base64(trezorcrypto.sha256(b'OutputValueCache' + prevout.serialize()).digest()[:15])
    return key[:-1].decode() + Cache.encode_value(prevout, amount)


class TestPSBT:
    def __init__(self, inputs, prevouts=None):
        self.inputs = inputs
        self.my_xfp = MY_XFP
        self.active_multisig = None
        self.active_policy = None
        self.total_value_in = None
        self.fee_is_verified = True
        self.presigned_inputs = set()
        self.num_inputs = len(inputs)
        self.prevouts = prevouts or [COutPoint(idx + 1, 0) for idx in range(self.num_inputs)]
        self.warnings = []
        self.fail_at = None
        for idx, txi in self.input_iter():
            inputs[idx].validate(idx, txi, MY_XFP)

    def input_iter(self):
        for idx in range(self.num_inputs):
            txi = CTxIn()
            txi.prevout = self.prevouts[idx]
            yield idx, txi

    def check_unchanged(self):
        # The inputs here aren't stored in flash, so there is nothing to re-check.
        pass

    async def reserve_signatures(self):
        pass

    def make_txn_segwit_sighash(self, idx, *_args):
        if idx == self.fail_at:
            raise AssertionError('Simulated signing failure')
        return b'\x42' * 32

    make_txn_taproot_sighash = make_txn_segwit_sighash


def miss_allocation(entries, key):
    # Bytes allocated by a lookup that finds nothing.
    gc.collect()
    gc.disable()
    try:
        before = gc.mem_alloc()
        assert entries.find(key) is None
        return gc.mem_alloc() - before
    finally:
        gc.enable()


def without_free_block(size, callback):
    # Returns what callback returns, run while every free block in the heap is smaller
    # than size, as on the device once a large PSBT's inputs are read. Most of the free
    # memory is taken in large pieces. The rest is filled with tuples of one GC block
    # each, which go in address order, and all but one in every few are freed.
    gc.collect()
    before = gc.mem_alloc()
    probe = (before, None)
    block = gc.mem_alloc() - before
    del probe
    # Room for more tuples than the large pieces leave, however the heap was split.
    slots = [None] * 131072
    ballast = [None] * 4096
    taken = 0
    for piece in (65536, 2048, size):
        # gc.mem_free() reads the whole allocation table, so only once a size. About
        # 512 KB is left for the tuples.
        wanted = (gc.mem_free() - 16384 * block) // (piece + block)
        try:
            while wanted > 0 and taken < len(ballast):
                ballast[taken] = bytearray(piece)
                taken += 1
                wanted -= 1
        except MemoryError:
            pass
    filled = 0
    try:
        while filled < len(slots):
            slots[filled] = (filled, None)
            filled += 1
    except MemoryError:
        pass
    keep = size // block
    i = 0
    while i < filled:
        if i % keep:
            slots[i] = None
        i += 1
    gc.collect()
    try:
        try:
            bytearray(size)
        except MemoryError:
            pass
        else:
            raise AssertionError('The heap still has a free block of %d bytes' % size)
        return callback()
    finally:
        del slots, ballast
        gc.collect()


def assert_raises(exc_type, callback):
    try:
        callback()
    except exc_type:
        return
    raise AssertionError('Expected {}'.format(exc_type))


async def sign(psbt, success=True):
    results = []

    async def on_done(message, error):
        results.append((message, error))

    await sign_psbt_task(on_done, psbt)
    assert len(results) == 1
    if success:
        assert results[0] == (None, None), results
    else:
        assert results[0][1] is not None


class MockQuestionPage:
    approved = False

    def __init__(self, text, **_kwargs):
        self.text = text

    async def show(self):
        if self.text == 'Sign transaction?':
            return False
        if self.text == 'Cancel this transaction?':
            return True
        assert 'Clear saved input amounts?' in self.text
        return self.approved


class MockSuccessPage:
    def __init__(self, text):
        assert text == 'Saved input amounts cleared.'

    async def show(self):
        pass


async def run_tests():
    flash = MockFlashCache()
    replacements = (
        (common, 'settings', MockSettings()),
        (history, 'flash_cache', flash),
        (stash, 'SensitiveValues', MockSensitiveValues),
        (stash, 'blank_object', lambda obj: None),
        (pages, 'QuestionPage', MockQuestionPage),
        (pages, 'LongQuestionPage', MockQuestionPage),
        (pages, 'SuccessPage', MockSuccessPage),
    )
    originals = [(module, name, getattr(module, name)) for module, name, _ in replacements]
    original_entries = Cache.entries
    try:
        for module, name, replacement in replacements:
            setattr(module, name, replacement)
        Cache.entries = None
        prevout = COutPoint(1, 0)

        # Duplicate outpoints must fail before signing, even with matching amounts,
        # unowned inputs, or a non-adjacent duplicate. No rejected amount may persist.
        for amounts in ((9999, 1000), (1000, 1000), (9999, 2000, 1000)):
            for owned in (True, False):
                outpoints = [COutPoint(idx + 1, 0) for idx in range(len(amounts))]
                outpoints[-1] = COutPoint(1, 0)
                duplicate = TestPSBT([make_input(amount, owned=owned) for amount in amounts], outpoints)
                try:
                    psbtObject.consider_inputs(duplicate)
                except FatalPSBTIssue as exc:
                    assert str(exc) == 'Duplicate input #%d' % (len(amounts) - 1)
                else:
                    raise AssertionError('Duplicate input accepted')
                assert all(inp.added_sig is None for inp in duplicate.inputs)
                assert flash.writes == 0
                Cache.entries = None
                assert Cache.fetch_amount(prevout) is None

        # Different output indexes in the same transaction are distinct outpoints.
        distinct = TestPSBT([make_input(1000), make_input(2000)],
                            [COutPoint(1, 0), COutPoint(1, 1)])
        psbtObject.consider_inputs(distinct)
        assert distinct.total_value_in == 3000
        assert flash.writes == 0

        # The check takes no block of 256 bytes from the heap, which may have none left
        # once a large PSBT's inputs are read. Its table holds every input's tag.
        count = 10
        outpoints = [COutPoint(idx + 1, 0) for idx in range(count)]
        unique = TestPSBT([make_input(1000) for _ in range(count)], outpoints)
        repeated = TestPSBT([make_input(1000) for _ in range(count)],
                            outpoints[:-1] + [outpoints[count - 2]])

        def consider_both():
            psbtObject.consider_inputs(unique)
            try:
                psbtObject.consider_inputs(repeated)
            except FatalPSBTIssue as exc:
                return str(exc)

        assert without_free_block(256, consider_both) == 'Duplicate input #%d' % (count - 1)
        assert unique.total_value_in == 1000 * count
        # The table has room for its 2 KB bitmap and a tag for each input of the largest
        # PSBT that's read.
        assert len(mem.psbt_outpoints) >= 2048 + 2 * PSBT_MAX_INPUTS
        assert flash.writes == 0

        # The real input parser and cache must not trust a PSBT rejected by consider_keys.
        malicious = TestPSBT([make_input(9999, owned=False)])
        psbtObject.consider_inputs(malicious)
        assert_raises(FatalPSBTIssue, lambda: psbtObject.consider_keys(malicious))
        assert flash.writes == 0
        assert Cache.fetch_amount(prevout) is None

        # Even valid owned metadata does not authorize a write before approval/signing.
        abandoned = TestPSBT([make_input(8888)])
        psbtObject.consider_inputs(abandoned)
        psbtObject.consider_keys(abandoned)
        review = SignPsbtCommonFlow(0)
        review.psbt = abandoned
        review.goto(review.sign_transaction)
        assert await review.run() is None
        assert abandoned.inputs[0].added_sig is None
        assert flash.writes == 0
        assert Cache.fetch_amount(prevout) is None

        forged = TestPSBT([make_input(7777, pubkey=b'\x03' + PUBKEY[1:])])
        assert_raises(AssertionError, lambda: psbtObject.consider_inputs(forged))
        assert flash.writes == 0

        # A later failure must not record an earlier input whose signature succeeded.
        failed = TestPSBT([make_input(1000), make_input(2000)])
        psbtObject.consider_inputs(failed)
        failed.fail_at = 1
        await sign(failed, success=False)
        assert failed.inputs[0].added_sig
        assert flash.writes == 0

        # Only newly signed owned inputs are recorded, including for a partial PSBT.
        approved = TestPSBT([make_input(1000), make_input(2000, owned=False), make_input(3000)])
        psbtObject.consider_inputs(approved)
        approved.inputs[2].fully_signed = True
        await sign(approved)
        assert approved.inputs[0].added_sig
        assert flash.writes == 1
        assert Cache.fetch_amount(prevout) == 1000
        assert Cache.fetch_amount(COutPoint(2, 0)) is None
        assert Cache.fetch_amount(COutPoint(3, 0)) is None

        # Re-signing the same amount must not duplicate entries or cause FIFO eviction.
        repeated = TestPSBT([make_input(1000)])
        psbtObject.consider_inputs(repeated)
        await sign(repeated)
        assert flash.writes == 1
        assert len(Cache.entries) == 1

        # Reload the saved representation and retain the SegWit fee-attack defense.
        Cache.entries = None
        changed = TestPSBT([make_input(1001)])
        assert_raises(IncorrectUTXOAmount, lambda: psbtObject.consider_inputs(changed))
        await sign(changed, success=False)
        assert changed.inputs[0].added_sig is None
        assert flash.writes == 1
        assert Cache.fetch_amount(prevout) == 1000

        # Cancelling reset preserves protection; confirming removes memory and saved data.
        assert await ClearUTXOCacheFlow().run() is False
        assert Cache.fetch_amount(prevout) == 1000
        assert flash.writes == 1
        MockQuestionPage.approved = True
        assert await ClearUTXOCacheFlow().run() is True
        assert flash.saves == 1
        assert Cache.KEY not in flash.data
        assert len(Cache.entries) == 0
        Cache.entries = None
        assert Cache.fetch_amount(prevout) is None

        recovered = TestPSBT([make_input(1001)])
        psbtObject.consider_inputs(recovered)
        await sign(recovered)
        assert Cache.fetch_amount(prevout) == 1001

        # Taproot signatures use the same recording boundary as ECDSA signatures.
        Cache.clear()
        taproot = TestPSBT([make_input(4000, taproot=True)])
        psbtObject.consider_inputs(taproot)
        # Our signature commits to every input's amount, so proving the key is enough.
        assert taproot.fee_is_verified
        assert Cache.fetch_amount(prevout) is None
        await sign(taproot)
        assert taproot.inputs[0].tap_key_sig
        assert Cache.fetch_amount(prevout) == 4000

        # A SegWit v0 amount without its previous transaction counts towards a verified
        # fee only if the history has it from verified data.
        Cache.clear()
        tx, outpoint = funding_tx(5000)

        # First sight: nothing is recorded. Signing records the amount as unverified.
        first = TestPSBT([make_input(5000)], [outpoint])
        psbtObject.consider_inputs(first)
        assert not first.fee_is_verified
        await sign(first)
        assert Cache.verify_amount(outpoint, 5000, 0) is False

        # Signing it again: the amount matches, but only a PSBT ever said it, so the fee
        # is still unverified, and nothing more is recorded.
        repeat = TestPSBT([make_input(5000)], [outpoint])
        psbtObject.consider_inputs(repeat)
        assert not repeat.fee_is_verified
        writes = flash.writes
        await sign(repeat)
        assert flash.writes == writes
        assert len(Cache.entries) == 1

        # With its previous transaction, the amount is verified, and signing records it
        # as verified.
        proven = TestPSBT([make_input(5000, prev_tx=tx)], [outpoint])
        psbtObject.consider_inputs(proven)
        assert proven.fee_is_verified
        await sign(proven)
        assert len(Cache.entries) == 2
        assert Cache.verify_amount(outpoint, 5000, 0) is True

        # From then on it counts without the previous transaction, also once reloaded,
        # and a different amount is refused.
        Cache.entries = None
        later = TestPSBT([make_input(5000)], [outpoint])
        psbtObject.consider_inputs(later)
        assert later.fee_is_verified
        changed = TestPSBT([make_input(5001)], [outpoint])
        assert_raises(IncorrectUTXOAmount, lambda: psbtObject.consider_inputs(changed))

        # Several inputs: one verified, by its previous transaction or the history, and
        # one never seen leave the fee unverified. With the second one's previous
        # transaction, the fee is verified.
        tx6, outpoint6 = funding_tx(6000)
        for first_input in (make_input(5000, prev_tx=tx), make_input(5000)):
            mixed = TestPSBT([first_input, make_input(6000)], [outpoint, outpoint6])
            psbtObject.consider_inputs(mixed)
            assert not mixed.fee_is_verified
        both = TestPSBT([make_input(5000), make_input(6000, prev_tx=tx6)], [outpoint, outpoint6])
        psbtObject.consider_inputs(both)
        assert both.fee_is_verified

        # A Taproot amount proven only by our key counts while every signature of ours
        # commits to it: with a SegWit v0 input we sign too, the fee is unverified, unless
        # the history has the Taproot amount from verified data.
        taproot_out = COutPoint(8, 0)
        only_taproot = TestPSBT([make_input(4000, taproot=True), make_input(3000, taproot=True)],
                                [taproot_out, COutPoint(9, 0)])
        psbtObject.consider_inputs(only_taproot)
        assert only_taproot.fee_is_verified
        mixed = TestPSBT([make_input(5000, prev_tx=tx), make_input(4000, taproot=True)],
                         [outpoint, taproot_out])
        psbtObject.consider_inputs(mixed)
        assert not mixed.fee_is_verified
        Cache.add(taproot_out, 4000, True)
        mixed = TestPSBT([make_input(5000, prev_tx=tx), make_input(4000, taproot=True)],
                         [outpoint, taproot_out])
        psbtObject.consider_inputs(mixed)
        assert mixed.fee_is_verified

        # Amounts saved by earlier firmware are still checked, as unverified.
        flash.data[Cache.KEY] = [old_entry(COutPoint(7, 0), 7000)]
        Cache.entries = None
        assert Cache.verify_amount(COutPoint(7, 0), 7000, 0) is False
        assert_raises(IncorrectUTXOAmount, lambda: Cache.verify_amount(COutPoint(7, 0), 7001, 0))

        # The newest 234 entries are kept and saved, oldest first. Saved entries that
        # can't be ours are skipped on loading.
        Cache.clear()
        outpoints = [COutPoint(idx + 100, idx % 3) for idx in range(300)]
        Cache.record_amounts((outpoint, idx + 1, idx, False)
                             for idx, outpoint in enumerate(outpoints))
        assert len(Cache.entries) == 234
        assert Cache.fetch_amount(outpoints[65]) is None
        assert Cache.fetch_amount(outpoints[66]) == 67
        assert Cache.fetch_amount(outpoints[299]) == 300
        saved = flash.data[Cache.KEY]
        assert len(saved) == 234
        assert all(len(entry) == 31 for entry in saved)
        # 31 characters but not 31 bytes.
        flash.data[Cache.KEY] = [17, 'short', '\u00e9' * 31] + saved[2:]
        Cache.entries = None
        assert Cache.fetch_amount(outpoints[67]) is None
        assert Cache.fetch_amount(outpoints[68]) == 69
        assert Cache.fetch_amount(outpoints[299]) == 300
        Cache.add(COutPoint(5, 5), 5, False)
        assert len(Cache.entries) == 233
        assert flash.data[Cache.KEY][0] == saved[2]
        assert Cache.fetch_amount(COutPoint(5, 5)) == 5

        # Loading replaces the saved list with the packed entries, and writes nothing.
        writes, saves = flash.writes, flash.saves
        Cache.entries = None
        assert Cache.fetch_amount(COutPoint(5, 5)) == 5
        assert flash.data[Cache.KEY] is Cache.entries
        assert (flash.writes, flash.saves) == (writes, saves)

        # An entry that can't be written leaves a full ring's entries and order as they were.
        ring = history._Entries()
        for idx in range(239):
            ring.append(('%031d' % idx).encode())
        before = list(ring.json_items())
        assert len(before) == 234 and before[0] == '%031d' % 5
        state = (ring.first, ring.count)
        assert_raises(ValueError, lambda: ring.append(b'0' * 30))
        assert (ring.first, ring.count) == state
        assert list(ring.json_items()) == before

        # A miss allocates no more with 234 entries than with none, even where most of
        # the key matches.
        miss = ('%031d' % 7).encode()[:19] + b'#'
        assert miss_allocation(ring, miss) == miss_allocation(history._Entries(), miss)

        # Clearing a saved history that isn't loaded doesn't load it.
        Cache.entries = None
        saves = flash.saves
        Cache.clear()
        assert Cache.entries is None
        assert Cache.KEY not in flash.data
        assert flash.saves == saves + 1
        assert Cache.fetch_amount(COutPoint(5, 5)) is None
        return_value.write(b'OK')
    finally:
        for module, name, original in originals:
            setattr(module, name, original)
        Cache.entries = original_entries


asyncio.run(run_tests())
