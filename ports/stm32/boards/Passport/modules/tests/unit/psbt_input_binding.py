# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# An input's redeem and witness scripts must be the ones its UTXO pays. Otherwise a
# PSBT could describe someone else's input with Passport's keys, and its amount,
# which nothing then checks, would pass as verified. Without its previous
# transaction, a multisig input's amount isn't verified at all: its real UTXO may be
# one the other signers spend without Passport. Nor is a SegWit v0 input's, unless
# the history has it from verified data. And the UTXO's own script says whether the
# input is SegWit, never the field that gives it.

from uio import BytesIO
from ustruct import pack

import common
import history
import stash
import trezorcrypto
from exceptions import FatalPSBTIssue
from psbt import psbtInputProxy, psbtObject
from public_constants import (
    PSBT_IN_BIP32_DERIVATION,
    PSBT_IN_NON_WITNESS_UTXO,
    PSBT_IN_REDEEM_SCRIPT,
    PSBT_IN_WITNESS_SCRIPT,
    PSBT_IN_WITNESS_UTXO,
)
from serializations import COutPoint, CTxOut, hash160, ser_compact_size, sha256, uint256_from_bytes


MY_XFP = 0x12345678
OTHER_XFP = 0x0badf00d
OWNED_PUBKEY = b'\x02' + (b'\x55' * 32)
OTHER_PUBKEY = b'\x03' + (b'\x66' * 32)


def psbt_field(key_type, value, key=b''):
    full_key = bytes([key_type]) + key
    return ser_compact_size(len(full_key)) + full_key + ser_compact_size(len(value)) + value


def p2sh(script):
    return b'\xa9\x14' + hash160(script) + b'\x87'


def p2wsh(script):
    return b'\x00\x20' + trezorcrypto.sha256(script).digest()


def multisig_script(m, pubkeys):
    script = bytes([0x50 + m])
    for pubkey in pubkeys:
        script += bytes([len(pubkey)]) + pubkey
    return script + bytes([0x50 + len(pubkeys), 0xae])


class MockTxIn:
    def __init__(self, txid=1):
        self.prevout = COutPoint(txid, 0)


def make_input(script_pubkey, redeem_script=None, witness_script=None, keys=None,
               prev_tx=False, witness_utxo=True):
    # keys: pubkey => fingerprint, each at path m/0. prev_tx: also give the previous
    # transaction, whose txid the input's outpoint then names. witness_utxo: give the
    # UTXO as a witness UTXO.
    utxo = CTxOut(5000, script_pubkey)
    data = b''
    txin = MockTxIn()
    if prev_tx:
        tx = pack('<i', 2) + b'\x01' + (b'\x00' * 36) + b'\x00' + pack('<I', 0xffffffff)
        tx += b'\x01' + utxo.serialize() + pack('<I', 0)
        data += psbt_field(PSBT_IN_NON_WITNESS_UTXO, tx)
        txin = MockTxIn(uint256_from_bytes(sha256(sha256(tx))))
    if witness_utxo:
        data += psbt_field(PSBT_IN_WITNESS_UTXO, utxo.serialize())
    if redeem_script:
        data += psbt_field(PSBT_IN_REDEEM_SCRIPT, redeem_script)
    if witness_script:
        data += psbt_field(PSBT_IN_WITNESS_SCRIPT, witness_script)
    for pubkey, xfp in (keys or {OWNED_PUBKEY: MY_XFP}).items():
        data += psbt_field(PSBT_IN_BIP32_DERIVATION, pack('<II', xfp, 0), pubkey)
    inp = psbtInputProxy(BytesIO(data + b'\x00'), 0)
    inp.validate(0, txin, MY_XFP)
    return inp, utxo


class MockMultisig:
    # Matching the wallet isn't what is tested here.
    def assert_matching(self, _m, _n, _xfp_paths):
        pass

    def validate_script(self, _script, subpaths):
        pass


class MockPSBT:
    def __init__(self, *inputs):
        self.inputs = list(inputs)
        self.my_xfp = MY_XFP
        self.fee_is_verified = True
        self.presigned_inputs = set()
        self.num_inputs = len(inputs)
        self.warnings = []
        self.active_multisig = MockMultisig()
        self.active_policy = None
        self.xpubs = {}

    def input_iter(self):
        # Each input spends output 0 of its own transaction.
        for i in range(self.num_inputs):
            yield i, MockTxIn(i + 1)


def signing_key(inp, utxo):
    inp.determine_my_signing_key(0, utxo, MY_XFP, MockPSBT(inp))
    return inp.required_key


MISMATCH = "Input #0: its scripts don't match its UTXO"
NOT_SEGWIT = 'Input #0 is described as SegWit, but its UTXO is not'


def refused(inp, utxo, message=MISMATCH):
    try:
        signing_key(inp, utxo)
    except FatalPSBTIssue as exc:
        assert str(exc) == message, exc
        return
    raise AssertionError('expected FatalPSBTIssue')


# P2SH-P2WPKH: the redeem script must be the one the UTXO pays, and the key the one
# the redeem script pays.
owned_rs = b'\x00\x14' + hash160(OWNED_PUBKEY)
inp, utxo = make_input(p2sh(owned_rs), redeem_script=owned_rs)
assert signing_key(inp, utxo) == OWNED_PUBKEY
assert inp.is_segwit and not inp.is_multisig

refused(*make_input(p2sh(b'\x00\x14' + (b'\xee' * 20)), redeem_script=owned_rs))

# One derivation, and it isn't the key the redeem script pays: nothing to sign.
other_rs = b'\x00\x14' + hash160(OTHER_PUBKEY)
assert signing_key(*make_input(p2sh(other_rs), redeem_script=other_rs)) is None

# With several derivations, the key the redeem script pays is the one used.
both = {OTHER_PUBKEY: MY_XFP, OWNED_PUBKEY: MY_XFP}
assert signing_key(*make_input(p2sh(owned_rs), redeem_script=owned_rs, keys=both)) == OWNED_PUBKEY

# P2PKH and P2PK aren't SegWit, whichever field gives their UTXO. Given as a witness
# UTXO, with or without the previous transaction, the input is refused: a SegWit
# signature for it would be invalid, and a legacy one commits to no amount, so only
# the previous transaction proves it.
owned_p2pkh = b'\x76\xa9\x14' + hash160(OWNED_PUBKEY) + b'\x88\xac'
for script_pubkey in (owned_p2pkh, b'\x21' + OWNED_PUBKEY + b'\xac'):
    for prev_tx in (False, True):
        refused(*make_input(script_pubkey, prev_tx=prev_tx), message=NOT_SEGWIT)

# With the previous transaction alone, a P2PKH input is signed as legacy.
inp, utxo = make_input(owned_p2pkh, prev_tx=True, witness_utxo=False)
assert signing_key(inp, utxo) == OWNED_PUBKEY
assert not inp.is_segwit


class NoPolicies:
    # Settings with no registered wallet policy: these inputs are legacy multisig.
    def get(self, _key, default=None):
        return default


def check_multisig():
    # P2WSH: the witness script must hash to the UTXO's witness program.
    script = multisig_script(2, [OWNED_PUBKEY, OTHER_PUBKEY])
    cosigners = {OWNED_PUBKEY: MY_XFP, OTHER_PUBKEY: OTHER_XFP}
    inp, utxo = make_input(p2wsh(script), witness_script=script, keys=cosigners)
    assert signing_key(inp, utxo) == {OWNED_PUBKEY}
    assert inp.is_segwit and inp.is_multisig

    refused(*make_input(b'\x00\x20' + (b'\xaa' * 32), witness_script=script, keys=cosigners))

    # P2SH-P2WSH: the UTXO pays the witness program, and a redeem script given must be it.
    nested = p2wsh(script)
    inp, utxo = make_input(p2sh(nested), redeem_script=nested, witness_script=script,
                           keys=cosigners)
    assert signing_key(inp, utxo) == {OWNED_PUBKEY}
    assert inp.is_segwit and inp.is_multisig

    # The redeem script is optional when the witness script is given.
    assert signing_key(*make_input(p2sh(nested), witness_script=script, keys=cosigners)) == \
        {OWNED_PUBKEY}

    refused(*make_input(p2sh(b'\xbb' * 20), redeem_script=nested, witness_script=script,
                        keys=cosigners))
    refused(*make_input(p2sh(nested), redeem_script=b'\x00\x20' + (b'\xcc' * 32),
                        witness_script=script, keys=cosigners))

    # Legacy P2SH multisig: the redeem script must hash to the UTXO's script hash.
    refused(*make_input(p2sh(b'\x51'), redeem_script=script, keys=cosigners))

    # And it isn't SegWit, so its UTXO comes in the previous transaction alone.
    refused(*make_input(p2sh(script), redeem_script=script, keys=cosigners), message=NOT_SEGWIT)
    inp, utxo = make_input(p2sh(script), redeem_script=script, keys=cosigners, prev_tx=True,
                           witness_utxo=False)
    assert signing_key(inp, utxo) == {OWNED_PUBKEY}
    assert not inp.is_segwit and inp.is_multisig

    # A multisig input with a single derivation still gets a set of keys, which the
    # signer iterates.
    solo = multisig_script(1, [OWNED_PUBKEY])
    assert signing_key(*make_input(p2wsh(solo), witness_script=solo)) == {OWNED_PUBKEY}


original_settings = common.settings
common.settings = NoPolicies()
try:
    check_multisig()
finally:
    common.settings = original_settings

# Someone else's input, given with one of Passport's scripts and keys and a smaller
# amount, is refused before its amount counts as verified.
inp, _ = make_input(p2sh(b'\x00\x14' + (b'\xee' * 20)), redeem_script=owned_rs)
psbt = MockPSBT(inp)
try:
    psbtObject.consider_inputs(psbt)
    raise AssertionError('expected FatalPSBTIssue')
except FatalPSBTIssue:
    pass

# So is a P2PKH input of Passport's given as a witness UTXO: it never reaches the
# review.
try:
    psbtObject.consider_inputs(MockPSBT(make_input(owned_p2pkh)[0]))
    raise AssertionError('expected FatalPSBTIssue')
except FatalPSBTIssue as exc:
    assert str(exc) == NOT_SEGWIT, exc


# An input that is Passport's has its key proven, but its amount counts only once the
# history has it from verified data.
class MockNode:
    def public_key(self):
        return OWNED_PUBKEY

    def clone(self):
        return MockNode()

    def derive(self, _index):
        pass


class MockSensitiveValues:
    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _traceback):
        pass

    @staticmethod
    def derive_path(_path, register=True):
        return MockNode()


# What the history says of each amount: None when nothing is recorded, else whether
# it was recorded from verified data.
history_says = None


def fee_is_verified(*inputs):
    psbt = MockPSBT(*inputs)
    if not inputs[0].witness_script:
        # A single-sig input of Passport's is refused beside a multisig wallet's.
        psbt.active_multisig = None
    psbtObject.consider_inputs(psbt)
    return psbt.fee_is_verified


original_verify_amount = history.verify_amount
original_sensitive_values = stash.SensitiveValues
original_blank_object = stash.blank_object
history.verify_amount = lambda _prevout, _amount, _idx: history_says
stash.SensitiveValues = MockSensitiveValues
stash.blank_object = lambda _node: None
try:
    for history_says, verified in ((None, False), (False, False), (True, True)):
        assert fee_is_verified(make_input(p2sh(owned_rs), redeem_script=owned_rs)[0]) == verified
    history_says = None

    # The redeem script pays someone else's key: the amount isn't verified.
    assert not fee_is_verified(make_input(p2sh(other_rs), redeem_script=other_rs)[0])

    # A multisig input's amount needs its previous transaction or a verified history
    # entry, even in a 2-of-2 that needs Passport: without them, the real UTXO may be
    # another 2-of-2's, which its signers spend without Passport.
    common.settings = NoPolicies()
    pair = multisig_script(2, [OWNED_PUBKEY, OTHER_PUBKEY])
    cosigners = {OWNED_PUBKEY: MY_XFP, OTHER_PUBKEY: OTHER_XFP}
    witness_only = make_input(p2wsh(pair), witness_script=pair, keys=cosigners)[0]
    with_tx = make_input(p2wsh(pair), witness_script=pair, keys=cosigners, prev_tx=True)[0]

    assert not fee_is_verified(witness_only)
    assert fee_is_verified(with_tx)

    # One input with its previous transaction and one without: the fee isn't known.
    assert not fee_is_verified(with_tx, witness_only)

    # Unless the history has the second one's amount from verified data.
    history_says = True
    assert fee_is_verified(with_tx, witness_only)
finally:
    history.verify_amount = original_verify_amount
    stash.SensitiveValues = original_sensitive_values
    stash.blank_object = original_blank_object
    common.settings = original_settings

return_value.write(b'OK')
