# SPDX-FileCopyrightText: © 2020 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# SPDX-FileCopyrightText: 2018 Coinkite, Inc. <coldcardwallet.com>
# SPDX-License-Identifier: GPL-3.0-only
#
# (c) Copyright 2018 by Coinkite Inc. This file is part of Coldcard <coldcardwallet.com>
# and is covered by GPLv3 license found in COPYING.
#
# psbt.py - understand PSBT file format: verify and generate them
#
from ustruct import unpack_from, unpack, pack, pack_into
from utils import xfp2str, B2A, keypath_to_str, swab32
import trezorcrypto
import gc
import history
import progress
import sys
from sffile import SizerFile
from passport import mem
from public_constants import (
    MAX_MONEY, MAX_SIGNERS, AF_CLASSIC, AF_P2WPKH_P2SH, AF_P2WPKH, AF_P2TR, AF_P2SH, AF_P2WSH, AF_P2WSH_P2SH
)
from multisig_wallet import MultisigWallet, disassemble_multisig_mn
from wallets.utils import get_addr_type_from_bip_numbers
from exceptions import (FatalPSBTIssue, FraudulentChangeOutput, IncorrectActiveKey,
                        CHANGE_ADDRESS_NOT_OURS, CHANGE_MULTISIG_SETUP_MISMATCH,
                        CHANGE_WRONG_ACCOUNT_TYPE)
from serializations import ser_compact_size, deser_compact_size, hash160, deser_compact_size_bytes
from serializations import CTxIn, CTxInWitness, CTxOut, SIGHASH_ALL, VALID_SIGHASHES, SIGHASH_DEFAULT
from serializations import SIGHASH_NONE, SIGHASH_SINGLE, SIGHASH_ANYONECANPAY
from serializations import ser_push_data, uint256_from_bytes
from serializations import ser_string
from ubinascii import hexlify as b2a_hex
from taproot import output_script, tagged_hash

from public_constants import (
    PSBT_GLOBAL_UNSIGNED_TX, PSBT_GLOBAL_XPUB, PSBT_GLOBAL_VERSION, PSBT_IN_NON_WITNESS_UTXO, PSBT_IN_WITNESS_UTXO,
    PSBT_IN_PARTIAL_SIG, PSBT_IN_SIGHASH_TYPE, PSBT_IN_REDEEM_SCRIPT,
    PSBT_IN_WITNESS_SCRIPT, PSBT_IN_BIP32_DERIVATION, PSBT_IN_FINAL_SCRIPTSIG,
    PSBT_IN_FINAL_SCRIPTWITNESS, PSBT_OUT_REDEEM_SCRIPT, PSBT_OUT_WITNESS_SCRIPT,
    PSBT_OUT_BIP32_DERIVATION, MAX_PATH_DEPTH, PSBT_IN_TAP_BIP32_DERIVATION,
    PSBT_OUT_TAP_BIP32_DERIVATION, PSBT_IN_TAP_KEY_SIG, PSBT_IN_TAP_SCRIPT_SIG,
    PSBT_IN_TAP_LEAF_SCRIPT, PSBT_IN_TAP_INTERNAL_KEY, PSBT_IN_TAP_MERKLE_ROOT,
    PSBT_OUT_TAP_INTERNAL_KEY, PSBT_OUT_TAP_TREE
)

# print some things
# DEBUG = const(1)

_MAGIC = b'psbt\xff'


def seq_to_str(seq):
    # take a set or list of numbers and show a tidy list in order.
    return ', '.join(str(i) for i in sorted(seq))


def purpose_mismatch_allowed(purpose):
    return (purpose & 0x7fffffff) in [84, 86]


# Purposes whose next level is the BIP44 coin type: 0' for Bitcoin, 1' for every test
# network. BIP45 and custom paths have no coin type, so nothing in them names a network.
_COIN_TYPE_PURPOSES = (44, 48, 49, 84, 86, 87)

# A single key's change address: purpose'/coin type'/account'/branch/index.
_SINGLE_SIG_LEVELS = const(5)

# How far apart the inputs' address indexes can be and still all count as this wallet's
# usual ones, for the limit on its change.
_MAX_INDEX_SPREAD = const(1000)


def on_other_chain(path):
    # Whether a derivation [xfp, purpose, coin type, ...] is for another network than
    # the one Passport is set to. Signatures commit to no network, so signing for it
    # would spend that network's coins while the review shows this network's. Only the
    # exact hardened coin type matches: on Mainnet, 0 and 2' are refused like 1'.
    if len(path) < 3 or not path[1] & 0x80000000 or (path[1] & 0x7fffffff) not in _COIN_TYPE_PURPOSES:
        return False
    import chains
    return path[2] != chains.current_chain().b44_cointype | 0x80000000


def _network_name(chain_type):
    # As Settings > Bitcoin > Network names it.
    return 'Testnet' if chain_type == 'TBTC' else 'Mainnet'


def _on_other_network(what, idx, path):
    # The refusal for an input or change ('Input', 'Output') on the other network's
    # coin type.
    import chains
    return '%s #%d is on another network: key path %s is not for %s.' % (
        what, idx, keypath_to_str(path), _network_name(chains.current_chain().ctype))


def _saved_for_other_network(wallet):
    # The refusal for a multisig wallet that is saved only for the other network.
    import chains
    return FatalPSBTIssue('This multisig wallet is saved for %s. Passport is set to %s.\n\n'
                          'Check the network in Settings > Bitcoin > Network.' % (
                              _network_name(wallet.chain_type), _network_name(chains.current_chain().ctype)))


def expected_single_sig_addr_format(subpath):
    # Only standard full single-sig derivations have a script-family policy.
    # Custom and incomplete paths remain visible outputs rather than aborting a
    # signing operation merely because they cannot be classified as change.
    # BIP45/BIP48 intentionally return None: those paths are validated against
    # the registered script wallet below.
    if not subpath or len(subpath) < 6:
        return None

    return get_addr_type_from_bip_numbers(subpath[1] & 0x7fffffff)


def _skip_n_objs(fd, n, cls):
    # skip N sized objects in the stream, for example a vectors of CTxIns
    # - returns starting position

    if cls == 'CTxIn':
        # output point(hash, n) + script sig + locktime
        pat = [32 + 4, None, 4]
    elif cls == 'CTxOut':
        # nValue + Script
        pat = [8, None]
    else:
        raise ValueError(cls)

    rv = fd.tell()
    for i in range(n):
        for p in pat:
            if p is None:
                # variable-length part
                sz = deser_compact_size(fd)
                fd.seek(sz, 1)
            else:
                fd.seek(p, 1)

    return rv


def calc_txid(fd, poslen, body_poslen=None, steps=False):
    # Given the (pos,len) of a transaction in a file, return the txid for that txn.
    # - doesn't validate data
    # - does detect witness txn vs. old style
    # - simple double-sha256() if old style txn, otherwise witness data must be carefully skipped
    # - steps: see get_hash256()

    # see if witness encoding in effect
    fd.seek(poslen[0])

    txn_version, marker, flags = unpack("<iBB", fd.read(6))
    has_witness = (marker == 0 and flags != 0x0)

    if not has_witness:
        # txn does not have witness data, so txid==wtxix
        return get_hash256(fd, poslen, steps=steps)

    rv = trezorcrypto.sha256()

    # de/reserialize much of the txn -- but not the witness data
    rv.update(pack("<i", txn_version))

    if body_poslen is None:
        body_start = fd.tell()

        # determine how long ins + outs are...
        num_in = deser_compact_size(fd)
        _skip_n_objs(fd, num_in, 'CTxIn')
        num_out = deser_compact_size(fd)
        _skip_n_objs(fd, num_out, 'CTxOut')

        body_poslen = (body_start, fd.tell() - body_start)

    # hash the bulk of txn
    get_hash256(fd, body_poslen, hasher=rv, steps=steps)

    # assume last 4 bytes are the lock_time
    fd.seek(sum(poslen) - 4)

    rv.update(fd.read(4))

    return trezorcrypto.sha256(rv.digest()).digest()


def get_hash256(fd, poslen, hasher=None, steps=False):
    # return the double-sha256 of a value, without loading it into memory
    # - steps: count one progress step per 256-byte block, for a caller that counted
    #   them (a finalized transaction read back for its ID). Otherwise the read only
    #   keeps the screen moving, inside a pass that counts something else.
    pos, ll = poslen
    rv = hasher or trezorcrypto.sha256()

    fd.seek(pos)
    while ll:
        if steps:
            progress.step()
        else:
            progress.refresh()
        here = fd.readinto(mem.psbt_tmp256)
        if not here:
            break
        if here > ll:
            here = ll
        rv.update(memoryview(mem.psbt_tmp256)[0:here])
        ll -= here

    if hasher:
        return

    return trezorcrypto.sha256(rv.digest()).digest()


def flash_digest(fd, steps=False):
    # SHA-256 of a whole stored PSBT, read in small pieces. Keeps the file position.
    # - steps: the read is a pass of its own, one progress step per 256-byte block
    old_pos = fd.tell()
    md = trezorcrypto.sha256()
    if steps:
        fd.seek(0, 2)
        progress.count((fd.tell() + 255) // 256)
    fd.seek(0)
    while True:
        here = fd.readinto(mem.psbt_tmp256)
        if not here:
            break
        md.update(memoryview(mem.psbt_tmp256)[0:here])
        if steps:
            progress.step()
        else:
            progress.refresh()
    fd.seek(old_pos)
    return md.digest()


def _skip_map(fd):
    # Move past one PSBT key-value map without keeping any of it. Returns where its
    # fields end, before the separator.
    while True:
        end = fd.tell()
        ks = deser_compact_size(fd)
        if not ks:
            return end
        fd.seek(ks, 1)
        vs = deser_compact_size(fd)
        assert vs is not None, 'eof'
        fd.seek(vs, 1)


# Bits in consider_inputs()'s table of outpoints seen (2 KB). With 500 inputs, about 8
# of them share a bit with an earlier input and get the exact check.
_PREVOUT_BITS = const(16384)


def _outpoint_table(count):
    # consider_inputs()'s table of the outpoints seen: a bitmap of _PREVOUT_BITS, cleared,
    # then each input's 16-bit tag. Only inputs whose tags match need the exact check
    # from flash. The table is kept outside the heap: once a large PSBT's inputs are
    # read, the heap can have plenty free but no block of 256 bytes.
    table = memoryview(mem.psbt_outpoints)
    prevouts = table[:_PREVOUT_BITS // 8]
    for i in range(_PREVOUT_BITS // 8):
        prevouts[i] = 0
    tags = table[_PREVOUT_BITS // 8:_PREVOUT_BITS // 8 + 2 * count]
    assert len(tags) == 2 * count, 'too many inputs'
    return prevouts, tags


def _prevout_tag(prevout):
    # 16 bits of an outpoint, independent of the bit it marks in consider_inputs()'s
    # table: the txid's middle bits, and the output index.
    return ((prevout.hash >> 128) ^ prevout.n) & 0xffff


def _tag_before(tags, idx, tag):
    # True if an input before idx has this tag. Reads only the tags in memory.
    lo, hi = tag & 0xff, tag >> 8
    for off in range(0, idx * 2, 2):
        if tags[off] == lo and tags[off + 1] == hi:
            return True
    return False


def _spent_before(psbt, idx, prevout, tags):
    # True if an input before idx spends the same outpoint. Only an input with the
    # same tag can, so most of the time nothing is read from flash: re-reading every
    # earlier input on each shared bit made the check grow with the cube of the inputs.
    if not _tag_before(tags, idx, _prevout_tag(prevout)):
        return False
    for i, txi in psbt.input_iter():
        if i >= idx:
            break
        progress.refresh()
        if txi.prevout.hash == prevout.hash and txi.prevout.n == prevout.n:
            return True
    return False


class _Sequences:
    # The inputs' nSequence values, read from flash each time they're iterated. Each
    # one read is a progress step; the caller counts them.
    def __init__(self, psbt):
        self.psbt = psbt

    def __len__(self):
        return self.psbt.num_inputs

    def __iter__(self):
        for _, txi in self.psbt.input_iter():
            progress.step()
            yield txi.nSequence


# Most parent nodes derive_from_parent() keeps per session. An account's inputs need one
# or two (receive and change). Past the limit an input derives its whole path instead,
# so a PSBT spread over many accounts can't fill the heap or the session's wipe list.
_MAX_PARENTS = const(8)


def derive_from_parent(sv, path, parents):
    # path is [xfp, *indices] as in a PSBT. Without a parents cache, derive the whole
    # path from the master key. With one, derive each parent path once, keep the node
    # in the SensitiveValues session (which wipes it when the session ends) and derive
    # only the last level per input, so a run of inputs from one account costs one
    # child derivation each. The caller wipes the returned node either way.
    if parents is None or len(path) < 2:
        return sv.derive_path(keypath_to_str(path), register=False)
    key = tuple(path[1:-1])
    parent = parents.get(key)
    if parent is None:
        if len(parents) >= _MAX_PARENTS:
            return sv.derive_path(keypath_to_str(path), register=False)
        parent = sv.derive_path(keypath_to_str(path[:-1]), register=True)
        # Computed once here, the parent's public key is copied into every clone, so
        # deriving a non-hardened child doesn't recompute it.
        parent.public_key()
        parents[key] = parent
    node = parent.clone()
    try:
        node.derive(path[-1])
    except BaseException:
        # The caller never gets this node, so nothing else would wipe it.
        import stash
        stash.blank_object(node)
        raise
    return node


class _NoEntries:
    # Shared stand-in for an input's empty key-to-value maps. Most inputs carry no
    # partial signatures, Taproot data or unknown fields, and a dict per map per input
    # adds up when every input stays in memory. store() swaps in a real dict on the
    # first entry, so nothing ever writes to this one.
    def __len__(self):
        return 0

    def __iter__(self):
        return iter(())

    def __contains__(self, key):
        return False

    def __getitem__(self, key):
        raise KeyError(key)

    def __setitem__(self, key, value):
        raise TypeError('read-only empty map')

    def get(self, key, default=None):
        return default

    def keys(self):
        return ()

    def values(self):
        return ()

    def items(self):
        return ()


_NO_ENTRIES = _NoEntries()

# What a PSBT over either input cap shows. No number: the cap that holds depends on the
# inputs' script types.
TOO_MANY_INPUTS = ('This transaction has too many inputs for Passport to sign.\n\n'
                   'Split it into smaller transactions in your wallet coordinator and try again.')


class psbtProxy:
    # store offsets to values, but track the keys in-memory.
    short_values = ()
    no_keys = ()

    # these fields will return None but are not stored unless a value is set
    blank_flds = ('unknowns', 'subpaths', 'tap_subpaths')

    def __init__(self):
        self.fd = None
        self.unknowns = {}

    def __getattr__(self, nm):
        if nm in self.blank_flds:
            return None
        raise AttributeError(nm)

    def parse(self, fd, check_keys=True):
        self.fd = fd
        # BIP-174 refuses a map with a key twice: here the later value would replace
        # the earlier one, while another reader could take the earlier. The keys seen
        # are only kept while the map is read. Inputs are read again on every pass,
        # and check only the first time.
        seen = set() if check_keys else None

        while True:
            ks = deser_compact_size(fd)
            if ks is None:
                break
            if ks == 0:
                break

            key = fd.read(ks)
            vs = deser_compact_size(fd)
            assert vs is not None, 'eof'

            if seen is not None:
                if key in seen:
                    raise FatalPSBTIssue('Duplicate key in PSBT')
                seen.add(key)

            kt = key[0]
            # print('kt={}'.format(kt))

            # print('self.no_keys={} 1'.format(self.no_keys))
            if kt in self.no_keys:
                # print('not expecting key')
                assert len(key) == 1        # not expecting key

            # storing offset and length only! Mostly.
            # print('self.short_values={}'.format(self.short_values))
            if kt in self.short_values:
                # print('Adding xpub')
                actual = fd.read(vs)

                self.store(kt, bytes(key), actual)
            else:
                # skip actual data for now
                proxy = (fd.tell(), vs)
                fd.seek(vs, 1)

                self.store(kt, bytes(key), proxy)

    def write(self, out_fd, ktype, val, key=b'', raw=False):
        # serialize helper: write w/ size and key byte
        out_fd.write(ser_compact_size(1 + len(key)))
        out_fd.write(bytes([ktype]))
        out_fd.write(key)

        if isinstance(val, tuple):
            # Unknown fields always contain file offsets, even when their type
            # number matches a known field in another PSBT map.
            if not raw and ktype in (PSBT_IN_TAP_BIP32_DERIVATION, PSBT_OUT_TAP_BIP32_DERIVATION):
                path, tap_hashes = val
                output = ser_compact_size(len(tap_hashes))
                for h in tap_hashes:
                    output += h
                for element in path:
                    output += pack('<I', element)
                out_fd.write(ser_compact_size(len(output)))
                out_fd.write(output)
            else:
                (pos, ll) = val
                out_fd.write(ser_compact_size(ll))
                self.copy(out_fd, pos, ll)

        elif isinstance(val, list):
            # for subpaths lists (LE32 ints)
            assert ktype in (PSBT_IN_BIP32_DERIVATION, PSBT_OUT_BIP32_DERIVATION)
            out_fd.write(ser_compact_size(len(val) * 4))
            for i in val:
                out_fd.write(pack('<I', i))
        else:
            out_fd.write(ser_compact_size(len(val)))
            out_fd.write(val)

    def copy(self, out_fd, pos, ll):
        self.fd.seek(pos)
        while ll:
            t = self.fd.read(min(64, ll))
            out_fd.write(t)
            ll -= len(t)

    def get(self, val):
        # get the raw bytes for a value.
        pos, ll = val
        self.fd.seek(pos)
        return self.fd.read(ll)

    def parse_subpaths(self, my_xfp):
        # Reformat self.subpaths into a more useful form for us; return # of them
        # that are ours (and track that as self.num_our_keys)
        # - works in-place, on self.subpaths
        # - creates dictionary: pubkey => [xfp, *path]
        # - will be single entry for non-p2sh ins and outs

        if not self.subpaths and not self.tap_subpaths:
            return 0

        if self.num_our_keys is not None:
            # already been here once
            return self.num_our_keys

        num_ours = 0
        if self.subpaths:
            for pk in self.subpaths:
                assert len(pk) in {33, 65}, "hdpath pubkey len"
                if len(pk) == 33:
                    assert pk[0] in {0x02, 0x03}, "uncompressed pubkey"

                vl = self.subpaths[pk][1]

                # force them to use a derived key, never the master
                assert vl >= 8, 'too short key path'
                assert (vl % 4) == 0, 'corrupt key path'
                assert (vl // 4) <= MAX_PATH_DEPTH, 'too deep'

                # promote to a list of ints
                v = self.get(self.subpaths[pk])
                here = list(unpack_from('<%dI' % (vl // 4), v))

                # update in place
                self.subpaths[pk] = here

                if here[0] == my_xfp or here[0] == swab32(my_xfp):
                    num_ours += 1
                else:
                    # Address that isn't based on my seed; might be another leg in a p2sh,
                    # or an input we're not supposed to be able to sign... and that's okay.
                    pass

        if self.tap_subpaths:
            for pk in self.tap_subpaths:
                assert len(pk) == 32, "taproot hdpath pubkey len"

                vl = self.tap_subpaths[pk][1]

                # parse leaf hashes and path
                v = self.get(self.tap_subpaths[pk])
                (num_tap_hashes, compact_length) = deser_compact_size_bytes(v)
                hashes_start = compact_length
                hashes_end = hashes_start + num_tap_hashes * 32
                assert hashes_end <= len(v), 'corrupt taproot leaf hashes'
                tap_hashes = [v[hashes_start + i * 32:hashes_start + (i + 1) * 32]
                              for i in range(num_tap_hashes)]
                v = v[hashes_end:]
                vl = len(v)

                # Master key can be used if there is no tapscript tree
                if tap_hashes:
                    assert vl >= 8, 'too short key path'
                assert (vl % 4) == 0, 'corrupt key path'
                assert (vl // 4) <= MAX_PATH_DEPTH, 'too deep'

                here = list(unpack_from('<%dI' % (vl // 4), v))

                # update in place
                self.tap_subpaths[pk] = (here, tap_hashes)

                if here[0] == my_xfp or here[0] == swab32(my_xfp):
                    num_ours += 1
                else:
                    # Address that isn't based on my seed; might be another leg in a p2sh,
                    # or an input we're not supposed to be able to sign... and that's okay.
                    pass

        self.num_our_keys = num_ours
        return num_ours

    def other_chain_path(self, my_xfp):
        # The first of our derivation paths that is for the other network, or None.
        # After parse_subpaths().
        mine = (my_xfp, swab32(my_xfp))
        paths = list((self.subpaths or {}).values())
        paths.extend(path for path, _ in (self.tap_subpaths or {}).values())
        for path in paths:
            if path and path[0] in mine and on_other_chain(path):
                return path
        return None


# Track details of each output of PSBT
#
class psbtOutputProxy(psbtProxy):
    no_keys = {PSBT_OUT_REDEEM_SCRIPT, PSBT_OUT_WITNESS_SCRIPT,
               PSBT_OUT_TAP_INTERNAL_KEY, PSBT_OUT_TAP_TREE}
    blank_flds = ('unknowns', 'subpaths', 'redeem_script', 'witness_script',
                  'is_change', 'change_key', 'num_our_keys', 'tap_internal_key', 'tap_tree',
                  'tap_subpaths', 'policy_branch', 'policy_address_index')

    def __init__(self, fd, idx):
        super().__init__()

        # things we track
        # self.subpaths = None        # a dictionary if non-empty
        # self.tap_subpaths = None
        # self.redeem_script = None
        # self.witness_script = None

        # this flag is set when we are assuming output will be change (same wallet)
        # self.is_change = False

        self.parse(fd)

    def store(self, kt, key, val):
        if kt == PSBT_OUT_BIP32_DERIVATION:
            if not self.subpaths:
                self.subpaths = {}
            self.subpaths[key[1:]] = val
        elif kt == PSBT_OUT_REDEEM_SCRIPT:
            self.redeem_script = val
        elif kt == PSBT_OUT_WITNESS_SCRIPT:
            self.witness_script = val
        elif kt == PSBT_OUT_TAP_INTERNAL_KEY:
            self.tap_internal_key = val
        elif kt == PSBT_OUT_TAP_TREE:
            self.tap_tree = val
        elif kt == PSBT_OUT_TAP_BIP32_DERIVATION:
            if not self.tap_subpaths:
                self.tap_subpaths = {}
            self.tap_subpaths[key[1:]] = val
        else:
            self.unknowns[key] = val

    def serialize(self, out_fd, my_idx):

        def wr(*a):
            self.write(out_fd, *a)

        if self.subpaths:
            for k in self.subpaths:
                wr(PSBT_OUT_BIP32_DERIVATION, self.subpaths[k], k)

        if self.redeem_script:
            wr(PSBT_OUT_REDEEM_SCRIPT, self.redeem_script)

        if self.witness_script:
            wr(PSBT_OUT_WITNESS_SCRIPT, self.witness_script)

        if self.tap_internal_key:
            wr(PSBT_OUT_TAP_INTERNAL_KEY, self.tap_internal_key)

        if self.tap_tree:
            wr(PSBT_OUT_TAP_TREE, self.tap_tree)

        if self.tap_subpaths:
            for k in self.tap_subpaths:
                wr(PSBT_OUT_TAP_BIP32_DERIVATION, self.tap_subpaths[k], k)

        for k in self.unknowns:
            self.write(out_fd, k[0], self.unknowns[k], k[1:], raw=True)

    def validate(self, out_idx, txo, my_xfp, active_multisig, active_policy=None):
        # Do things make sense for this output?

        # NOTE: We might think it's a change output just because the PSBT
        # creator has given us a key path. However, we must be **very**
        # careful and fully validate all the details.
        # - no output info is needed, in general, so
        #   any output info provided better be right, or fail as "fraud"
        # - before transaction review, double_check_psbt_change_task derives
        #   every output classified as change and validates its public key.
        # - we raise fraud alarms, since these are not innocent errors
        #

        num_ours = self.parse_subpaths(my_xfp)

        if num_ours == 0:
            # - not considered fraud because other signers looking at PSBT may have them
            # - user will see them as normal outputs, which they are from our PoV.
            return

        other_chain = self.other_chain_path(my_xfp)
        if other_chain:
            # Our key on the other network's coin type, refused as an input there is.
            raise FraudulentChangeOutput(out_idx, _on_other_network('Output', out_idx, other_chain))

        # - must match expected address for this output, coming from unsigned txn
        addr_type, addr_or_pubkey, is_segwit = txo.get_address()
        is_taproot = addr_type == 'p2tr'
        taproot_policy = active_policy and active_policy.context == 'tr' and is_taproot

        if active_policy and not taproot_policy and not (active_policy.context == 'wsh' and
                                                         addr_type == 'p2sh' and is_segwit):
            # Owning a destination key does not preserve the policy's spending
            # conditions. Only an exact policy match may be hidden as change.
            self.is_change = False
            return

        # Each kind of output script has its own derivation map: a Taproot output's
        # x-only key is in PSBT_OUT_TAP_BIP32_DERIVATION, any other output's keys are
        # in PSBT_OUT_BIP32_DERIVATION. Only the map for this output's script can make
        # it change. One of our keys in the other map is fraud: the change check could
        # otherwise derive that key, while the output pays a different one.
        if is_taproot:
            keys = {pubkey: path for pubkey, (path, _) in (self.tap_subpaths or {}).items()}
            other_paths = (self.subpaths or {}).values()
        else:
            keys = self.subpaths or {}
            other_paths = [path for path, _ in (self.tap_subpaths or {}).values()]
        if any(path and path[0] in (my_xfp, swab32(my_xfp)) for path in other_paths):
            raise FraudulentChangeOutput(out_idx, CHANGE_WRONG_ACCOUNT_TYPE)

        if taproot_policy:
            if len(keys) == 1 and not any(hashes for _, hashes in self.tap_subpaths.values()):
                # One key in no leaf is a single-key Taproot address, not one of the
                # policy's: shown like any other output.
                self.is_change = False
                return
            # A Taproot policy's own address: its derivations must describe exactly
            # an address the policy derives, or it's fraud. Change is its change
            # branch.
            from policy_errors import WalletPolicyError
            try:
                import chains
                derived = active_policy.match_taproot_change(
                    self.tap_subpaths, txo.scriptPubKey,
                    self.get(self.tap_internal_key) if self.tap_internal_key else None,
                    self.get(self.tap_tree) if self.tap_tree else None,
                    chains.current_chain(), my_xfp)
            except (WalletPolicyError, ValueError, TypeError, KeyError) as exc:
                raise FraudulentChangeOutput(
                    out_idx, "Wallet policy change output does not match: %s" % exc)
            self.policy_branch = derived.branch
            self.policy_address_index = derived.index
            self.is_change = derived.branch == 1
            return

        if len(keys) == 1:
            # p2pk, p2pkh, p2wpkh, p2tr cases
            (expect_pubkey, single_key_path), = keys.items()
            if not single_key_path or single_key_path[0] not in (my_xfp, swab32(my_xfp)):
                # Someone else's key, so not our change.
                return
            expected_addr_format = expected_single_sig_addr_format(single_key_path)
            is_script_wallet_path = not is_taproot and len(single_key_path) >= 2 and \
                (single_key_path[1] & 0x7fffffff) in (45, 48)
        elif is_taproot:
            # Passport only solves single-key Taproot outputs.
            return
        else:
            # P2WSH/P2SH cases need the full set of pubkeys.  Registered wallet
            # policies can reconstruct the output script from those exact
            # derivations; legacy multisig still needs the PSBT script field.
            expect_pubkey = None
            expected_addr_format = None
            is_script_wallet_path = False

        if expect_pubkey and not expected_addr_format:
            if active_multisig and addr_type == 'p2sh' and is_script_wallet_path:
                # A registered 1-of-1 BIP45/BIP48 wallet can have only one of
                # our derivation entries. Let its script validate below.
                expect_pubkey = None
            else:
                # We cannot determine a script-family policy for this metadata.
                # Do not hide the output as change, but preserve compatibility with
                # custom derivation schemes by presenting it to the user.
                return

        if active_multisig and expect_pubkey:
            # A registered multisig's change is one of its own scripts, checked below.
            # A key of this seed alone leaves the quorum, so the output is shown as a
            # payment, as under a wallet policy above.
            self.is_change = False
            return

        if addr_type == 'p2pk':
            # Raw P2PK does not have a supported single-sig derivation policy.
            # Keep it visible instead of classifying it as change.
            return

        # Figure out what the hashed addr should be
        pkh = addr_or_pubkey
        # Whether an output proven ours is change, or a payment shown for review.
        is_change = True

        if addr_type == 'p2sh':
            # P2SH or Multisig output

            # Can be both, or either one depending on address type
            redeem_script = self.get(self.redeem_script) if self.redeem_script else None
            witness_script = self.get(self.witness_script) if self.witness_script else None

            if is_segwit and active_policy:
                # Registered wallet policies are authoritative.  Re-derive the
                # complete script and every key path.  A coordinator may omit
                # PSBT_OUT_WITNESS_SCRIPT for change; the stored policy plus the
                # complete derivation map is sufficient to verify the output.
                # If a witness script is present, match_derivations also checks
                # it exactly.
                from policy_errors import WalletPolicyError
                try:
                    import chains
                    derived, _, _ = active_policy.match_derivations(
                        self.subpaths, txo.scriptPubKey, witness_script,
                        chains.current_chain(), my_xfp)
                except (WalletPolicyError, ValueError, TypeError, KeyError) as exc:
                    raise FraudulentChangeOutput(
                        out_idx, "Wallet policy change output does not match: %s" % exc)
                self.policy_branch = derived.branch
                self.policy_address_index = derived.index
                # branch is the multipath index, so /<2;3>/* uses 1 for change.
                self.is_change = derived.branch == 1
                return

            if not redeem_script and not witness_script:
                # Legacy P2SH/P2WSH validation cannot reconstruct an arbitrary
                # script from derivations alone.
                raise FatalPSBTIssue("Missing redeem/witness script for output #%d" % out_idx)

            if not is_segwit and redeem_script and \
                    len(redeem_script) == 22 and \
                    redeem_script[0] == 0 and redeem_script[1] == 20:

                # it's actually segwit p2pkh inside p2sh
                if expect_pubkey is None or \
                        (expected_addr_format and expected_addr_format != AF_P2WPKH_P2SH):
                    raise FraudulentChangeOutput(out_idx, CHANGE_WRONG_ACCOUNT_TYPE)

                expect_redeem_script = b'\x00\x14' + hash160(expect_pubkey)
                if redeem_script != expect_redeem_script:
                    raise FraudulentChangeOutput(out_idx, CHANGE_ADDRESS_NOT_OURS)

                expect_pkh = hash160(expect_redeem_script)

            else:
                # Multisig change output, for wallet we're supposed to be a part of.
                # - our key must be part of it
                # - must look like input side redeem script (same fingerprints)
                # - assert M/N structure of output to match any inputs we have signed in PSBT!
                # - assert all provided pubkeys are in redeem script, not just ours
                # - we get all of that by re-constructing the script from our wallet details

                # it cannot be change if it doesn't precisely match our multisig setup
                if not active_multisig:
                    # - might be a p2sh output for another wallet that isn't us
                    # - not fraud, just an output with more details than we need.
                    self.is_change = False
                    return

                if is_segwit and not witness_script:
                    # A P2WSH output pays the hash of its witness script, so only
                    # that script, not a redeem script, can show what it pays.
                    raise FatalPSBTIssue("Missing witness script for output #%d" % out_idx)

                # redeem script must be exactly what we expect
                # - pubkeys will be reconstructed from derived paths here
                # - BIP45, BIP67 rules applied
                # - p2sh-p2wsh needs witness script here, not redeem script value
                # - if details provided in output section, must our match multisig wallet
                # - every cosigner's key must be on the same suffix (SFT-8765)
                try:
                    suffix = active_multisig.validate_script(witness_script or redeem_script,
                                                             subpaths=self.subpaths, same_suffix=True)
                except BaseException:
                    raise FraudulentChangeOutput(out_idx, CHANGE_MULTISIG_SETUP_MISMATCH)

                # Change only where wallets look for it: on a suffix they scan, in the
                # wallet's script type. An import that names no format falls back to P2SH,
                # so a P2SH wallet takes any type. Anywhere else, the output is ours but
                # shown as a payment for review, as for single-sig paths we don't
                # recognise. Either way, the checks below must prove the script is the
                # one the output pays, or the output is refused.
                out_fmt = AF_P2WSH if is_segwit else AF_P2WSH_P2SH if witness_script else AF_P2SH
                is_change = active_multisig.scans_change(suffix) and \
                    active_multisig.addr_fmt in (AF_P2SH, out_fmt)

                if is_segwit:
                    # p2wsh case
                    # - need witness script and check it's hash against proposed p2wsh value
                    assert len(addr_or_pubkey) == 32
                    expect_wsh = trezorcrypto.sha256(witness_script).digest()
                    if expect_wsh != addr_or_pubkey:
                        raise FraudulentChangeOutput(out_idx, CHANGE_ADDRESS_NOT_OURS)

                    self.is_change = is_change
                    return

                if witness_script:
                    # p2sh-p2wsh case (because it had witness script)
                    expect_rs = b'\x00\x20' + trezorcrypto.sha256(witness_script).digest()

                    if redeem_script and expect_rs != redeem_script:
                        # iff they provide a redeeem script, then it needs to match
                        # what we expect it to be
                        raise FraudulentChangeOutput(out_idx, CHANGE_ADDRESS_NOT_OURS)

                    expect_pkh = hash160(expect_rs)
                else:
                    # old BIP16 style; looks like payment addr
                    expect_pkh = hash160(redeem_script)

        elif addr_type == 'p2pkh':
            # input is hash160 of a single public key
            assert len(addr_or_pubkey) == 20

            actual_addr_format = AF_P2WPKH if is_segwit else AF_CLASSIC
            if expected_addr_format and actual_addr_format != expected_addr_format:
                raise FraudulentChangeOutput(out_idx, CHANGE_WRONG_ACCOUNT_TYPE)

            expect_pkh = hash160(expect_pubkey)
        elif addr_type == 'p2tr':
            if expected_addr_format and expected_addr_format != AF_P2TR:
                raise FraudulentChangeOutput(out_idx, CHANGE_WRONG_ACCOUNT_TYPE)
            expect_pkh = output_script(expect_pubkey, None)[2:]
        else:
            # we don't know how to "solve" this type of input
            return

        if pkh != expect_pkh:
            raise FraudulentChangeOutput(out_idx, CHANGE_ADDRESS_NOT_OURS)

        # Before the review, double_check_psbt_change_task derives this exact key to
        # prove it's ours.
        self.change_key = expect_pubkey
        self.is_change = is_change


# Track details of each input of PSBT
#
# Per-input state that has to outlive one pass over the inputs lives in fixed-size
# records instead of Python objects. Every pass parses the inputs it needs again from
# flash, so each input only adds its record, which is outside the heap
# (mem.psbt_records()); on the device its signature goes to flash.
_REC_SIZE = const(16)

# Inputs between explicit garbage collections in the per-input loops. Each one takes
# about 18 ms on the device, and the loops no longer keep anything per input.
_GC_EVERY = const(10)

# Record layout, little-endian: map offset (3 bytes), amount (7), flags (1), key bits
# (2), signature reference (3). The PSBT area and the signature store are both under
# 16 MB, and 7 bytes hold more than 30 times MAX_MONEY. A value that doesn't fit is an
# error, never cut short.
_REC_POS = const(0)
_REC_AMOUNT = const(3)
_REC_FLAGS = const(10)
_REC_KEYS = const(11)
_REC_SIG = const(13)
_F_FULLY_SIGNED = const(0x01)
_F_SEGWIT = const(0x02)
_F_MULTISIG = const(0x04)
_F_P2SH = const(0x08)
_F_KEY = const(0x10)            # required_key is set (see _InputTable.set_key)
_F_KEY_SET = const(0x20)        # ... and is a set of keys
_F_TAPROOT = const(0x40)        # spends a Taproot output
_F_AMOUNT_PROVEN = const(0x80)  # amount bound to its outpoint (see consider_inputs)

# Key bits index the input's derivation keys in the order they appear in the PSBT.
_MAX_KEY_BITS = const(16)

_NO_AMOUNT = 0xffffffffffffff
_NO_SIG = 0xffffff

# The record of an input nothing is known about yet: no amount, no signature.
_EMPTY_REC = b'\x00' * 3 + b'\xff' * 7 + b'\x00' * 3 + b'\xff' * 3

# Tables given mem.psbt_records() so far; the newest one has them.
_records_lent = 0

_SIG_ONE = const(1)             # added_sig: (pubkey, signature)
_SIG_MANY = const(2)            # added_sigs: {pubkey: signature}
_SIG_TAP = const(3)             # tap_key_sig
# A Taproot wallet policy's signatures: (b'', key path signature) and
# (x-only key + leaf hash, script path signature).
_SIG_TAP_POLICY = const(4)


def _get_uint(buf, off, size):
    value = 0
    for i in range(off + size - 1, off - 1, -1):
        value = (value << 8) | buf[i]
    return value


def _set_uint(buf, off, size, value):
    if not 0 <= value < (1 << (8 * size)):
        raise ValueError('%d does not fit in %d bytes' % (value, size))
    for i in range(off, off + size):
        buf[i] = value & 0xff
        value >>= 8


def _flag(bit):
    return property(lambda self: self._tbl.get_flag(self._idx, bit),
                    lambda self, on: self._tbl.set_flag(self._idx, bit, on))


def _is_p2wpkh(redeem_script):
    # Witness version 0 and a 20-byte push: P2WPKH nested in P2SH.
    return len(redeem_script) == 22 and redeem_script[0] == 0 and redeem_script[1] == 20


def _spends_tap_script(inp):
    # A leaf script, or a derivation with leaf hashes, before validate() parses them.
    # A derivation's value starts with its count of leaf hashes. Only that byte is
    # read: the whole value may not fit in the heap that is left.
    return bool(inp.tap_leaf_scripts) or any(
        inp.get((pos, min(size, 1))) not in (b'', b'\x00')
        for pos, size in inp.tap_subpaths.values())


class _SigStore:
    # Signatures added while signing, appended to 1 KB chunks. A reference is the
    # chunk index in the top 16 bits and the offset in the bottom 16.
    CHUNK = 1024

    def __init__(self):
        self.chunks = []
        self.used = 0

    def add(self, kind, items):
        size = 2 + sum(2 + len(pk) + len(sig) for pk, sig in items)
        if not self.chunks or self.used + size > len(self.chunks[-1]):
            self.chunks.append(bytearray(max(self.CHUNK, size)))
            self.used = 0
        buf = self.chunks[-1]
        start = self.used
        buf[start] = kind
        buf[start + 1] = len(items)
        pos = start + 2
        for pk, sig in items:
            for part in (pk, sig):
                buf[pos] = len(part)
                buf[pos + 1:pos + 1 + len(part)] = part
                pos += 1 + len(part)
        self.used = pos
        return ((len(self.chunks) - 1) << 16) | start

    def get(self, ref):
        buf = self.chunks[ref >> 16]
        pos = ref & 0xffff
        kind, count = buf[pos], buf[pos + 1]
        pos += 2
        items = []
        for _ in range(count):
            parts = []
            for _ in range(2):
                ll = buf[pos]
                parts.append(bytes(buf[pos + 1:pos + 1 + ll]))
                pos += 1 + ll
            items.append(tuple(parts))
        return kind, items


class _FlashSigStore:
    # The same store in the outgoing half of the PSBT area in SPI flash, which
    # nothing else uses while signing, so signatures take no heap at all. A reference
    # is the entry's offset. Signatures aren't secret, and one changed in flash only
    # makes the transaction invalid.
    def __init__(self, count, extra=0):
        from sffile import SFFile
        from public_constants import TXN_OUTPUT_OFFSET, MAX_TXN_LEN
        # Room for one entry per input: two keys and two signatures at most each
        # for the common cases, plus extra for the Taproot policy inputs that need
        # more; add() fails cleanly if it runs out.
        size = count * 220 + 256 + extra
        if size > MAX_TXN_LEN:
            # Past the outgoing half of the PSBT area.
            raise FatalPSBTIssue('This transaction needs more signatures than Passport can hold. '
                                 'Spend fewer inputs at once.')
        self.fd = SFFile(TXN_OUTPUT_OFFSET, max_size=size)

    async def erase(self):
        await self.fd.erase()

    def add(self, kind, items):
        entry = bytearray([kind, len(items)])
        for pk, sig in items:
            for part in (pk, sig):
                entry.append(len(part))
                entry.extend(part)
        ref = self.fd.tell()
        self.fd.write(entry)
        # write() returns once the last page program has started. The next input is
        # read from the same chip, and a read while it is still programming fails.
        self.fd.sf.wait_done()
        return ref

    def get(self, ref):
        fd = self.fd
        end = fd.tell()
        try:
            fd.seek(ref)
            kind, count = fd.read(2)
            items = []
            for _ in range(count):
                pk = fd.read(fd.read(1)[0])
                sig = fd.read(fd.read(1)[0])
                items.append((pk, sig))
        finally:
            # Writes only append, at the end.
            fd.seek(end)
        return kind, items


class _InputTable:
    # Sequence of the PSBT's inputs. Indexing parses that input from flash and returns
    # a new psbtInputProxy whose learned state (flags, amount, chosen key, signatures)
    # reads and writes this table, so it survives the proxy.
    #
    # A PSBT's records are in mem.psbt_records(), which the next PSBT read takes over and
    # the camera writes over when it runs. Only one PSBT is open at a time, and nothing
    # uses the camera while one is. If either ever happened, the next use of a record
    # fails rather than reading what replaced it.
    def __init__(self, fd, count, my_xfp, records=None):
        global _records_lent
        self.fd = fd
        self.count = count
        self.my_xfp = my_xfp
        if records is None:
            # A stand-alone input (tests) keeps its record in the heap.
            records = bytearray(count * _REC_SIZE)
            self.lease = None
        else:
            _records_lent += 1
            self.lease = _records_lent
        self.camera_uses = mem.camera_uses()
        self.records = memoryview(records)[:count * _REC_SIZE]
        assert len(self.records) == count * _REC_SIZE, 'too many inputs'
        for off in range(0, count * _REC_SIZE, _REC_SIZE):
            self.records[off:off + _REC_SIZE] = _EMPTY_REC
        self.other_keys = {}
        # Two bytes per input: 0, or for an input of the active wallet policy, 1 + the
        # position in policy_leaves of where Passport signs. The spend plans themselves
        # aren't kept: their small objects, left between the garbage of each input's
        # check, break up the heap until the screen can't be drawn.
        self.policy_refs = bytearray(count * 2)
        self.policy_leaves = []
        self.sigs = _SigStore()
        # Set once psbtObject.validate() has seen every input.
        self.validated = False

    def __len__(self):
        return self.count

    def __getitem__(self, idx):
        if not 0 <= idx < self.count:
            raise IndexError(idx)
        self.fd.seek(self.get_pos(idx))
        return psbtInputProxy(self.fd, idx, self)

    def __iter__(self):
        for idx in range(self.count):
            yield self[idx]

    def _rec(self, idx):
        if mem.camera_uses() != self.camera_uses:
            raise RuntimeError('Input records lost to the camera')
        if self.lease is not None and self.lease != _records_lent:
            raise RuntimeError('Input records taken by another PSBT')
        return self.records, idx * _REC_SIZE

    def get_pos(self, idx):
        buf, off = self._rec(idx)
        return _get_uint(buf, off + _REC_POS, 3)

    def set_pos(self, idx, pos):
        buf, off = self._rec(idx)
        _set_uint(buf, off + _REC_POS, 3, pos)

    def get_amount(self, idx):
        buf, off = self._rec(idx)
        value = _get_uint(buf, off + _REC_AMOUNT, 7)
        return None if value == _NO_AMOUNT else value

    def set_amount(self, idx, value):
        if value is None:
            value = _NO_AMOUNT
        elif not 0 <= value < _NO_AMOUNT:
            raise ValueError('Input #%d: amount out of range' % idx)
        buf, off = self._rec(idx)
        _set_uint(buf, off + _REC_AMOUNT, 7, value)

    def get_flag(self, idx, bit):
        buf, off = self._rec(idx)
        return bool(buf[off + _REC_FLAGS] & bit)

    def segwit_amount(self, idx):
        # The checked amount of a segwit input, or None, without parsing it again.
        if self.get_flag(idx, _F_SEGWIT):
            return self.get_amount(idx)
        return None

    def amount_proven(self, idx):
        return self.get_flag(idx, _F_AMOUNT_PROVEN)

    def set_flag(self, idx, bit, on):
        buf, off = self._rec(idx)
        if on:
            buf[off + _REC_FLAGS] |= bit
        else:
            buf[off + _REC_FLAGS] &= ~bit

    def get_key(self, idx, inp):
        buf, off = self._rec(idx)
        flags = buf[off + _REC_FLAGS]
        if not flags & _F_KEY:
            return None
        other = self.other_keys.get(idx)
        if other is not None:
            return other
        bits = unpack_from('<H', buf, off + _REC_KEYS)[0]
        keys = [inp._key_order[i] for i in range(_MAX_KEY_BITS) if bits & (1 << i)]
        if flags & _F_KEY_SET:
            return set(keys)
        return keys[0]

    def set_key(self, idx, value, inp):
        buf, off = self._rec(idx)
        flags = buf[off + _REC_FLAGS] & ~(_F_KEY | _F_KEY_SET)
        self.other_keys.pop(idx, None)
        bits = 0
        if value is not None:
            flags |= _F_KEY
            is_set = isinstance(value, set)
            if is_set:
                flags |= _F_KEY_SET
            for key in (value if is_set else (value,)):
                try:
                    i = inp._key_order.index(key)
                except ValueError:
                    i = _MAX_KEY_BITS
                if i >= _MAX_KEY_BITS:
                    # Not one of the input's first 16 derivation keys: keep it as is.
                    self.other_keys[idx] = value
                    bits = 0
                    break
                bits |= 1 << i
        buf[off + _REC_FLAGS] = flags
        pack_into('<H', buf, off + _REC_KEYS, bits)

    def get_policy_leaves(self, idx):
        ref = _get_uint(self.policy_refs, idx * 2, 2)
        return self.policy_leaves[ref - 1] if ref else None

    def set_policy_leaves(self, idx, leaves):
        # Most inputs of a transaction sign in the same leaves, kept once.
        if leaves not in self.policy_leaves:
            self.policy_leaves.append(leaves)
        _set_uint(self.policy_refs, idx * 2, 2, 1 + self.policy_leaves.index(leaves))

    def get_sig(self, idx):
        buf, off = self._rec(idx)
        ref = _get_uint(buf, off + _REC_SIG, 3)
        if ref == _NO_SIG:
            return 0, None
        return self.sigs.get(ref)

    def set_sig(self, idx, kind, items):
        ref = self.sigs.add(kind, items)
        if not 0 <= ref < _NO_SIG:
            raise ValueError('Input #%d: signature store full' % idx)
        buf, off = self._rec(idx)
        _set_uint(buf, off + _REC_SIG, 3, ref)


# Defined, but Passport doesn't sign with them.
_OTHER_SIGHASHES = [SIGHASH_NONE, SIGHASH_SINGLE, SIGHASH_ALL | SIGHASH_ANYONECANPAY,
                    SIGHASH_NONE | SIGHASH_ANYONECANPAY, SIGHASH_SINGLE | SIGHASH_ANYONECANPAY]


class psbtInputProxy(psbtProxy):
    part_sig = _NO_ENTRIES
    tap_subpaths = _NO_ENTRIES
    tap_script_sigs = _NO_ENTRIES
    tap_leaf_scripts = _NO_ENTRIES
    unknowns = _NO_ENTRIES

    # just need to store a simple number for these
    short_values = {PSBT_IN_SIGHASH_TYPE}

    # only part-sigs have a key to be stored.
    no_keys = {PSBT_IN_NON_WITNESS_UTXO, PSBT_IN_WITNESS_UTXO, PSBT_IN_SIGHASH_TYPE,
               PSBT_IN_REDEEM_SCRIPT, PSBT_IN_WITNESS_SCRIPT, PSBT_IN_FINAL_SCRIPTSIG,
               PSBT_IN_FINAL_SCRIPTWITNESS, PSBT_IN_TAP_KEY_SIG, PSBT_IN_TAP_INTERNAL_KEY,
               PSBT_IN_TAP_MERKLE_ROOT}

    blank_flds = ('unknowns',
                  'utxo', 'witness_utxo', 'sighash',
                  'redeem_script', 'witness_script', 'num_our_keys',
                  'scriptSig', 'scriptCode',
                  'tap_internal_key', '_tap_key_sig_raw', 'tap_merkle_root')

    # What validation and signing learn about the input is kept in the input table
    # (see _InputTable), not on this object, which only lives for one pass.
    fully_signed = _flag(_F_FULLY_SIGNED)
    is_segwit = _flag(_F_SEGWIT)
    is_multisig = _flag(_F_MULTISIG)
    is_p2sh = _flag(_F_P2SH)
    is_taproot = _flag(_F_TAPROOT)
    amount_proven = _flag(_F_AMOUNT_PROVEN)

    def __init__(self, fd, idx, table=None):
        # Not super().__init__(): unknowns stays the shared empty map until used.
        self.fd = None
        self.subpaths = {}          # will typically be non-empty for all inputs
        self._key_order = []        # derivation keys in PSBT order, for the input table

        if table is None:
            # A stand-alone input (tests) keeps its state in a table of its own.
            table = _InputTable(None, 1, None)
            idx = 0
        self._tbl = table
        self._idx = idx

        self.parse(fd, check_keys=not table.validated)

        if table.validated:
            # Parsed again for a later pass: redo what validate() derives from the
            # PSBT itself, which isn't stored.
            self.parse_subpaths(table.my_xfp)
            if self.sighash is None:
                self.sighash = SIGHASH_DEFAULT if self.is_taproot else SIGHASH_ALL

    @property
    def amount(self):
        return self._tbl.get_amount(self._idx)

    @amount.setter
    def amount(self, value):
        self._tbl.set_amount(self._idx, value)

    @property
    def required_key(self):
        return self._tbl.get_key(self._idx, self)

    @required_key.setter
    def required_key(self, value):
        self._tbl.set_key(self._idx, value, self)

    @property
    def policy_leaves(self):
        # Where Passport signs in an input of the active wallet policy, as its spend
        # plan's leaves, or None if the input isn't one or needs only other signers.
        return self._tbl.get_policy_leaves(self._idx)

    @policy_leaves.setter
    def policy_leaves(self, leaves):
        self._tbl.set_policy_leaves(self._idx, leaves)

    @property
    def added_sig(self):
        kind, items = self._tbl.get_sig(self._idx)
        return items[0] if kind == _SIG_ONE else None

    @added_sig.setter
    def added_sig(self, value):
        self._tbl.set_sig(self._idx, _SIG_ONE, [value])

    @property
    def added_sigs(self):
        kind, items = self._tbl.get_sig(self._idx)
        return dict(items) if kind == _SIG_MANY else None

    @added_sigs.setter
    def added_sigs(self, value):
        self._tbl.set_sig(self._idx, _SIG_MANY, list(value.items()))

    @property
    def added_tap_sig(self):
        # The key path signature we added, not one the PSBT came with. A policy's plan
        # keeps it under an empty key, beside its script path ones.
        kind, items = self._tbl.get_sig(self._idx)
        if kind in (_SIG_TAP, _SIG_TAP_POLICY):
            for key, sig in items:
                if not key:
                    return sig
        return None

    @property
    def tap_key_sig(self):
        # The signature we added, or else the one the PSBT came with.
        return self.added_tap_sig or self._tap_key_sig_raw

    @tap_key_sig.setter
    def tap_key_sig(self, value):
        self._tbl.set_sig(self._idx, _SIG_TAP, [(b'', value)])

    @property
    def added_tap_script_sigs(self):
        # The script path signatures we added for a Taproot wallet policy, by x-only
        # key and leaf hash.
        kind, items = self._tbl.get_sig(self._idx)
        if kind != _SIG_TAP_POLICY:
            return {}
        return {key: sig for key, sig in items if key}

    def set_taproot_policy_sigs(self, key_sig, script_sigs):
        items = [(b'', key_sig)] if key_sig else []
        items.extend(script_sigs)
        self._tbl.set_sig(self._idx, _SIG_TAP_POLICY, items)

    def validate(self, idx, txin, my_xfp):
        # Validate this txn input: given deserialized CTxIn and maybe witness

        # TODO: tighten these
        if self.witness_script:
            assert self.witness_script[1] >= 30
        if self.redeem_script:
            assert self.redeem_script[1] >= 22

        # require path for each addr, check some are ours

        # rework the pubkey => subpath mapping
        self.parse_subpaths(my_xfp)

        # Whether the input is Taproot comes from the output it spends, never from the
        # fields the PSBT gives: its sighash types, digest and signature follow from
        # it. BIP-371's Taproot fields belong on Taproot inputs only. Without a UTXO,
        # consider_inputs() refuses the PSBT.
        utxo = self.get_utxo(txin.prevout.n) if self.has_utxo() else None
        self.is_taproot = utxo is not None and utxo.is_p2tr()
        if utxo is not None and not self.is_taproot and (
                self.tap_subpaths or self.tap_leaf_scripts or self.tap_script_sigs or
                self.tap_internal_key or self.tap_merkle_root or self._tap_key_sig_raw):
            raise FatalPSBTIssue("Input #%d: Taproot fields for a UTXO that isn't Taproot" % idx)
        del utxo

        if self.sighash is None:
            # Taproot PSBTs can be built with no explicit sighash
            self.sighash = SIGHASH_DEFAULT if self.is_taproot else SIGHASH_ALL

        # Which types are supported depends on how this input gets signed.
        # SIGHASH_DEFAULT only exists for taproot (BIP-341); elsewhere zero is not a
        # defined hash type, so the signers below have nothing to do with it.
        # - someday we will expand to other types, but not yet
        supported = VALID_SIGHASHES if self.is_taproot else [SIGHASH_ALL]
        if not self.num_our_keys:
            # Not Passport's to sign. Its signatures on the other inputs commit to
            # this one whatever its type, so any defined type will do.
            supported = supported + _OTHER_SIGHASHES

        if self.sighash not in supported:
            raise FatalPSBTIssue('Input #%d: unsupported sighash type %d' % (idx, self.sighash))

        # How complete is the set of signatures so far?
        # - assuming PSBT creator doesn't give us extra data not required
        # - seems harmless if they fool us into thinking already signed; we do nothing
        # - could also look at pubkey needed vs. sig provided
        # - could consider structure of MofN in p2sh cases
        num_subpaths = len(self.subpaths)

        if self.is_taproot:
            # For key-path taproot signing, presence of tap_key_sig means the input is signed.
            self.fully_signed = self._tap_key_sig_raw is not None
        elif num_subpaths > 0:
            self.fully_signed = len(self.part_sig) >= num_subpaths
        else:
            # No signatures at all yet for this input (typical non multisig)
            self.fully_signed = False

        other_chain = None if self.fully_signed else self.other_chain_path(my_xfp)
        if other_chain:
            # The other network's coins, which the review would show as this network's.
            raise FatalPSBTIssue(_on_other_network('Input', idx, other_chain))

        if self.utxo:
            # Important: they might be trying to trick us with an un-related
            # funding transaction (UTXO) that does not match the input signature we're making
            # (but if it's segwit, the ploy wouldn't work, Segwit FtW)
            # - challenge: it's a straight dsha256() for old serializations, but not for newer
            #   segwit txn's... plus I don't want to deserialize it here.
            try:
                observed = uint256_from_bytes(calc_txid(self.fd, self.utxo))
            except BaseException:
                raise AssertionError("Trouble parsing UTXO given for input #%d" % idx)

            assert txin.prevout.hash == observed, "utxo hash mismatch for input #%d" % idx

    def has_utxo(self):
        # do we have a copy of the corresponding UTXO?
        return bool(self.utxo) or bool(self.witness_utxo)

    def get_utxo(self, idx):
        # Load up the TxOut for specific output of the input txn associated with this in PSBT
        # Aka. the "spendable" for this input #.
        # - preserve the file pointer
        # - nValue needed for total_value_in, but all fields needed for signing
        #
        fd = self.fd
        old_pos = fd.tell()

        witness_utxo = None
        if self.witness_utxo:
            # Load the compact output. If the full previous transaction is also
            # present, its hash-bound output is loaded below and must match.
            self.is_segwit = True

            fd.seek(self.witness_utxo[0])
            witness_utxo = CTxOut()
            witness_utxo.deserialize(fd)

            if not self.utxo:
                fd.seek(old_pos)
                return witness_utxo

        assert self.utxo, 'no utxo'

        # skip over all the parts of the txn we don't care about, without
        # fully parsing it... pull out a single TXO
        fd.seek(self.utxo[0])

        _, marker, flags = unpack("<iBB", fd.read(6))
        wit_format = (marker == 0 and flags != 0x0)
        if not wit_format:
            # rewind back over marker+flags
            fd.seek(-2, 1)

        # How many ins? We accept zero here because utxo's inputs might have been
        # trimmed to save space, and we have test cases like that.
        num_in = deser_compact_size(fd)
        _skip_n_objs(fd, num_in, 'CTxIn')

        num_out = deser_compact_size(fd)
        assert idx < num_out, "not enuf outs"
        _skip_n_objs(fd, idx, 'CTxOut')

        utxo = CTxOut()
        utxo.deserialize(fd)

        # ... followed by more outs, and maybe witness data, but we don't care ...

        fd.seek(old_pos)

        if witness_utxo:
            assert witness_utxo.nValue == utxo.nValue and \
                witness_utxo.scriptPubKey == utxo.scriptPubKey, \
                "witness/non-witness UTXO mismatch for input #%d" % idx

        return utxo

    def _script_info(self, utxo, my_idx):
        # The input's script type and the scripts its signature commits to, worked out
        # from its UTXO and the scripts in the PSBT. Validation uses this to choose the
        # key, and the signer calls it again on the same bytes (after checking the
        # PSBT's hash), so what gets signed is what was validated.
        # Returns (addr_type, addr, addr_is_segwit, redeem_script, scriptSig,
        # scriptCode, flags), where flags holds _F_SEGWIT, _F_MULTISIG and _F_P2SH.
        addr_type, addr, addr_is_segwit = utxo.get_address()
        # The scripts decide, never which field gave the UTXO.
        flags = _F_SEGWIT if addr_is_segwit else 0
        redeem_script = None

        if addr_type == 'p2sh':
            flags |= _F_P2SH

            # The UTXO pays a hash of the script, and the PSBT's script must hash to
            # it. Otherwise the keys found in that script say nothing about who owns
            # the input, nor about its amount.
            if self.witness_script:
                redeem_script = self.get(self.witness_script)
                program = trezorcrypto.sha256(redeem_script).digest()
                if not addr_is_segwit:
                    # P2SH-P2WSH: the P2SH script is the witness program, and so must
                    # be a redeem script the PSBT gives.
                    nested = b'\x00\x20' + program
                    if self.redeem_script and self.get(self.redeem_script) != nested:
                        raise FatalPSBTIssue("Input #%d: its scripts don't match its UTXO" % my_idx)
                    program = hash160(nested)
                    addr_type = 'p2sh-p2wsh'
            elif self.redeem_script and not addr_is_segwit:
                redeem_script = self.get(self.redeem_script)
                program = hash160(redeem_script)
            else:
                raise FatalPSBTIssue("Missing redeem/witness script for input #%d" % my_idx)

            if program != addr:
                raise FatalPSBTIssue("Input #%d: its scripts don't match its UTXO" % my_idx)
            script_sig = redeem_script

            if self.witness_script:
                # multiple keys involved, we probably can't do the finalize step
                flags |= _F_SEGWIT | _F_MULTISIG
            elif _is_p2wpkh(redeem_script):
                # it's actually segwit p2pkh inside p2sh
                addr_type = 'p2sh-p2wpkh'
                addr = redeem_script[2:22]
                flags |= _F_SEGWIT
            else:
                flags |= _F_MULTISIG
        else:
            # p2pkh, p2pk and p2tr: get_address() rejects every other script
            script_sig = utxo.scriptPubKey

        if self.witness_utxo and not flags & _F_SEGWIT:
            # A witness UTXO is only for SegWit outputs (BIP-174). A legacy signature
            # commits to no amount, so only the previous transaction can prove this
            # one's, and a SegWit signature for it would be invalid.
            raise FatalPSBTIssue('Input #%d is described as SegWit, but its UTXO is not' % my_idx)

        script_code = None
        if flags & _F_SEGWIT:
            if 'pkh' in addr_type:
                # This comment from <https://bitcoincore.org/en/segwit_wallet_dev/>:
                #
                #   Please note that for a P2SH-P2WPKH, the scriptCode is always 26
                #   bytes including the leading size byte, as 0x1976a914{20-byte keyhash}88ac,
                #   NOT the redeemScript nor scriptPubKey
                #
                # Also need this scriptCode for native segwit p2pkh
                #
                assert not flags & _F_MULTISIG
                script_code = b'\x19\x76\xa9\x14' + addr + b'\x88\xac'
            elif addr_type != 'p2tr':
                # Segwit P2SH. We need the witness script to be provided.
                if not self.witness_script:
                    raise FatalPSBTIssue('Need witness script for input #%d' % my_idx)

                # "scriptCode is witnessScript preceeded by a
                #  compactSize integer for the size of witnessScript"
                script_code = ser_string(self.get(self.witness_script))

        return addr_type, addr, addr_is_segwit, redeem_script, script_sig, script_code, flags

    def _make_plan(self, policy, my_idx, my_xfp, script_pubkey):
        # What Passport signs for this input as one of the policy's, or None if only
        # other signers are needed. Raises unless the input is exactly the policy's.
        import chains
        if policy.context == 'wsh':
            return policy.make_spend_plan(
                my_idx, self.subpaths, script_pubkey, self.get(self.witness_script),
                chains.current_chain(), my_xfp, self.sighash)
        leaf_scripts = {bytes(block): self.get(ref) for block, ref in self.tap_leaf_scripts.items()}
        internal_key = self.get(self.tap_internal_key) if self.tap_internal_key else None
        merkle_root = self.get(self.tap_merkle_root) if self.tap_merkle_root else None
        # The plan leaves out the script path signatures given already. With a key path
        # one, the input is fully signed and never gets here.
        return policy.make_taproot_spend_plan(
            my_idx, self.tap_subpaths, leaf_scripts, internal_key, merkle_root, script_pubkey,
            chains.current_chain(), my_xfp, self.sighash, self.tap_script_sigs)

    def checked_plan(self, psbt, my_idx, script_pubkey):
        # The spend plan of a policy input for the signer, made again from the bytes that
        # were validated, as signing_scripts() does. It must sign where the review showed.
        plan = self._make_plan(psbt.active_policy, my_idx, psbt.my_xfp, script_pubkey)
        if plan is None or plan.leaves != self.policy_leaves:
            raise AssertionError('Input #%d changed after it was checked' % my_idx)
        return plan

    def _match_policy(self, my_idx, my_xfp, psbt, context, script_pubkey):
        # Whether this input belongs to exactly one registered policy of this script
        # type, which becomes the active one, and its spend plan.
        from common import settings
        if not settings.get('wallet_policies', []):
            return False, None
        if psbt.policies is None:
            # Read once: each read checks the policies' MACs with the seed.
            from wallet_policy import WalletPolicyRegistry
            psbt.policies = list(WalletPolicyRegistry(settings).iter_policies(xfp2str(my_xfp).lower()))
        matches = []
        for policy in psbt.policies:
            if policy.context != context:
                continue
            try:
                matches.append((policy, self._make_plan(policy, my_idx, my_xfp, script_pubkey)))
            except MemoryError:
                raise
            except Exception:
                pass
        if len(matches) > 1:
            raise FatalPSBTIssue('Input #%d matches multiple wallet policies' % my_idx)
        if not matches:
            return False, None
        policy, plan = matches[0]
        if psbt.active_multisig:
            raise FatalPSBTIssue('Cannot mix registered wallet policy and legacy multisig inputs')
        if psbt.active_policy and psbt.active_policy.policy_id != policy.policy_id:
            raise FatalPSBTIssue('Cannot sign inputs from multiple wallet policies')
        psbt.active_policy = policy
        return True, plan

    def signing_scripts(self, utxo, my_idx):
        # scriptSig and scriptCode for signing, rebuilt from the bytes that were
        # validated. The script type has to come out as validation stored it.
        _, _, _, _, script_sig, script_code, flags = self._script_info(utxo, my_idx)
        stored = (_F_SEGWIT if self.is_segwit else 0) | \
            (_F_MULTISIG if self.is_multisig else 0) | (_F_P2SH if self.is_p2sh else 0)
        if flags != stored:
            raise AssertionError('Input #%d changed after it was checked' % my_idx)
        return script_sig, script_code

    def takes_given_sig(self, utxo):
        # Whether finalize() can put the signature this input came with into the final
        # transaction, as it puts ours. Taproot: a key path signature on a P2TR UTXO,
        # whose derivations say whose key it is. Otherwise one key, the one a P2PKH,
        # P2WPKH or P2SH-P2WPKH UTXO pays. Sets the script type finalize() reads for it.
        if self.tap_subpaths:
            if self._tap_key_sig_raw is None or utxo.get_address()[0] != 'p2tr':
                return False
            self.is_segwit = True
            return True
        if len(self.part_sig) != 1:
            return False
        pubkey = next(iter(self.part_sig))
        # P2WPKH is reported as 'p2pkh', with is_segwit set.
        addr_type, addr, is_segwit = utxo.get_address()
        is_p2sh = addr_type == 'p2sh' and not is_segwit
        if is_p2sh:
            nested = b'\x00\x14' + hash160(pubkey)
            if not self.redeem_script or self.get(self.redeem_script) != nested or \
                    hash160(nested) != addr:
                return False
            is_segwit = True
        elif addr_type != 'p2pkh' or hash160(pubkey) != addr:
            return False
        elif not is_segwit and self.witness_utxo:
            # get_utxo() took it for SegWit, and its amount is checked as SegWit.
            return False
        if is_segwit and len(pubkey) != 33:
            return False
        self.is_segwit = is_segwit
        self.is_p2sh = is_p2sh
        return True

    def given_sig(self):
        # (pubkey, signature) of the one signature this input came with
        pubkey, ref = next(iter(self.part_sig.items()))
        return pubkey, self.get(ref)

    def signed_only_by(self, my_xfp):
        # Whether every signature this input came with is by a key with our fingerprint.
        # A Taproot key path one is by the key whose derivation has no leaf hashes.
        mine = (my_xfp, swab32(my_xfp))
        if self.is_taproot:
            return any(path and path[0] in mine and not hashes
                       for path, hashes in self.tap_subpaths.values())
        return bool(self.part_sig) and all(
            pubkey in self.subpaths and self.subpaths[pubkey][0] in mine for pubkey in self.part_sig)

    def has_our_sig(self, my_xfp):
        # Whether any signature this input came with is by a key with our fingerprint.
        mine = (my_xfp, swab32(my_xfp))
        if self.is_taproot:
            if self._tap_key_sig_raw is not None and self.signed_only_by(my_xfp):
                return True
            # A script path signature is under its x-only key and leaf hash.
            keys = [key[:32] for key in self.tap_script_sigs]
            return any(path and path[0] in mine and xonly in keys
                       for xonly, (path, _) in self.tap_subpaths.items())
        return any(pubkey in self.subpaths and self.subpaths[pubkey][0] in mine for pubkey in self.part_sig)

    def determine_my_signing_key(self, my_idx, utxo, my_xfp, psbt, already_signed=False):
        # See what it takes to sign this particular input
        # - type of script
        # - which pubkey needed
        # - scriptSig value
        # - also validates redeem_script when present
        # - already_signed: only find the wallet or policy of an input that our keys have
        #   signed, as if they hadn't. There is still no key left to sign it with.

        self.amount = utxo.nValue

        if (not self.subpaths and not self.tap_subpaths) or self.fully_signed:
            # without xfp+path we will not be able to sign this input
            # - okay if fully signed
            # - okay if payjoin or other multi-signer (not multisig) txn
            self.required_key = None
            if self.fully_signed and self.takes_given_sig(utxo):
                psbt.presigned_final.add(my_idx)
            return

        addr_type, addr_or_pubkey, addr_is_segwit, redeem_script, script_sig, script_code, flags = \
            self._script_info(utxo, my_idx)
        self.is_segwit = flags & _F_SEGWIT
        self.is_multisig = flags & _F_MULTISIG
        self.is_p2sh = flags & _F_P2SH
        self.scriptSig = script_sig
        self.scriptCode = script_code

        which_key = None
        matched_policy = False
        # Either byte order of the fingerprint makes a path ours, as in parse_subpaths().
        mine = (my_xfp, swab32(my_xfp))

        if flags & _F_MULTISIG:
            # Assume we'll be signing with any key we know
            # - limitation: we cannot be two legs of a multisig
            # - but if partial sig already in place, ignore that one
            # A set even for one key: the signer tries each key in it.
            for pubkey, path in self.subpaths.items():
                if not already_signed and self.part_sig and (pubkey in self.part_sig):
                    # pubkey has already signed, so ignore
                    continue

                if path[0] in mine:
                    # slight chance of dup xfps, so handle
                    if not which_key:
                        which_key = set()

                    which_key.add(pubkey)

        elif 'pkh' in addr_type:
            # p2pkh, p2wpkh and p2sh-p2wpkh: input is hash160 of a single public key.
            # Another wallet's input can carry that key's derivation with its own fingerprint.
            for pubkey, path in self.subpaths.items():
                if path[0] in mine and hash160(pubkey) == addr_or_pubkey:
                    which_key = pubkey
                    break

        elif addr_type == 'p2pk':
            # input is single public key (less common)
            assert len(addr_or_pubkey) == 33

            path = self.subpaths.get(addr_or_pubkey)
            if path and path[0] in mine:
                which_key = addr_or_pubkey

        elif addr_type == 'p2tr':
            # input is an x-only public key or merkle tree root
            script_path = self.tap_leaf_scripts or any(hashes for _, hashes in self.tap_subpaths.values())
            if len(self.tap_subpaths) == 1 and not script_path:
                # BIP86 single-sig: one key and no script tree.
                pubkey, (path, _) = list(self.tap_subpaths.items())[0]
                if path and path[0] == my_xfp and output_script(pubkey, None)[2:] == addr_or_pubkey:
                    which_key = pubkey

            if which_key is None:
                # Only an exact match of its BIP371 fields belongs to a policy. A
                # policy's input that needs only other signers has no plan, and is
                # left to them.
                matched_policy, plan = self._match_policy(my_idx, my_xfp, psbt, 'tr', utxo.scriptPubKey)
                if plan is not None:
                    self.policy_leaves = plan.leaves
                    which_key = set(xonly for _, xonly, _ in plan.targets)
                elif script_path and not matched_policy and self.num_our_keys:
                    raise FatalPSBTIssue(
                        'Taproot script-path signing is not supported without a registered wallet policy')

        if addr_is_segwit and self.witness_script and self.is_multisig and which_key:
            # Native P2WSH registered policies are matched before the legacy
            # CHECKMULTISIG disassembler.
            matched_policy, plan = self._match_policy(my_idx, my_xfp, psbt, 'wsh', utxo.scriptPubKey)
            if matched_policy:
                self.policy_leaves = plan.leaves
                unsigned_keys = set(plan.expected_pubkeys) - set(self.part_sig)
                which_key = unsigned_keys or None
            else:
                from opcodes import OP_CHECKMULTISIG
                if not redeem_script or redeem_script[-1] != OP_CHECKMULTISIG:
                    raise FatalPSBTIssue('Unknown registered wallet policy for input #%d' % my_idx)

        if self.is_multisig and which_key and not matched_policy:
            # We will be signing this input, so
            # - find which wallet it is or
            # - check it's the right M/N to match redeem script

            # print("redeem: %s" % b2a_hex(redeem_script))
            M, N = disassemble_multisig_mn(redeem_script)
            assert 1 <= M <= N <= MAX_SIGNERS, 'M/N range'
            xfp_paths = sorted(self.subpaths.values())

            if not psbt.active_multisig:
                if psbt.active_policy:
                    raise FatalPSBTIssue('Cannot mix legacy multisig and registered wallet policy inputs')
                # Only activate/import a legacy wallet after exact registered
                # policy matching has declined this input.
                if psbt.xpubs and not already_signed:
                    psbt.handle_xpubs(M, N)
                if not psbt.active_multisig:
                    import chains
                    psbt.active_multisig = MultisigWallet.find_match(
                        M, N, xfp_paths, chain_type=chains.current_chain().ctype)
                if not psbt.active_multisig:
                    # Not on this network. Saved for the other one, it says so.
                    other = MultisigWallet.find_match(M, N, xfp_paths)
                    if other:
                        raise _saved_for_other_network(other)
                    raise FatalPSBTIssue('Unknown multisig wallet')

            # Check the actual input even when global XPUBs selected the wallet.
            psbt.active_multisig.assert_matching(M, N, xfp_paths)

            # validate redeem script, by disassembling it and checking all pubkeys
            try:
                psbt.active_multisig.validate_script(redeem_script, subpaths=self.subpaths)
            except MemoryError:
                raise
            except BaseException as exc:
                sys.print_exception(exc)
                raise FatalPSBTIssue('Input #%d: %s' % (my_idx, exc))

        # if not which_key and DEBUG:
        #     print("no key: input #%d: type=%s segwit=%d a_or_pk=%s scriptPubKey=%s" % (
        #             my_idx, addr_type, self.is_segwit or 0,
        #             b2a_hex(addr_or_pubkey), b2a_hex(utxo.scriptPubKey)))

        if not already_signed:
            self.required_key = which_key

    def get_signing_node(self, sv, my_xfp, my_idx, parents=None):
        # The caller wipes the returned node. Until then a node derived here is ours to
        # wipe, on every way out, since SensitiveValues doesn't keep it: a mismatch, or
        # an exception such as running out of memory computing its public key.
        # parents: see derive_from_parent.
        import stash

        node = None
        try:
            taproot_policy = self.policy_leaves is not None and self.is_taproot
            if self.is_multisig or taproot_policy:
                # The fingerprint is only a hint. Derive each candidate to prove
                # that Passport owns one of the public keys required by the script.
                for which_key in self.required_key:
                    if taproot_policy:
                        node = derive_from_parent(sv, self.tap_subpaths[which_key][0], parents)
                        if node.public_key()[1:] == which_key:
                            return node, which_key
                    else:
                        node = derive_from_parent(sv, self.subpaths[which_key], parents)
                        if node.public_key() == which_key:
                            return node, which_key
                    # Not the key this input needs.
                    stash.blank_object(node)
                    node = None

                raise AssertionError("Input #%d needs pubkey this Passport doesn't have." % my_idx)

            which_key = self.required_key

            # A Taproot input can also have BIP32 derivations: look in the map that holds the key.
            if which_key in self.subpaths and \
                    (self.subpaths[which_key][0] == my_xfp or
                     self.subpaths[which_key][0] == swab32(my_xfp)):
                path = self.subpaths[which_key]
                node = derive_from_parent(sv, path, parents)
                pubkey = node.public_key()
            elif which_key in self.tap_subpaths and \
                    (self.tap_subpaths[which_key][0][0] == my_xfp or
                     self.tap_subpaths[which_key][0][0] == swab32(my_xfp)):
                path = self.tap_subpaths[which_key][0]
                node = derive_from_parent(sv, path, parents)
                pubkey = node.public_key()[1:]
            else:
                raise AssertionError("Input #%d has no Passport signing path." % my_idx)

            if pubkey != which_key:
                raise AssertionError("Path (%s) led to wrong pubkey for input #%d" % (keypath_to_str(path), my_idx))

            return node, which_key
        except BaseException:
            if node is not None:
                stash.blank_object(node)
            raise

    def _map(self, name):
        # The real dict for one of the maps above, created on its first entry.
        m = getattr(self, name)
        if m is _NO_ENTRIES:
            m = {}
            setattr(self, name, m)
        return m

    def store(self, kt, key, val):
        # Capture what we are interested in.

        if kt == PSBT_IN_NON_WITNESS_UTXO:
            self.utxo = val
        elif kt == PSBT_IN_WITNESS_UTXO:
            self.witness_utxo = val
        elif kt == PSBT_IN_PARTIAL_SIG:
            self._map('part_sig')[key[1:]] = val
        elif kt == PSBT_IN_BIP32_DERIVATION:
            self.subpaths[key[1:]] = val
            self._key_order.append(key[1:])
        elif kt == PSBT_IN_REDEEM_SCRIPT:
            self.redeem_script = val
        elif kt == PSBT_IN_WITNESS_SCRIPT:
            self.witness_script = val
        elif kt == PSBT_IN_SIGHASH_TYPE:
            self.sighash = unpack('<I', val)[0]
        elif kt == PSBT_IN_TAP_KEY_SIG:
            # BIP371: a Schnorr signature, with or without its sighash byte. The final
            # transaction copies it, so a value of any other length is refused here.
            if val[1] not in (64, 65):
                raise FatalPSBTIssue('Input #%d: invalid Taproot key signature' % self._idx)
            self._tap_key_sig_raw = val
        elif kt == PSBT_IN_TAP_SCRIPT_SIG:
            self._map('tap_script_sigs')[key[1:]] = val
        elif kt == PSBT_IN_TAP_LEAF_SCRIPT:
            self._map('tap_leaf_scripts')[key[1:]] = val
        elif kt == PSBT_IN_TAP_BIP32_DERIVATION:
            self._map('tap_subpaths')[key[1:]] = val
            self._key_order.append(key[1:])
        elif kt == PSBT_IN_TAP_INTERNAL_KEY:
            self.tap_internal_key = val
        elif kt == PSBT_IN_TAP_MERKLE_ROOT:
            self.tap_merkle_root = val
        else:
            # including: PSBT_IN_FINAL_SCRIPTSIG, PSBT_IN_FINAL_SCRIPTWITNESS
            self._map('unknowns')[key] = val

    def serialize(self, out_fd, my_idx):
        # Output this input's values; might include signatures that weren't there before

        def wr(*a):
            self.write(out_fd, *a)

        if self.num_our_keys is None:
            # write() takes Taproot derivations in parsed form. validate() parses
            # them; without it (tests), parse them here.
            self.parse_subpaths(self._tbl.my_xfp or 0)

        if self.utxo:
            wr(PSBT_IN_NON_WITNESS_UTXO, self.utxo)
        if self.witness_utxo:
            wr(PSBT_IN_WITNESS_UTXO, self.witness_utxo)

        if self.part_sig:
            for pk in self.part_sig:
                wr(PSBT_IN_PARTIAL_SIG, self.part_sig[pk], pk)

        added_sig = self.added_sig
        if added_sig:
            pubkey, sig = added_sig
            wr(PSBT_IN_PARTIAL_SIG, sig, pubkey)
        added_sigs = self.added_sigs
        if added_sigs:
            for pubkey, sig in added_sigs.items():
                wr(PSBT_IN_PARTIAL_SIG, sig, pubkey)

        if self.sighash is not None:
            wr(PSBT_IN_SIGHASH_TYPE, pack('<I', self.sighash))

        for k in self.subpaths:
            wr(PSBT_IN_BIP32_DERIVATION, self.subpaths[k], k)

        if self.redeem_script:
            wr(PSBT_IN_REDEEM_SCRIPT, self.redeem_script)

        if self.witness_script:
            wr(PSBT_IN_WITNESS_SCRIPT, self.witness_script)

        tap_key_sig = self.tap_key_sig
        if tap_key_sig:
            wr(PSBT_IN_TAP_KEY_SIG, tap_key_sig)

        for k in self.tap_script_sigs:
            wr(PSBT_IN_TAP_SCRIPT_SIG, self.tap_script_sigs[k], k)
        added_script_sigs = self.added_tap_script_sigs
        for k in added_script_sigs:
            if k not in self.tap_script_sigs:
                wr(PSBT_IN_TAP_SCRIPT_SIG, added_script_sigs[k], k)

        for control_block in self.tap_leaf_scripts:
            wr(PSBT_IN_TAP_LEAF_SCRIPT, self.tap_leaf_scripts[control_block],
               control_block)

        for k in self.tap_subpaths:
            wr(PSBT_IN_TAP_BIP32_DERIVATION, self.tap_subpaths[k], k)

        if self.tap_internal_key:
            wr(PSBT_IN_TAP_INTERNAL_KEY, self.tap_internal_key)

        if self.tap_merkle_root:
            wr(PSBT_IN_TAP_MERKLE_ROOT, self.tap_merkle_root)

        for k in self.unknowns:
            self.write(out_fd, k[0], self.unknowns[k], k[1:], raw=True)


class psbtObject(psbtProxy):
    "Just? parse and store"

    no_keys = {PSBT_GLOBAL_UNSIGNED_TX}

    def __init__(self):
        super().__init__()

        # global objects
        self.txn = None
        self.psbt_version = None  # Absent means version 0; preserve explicit 0 on export.
        self.xpubs = []         # tuples(xfp_path, xpub)

        from common import settings
        self.my_xfp = settings.get('xfp', 0)

        # details that we discover as we go
        self.inputs = None
        self.outputs = None
        self.num_inputs = None
        self.num_outputs = None
        self.vin_start = None
        self.vout_start = None
        self.txn_version = None
        self.lock_time = None
        self.total_value_out = None
        self.total_value_in = None
        self.fee_is_verified = True
        self.presigned_inputs = set()
        # Those of them finalize() can put in the final transaction.
        self.presigned_final = set()
        self.multisig_import_needs_approval = False
        self.self_send = False

        # when signing segwit stuff, there is some re-use of hashes
        self.hashPrevouts = None
        self.hashSequence = None
        self.hashOutputs = None

        # taproot additions to reused segwit hashes
        self.tap_hashPrevouts = None
        self.tap_hashSequence = None
        self.tap_hashOutputs = None
        self.hashAmounts = None
        self.hashScriptPubkeys = None

        # this points to a MS wallet, during operation
        # - we are only supporting a single multisig wallet during signing
        self.active_multisig = None
        self.active_policy = None
        # Whether we sign any input at all, and whether the wallet above is only that of
        # inputs we had signed already (see find_signed_wallet).
        self.signs_any = False
        self.wallet_already_signed = False
        # The registered wallet policies, once an input needs them.
        self.policies = None

        self.warnings = []

        # SHA-256 of the PSBT as read_psbt() found it (see check_unchanged)
        self.validated_digest = None

    def store(self, kt, key, val):
        # capture the values we care about

        if kt == PSBT_GLOBAL_UNSIGNED_TX:
            self.txn = val
        elif kt == PSBT_GLOBAL_XPUB:
            # list of tuples(xfp_path, xpub)
            self.xpubs.append((self.get(val), key[1:]))
            assert len(self.xpubs) <= MAX_SIGNERS
        elif kt == PSBT_GLOBAL_VERSION:
            if len(key) != 1 or val[1] != 4:
                raise FatalPSBTIssue('Invalid PSBT version field')
            # BIP174: no key data and exactly four little-endian version bytes.
            # This parser supports only v0, whether explicit or omitted.
            if self.get(val) != b'\x00\x00\x00\x00':
                raise FatalPSBTIssue('Unsupported PSBT version')
            self.psbt_version = 0
        else:
            self.unknowns[key] = val

    def output_iter(self, scripts=None):
        # yield the txn's outputs: index, (CTxOut object) for each. With scripts, a flag for each
        # output, only those marked have their script: memory may have no room for a long
        # OP_RETURN script again.
        assert self.vout_start is not None      # must call input_iter/validate first

        fd = self.fd
        fd.seek(self.vout_start)

        total_out = 0
        tx_out = CTxOut()
        for idx in range(self.num_outputs):

            if scripts is None or scripts[idx]:
                tx_out.deserialize(fd)
            else:
                tx_out.nValue = unpack('<q', fd.read(8))[0]
                tx_out.scriptPubKey = None
                fd.seek(deser_compact_size(fd), 1)

            if not 0 <= tx_out.nValue <= MAX_MONEY:
                raise FatalPSBTIssue('Invalid amount for output #%d' % idx)

            total_out += tx_out.nValue
            if total_out > MAX_MONEY:
                raise FatalPSBTIssue('Total output amount exceeds maximum at output #%d' % idx)

            cont = fd.tell()
            yield idx, tx_out

            fd.seek(cont)

        if self.total_value_out is None:
            self.total_value_out = total_out
        else:
            assert self.total_value_out == total_out

    def copy_outputs(self, write):
        # Hashes or saves the txn's outputs as they are in it, and yields each one's index and
        # amount. In small pieces: memory may have no room for a long OP_RETURN script.
        assert self.vout_start is not None      # must call input_iter/validate first

        fd = self.fd
        fd.seek(self.vout_start)

        total_out = 0
        for idx in range(self.num_outputs):
            amount = fd.read(8)
            write(amount)
            amount = unpack('<q', amount)[0]
            total_out += amount

            left = deser_compact_size(fd)
            write(ser_compact_size(left))
            while left:
                piece = fd.read(min(left, 256))
                assert piece, 'output cut short'
                write(piece)
                left -= len(piece)

            cont = fd.tell()
            yield idx, amount

            fd.seek(cont)

        assert self.total_value_out in (None, total_out)

    def parse_txn(self):
        # Need to semi-parse in unsigned transaction.
        # - learn number of ins/outs so rest of PSBT can be understood
        # - also captures lots of position details
        # - called right after globals section is read
        fd = self.fd
        old_pos = fd.tell()
        fd.seek(self.txn[0])

        # see serializations.py:CTransaction.deserialize()
        # and BIP-144 ... we expect witness serialization, but
        # don't force that

        self.txn_version, marker, flags = unpack("<iBB", fd.read(6))

        assert self.txn_version in {1, 2}, "bad txn version"

        # BIP-174 requires the unsigned transaction to be serialized without witness
        # data. A zero marker can only be the segwit marker here, since an input count
        # of zero is rejected below. This already failed, but as a bare ValueError from
        # _skip_n_objs(), which has no pattern for 'CTxInWitness'.
        if marker == 0 and flags != 0x0:
            raise FatalPSBTIssue('Unsigned transaction must not include witness data')

        # rewind back over marker+flags
        fd.seek(-2, 1)

        num_in = deser_compact_size(fd)
        assert num_in > 0, "no ins?"
        # Read at the call: Gen 1 devices set their own limit at startup.
        from constants import PSBT_MAX_INPUTS
        if num_in > PSBT_MAX_INPUTS:
            raise FatalPSBTIssue(TOO_MANY_INPUTS)

        self.num_inputs = num_in
        # print('self.num_inputs = {}'.format(self.num_inputs ))

        # all the ins are in sequence starting at this position
        self.vin_start = fd.tell()
        for _ in range(num_in):
            fd.seek(32 + 4, 1)
            # BIP-174 also requires every scriptSig to be empty. The signed PSBT keeps
            # this transaction as it is, and other wallets would refuse to open it.
            if deser_compact_size(fd) != 0:
                raise FatalPSBTIssue('Unsigned transaction must not include signature data')
            fd.seek(4, 1)

        # next is outputs
        self.num_outputs = deser_compact_size(fd)
        # print('self.num_outputs = {}'.format(self.num_outputs ))

        self.vout_start = _skip_n_objs(fd, self.num_outputs, 'CTxOut')

        end_pos = sum(self.txn)

        # we are at end of outputs, and no witness data, so locktime is here
        self.lock_time = unpack("<I", fd.read(4))[0]

        assert fd.tell() == end_pos, 'txn read end wrong'

        fd.seek(old_pos)

    def input_iter(self):
        # Yield each of the txn's inputs, as a tuple:
        #
        #   (index, CTxIn)
        #
        # - we also capture much data about the txn on the first pass thru here
        #
        fd = self.fd

        assert self.vin_start       # call parse_txn() first!

        # stream out the inputs
        fd.seek(self.vin_start)

        txin = CTxIn()
        for idx in range(self.num_inputs):
            txin.deserialize(fd)

            cont = fd.tell()
            yield idx, txin

            fd.seek(cont)

    def input_witness_iter(self):
        # yield a placeholder witness for each input: parse_txn() rejects a witness
        # serialized unsigned txn, so there is never any witness data to preserve
        for in_idx in range(self.num_inputs):
            yield in_idx, CTxInWitness()

    async def reserve_signatures(self):
        # Keep this session's signatures in SPI flash, not the heap. Only for a PSBT
        # read from SPI flash itself: tests read theirs from memory.
        from sffile import SFFile
        if isinstance(self.inputs, _InputTable) and isinstance(self.fd, SFFile):
            # A Taproot policy input can need a signature for its key path and for
            # each leaf: count what it needs beyond the usual entry.
            extra = 0
            for idx in range(self.num_inputs):
                leaves = self.inputs.get_policy_leaves(idx)
                if leaves:
                    extra += 2 + sum(68 if leaf is None else 132 for leaf in leaves)
            sigs = _FlashSigStore(self.num_inputs, extra)
            await sigs.erase()
            self.inputs.sigs = sigs

    def check_unchanged(self):
        # Signing parses the inputs from flash again. Before signing, and again before
        # the signatures are used, confirm flash still holds exactly the PSBT that
        # was validated and reviewed.
        if self.validated_digest is None or flash_digest(self.fd, steps=True) != self.validated_digest:
            raise FatalPSBTIssue('Transaction data changed after it was checked, so it was not signed.')

    def find_multisig_wallet(self):
        # Find the wallet for the first multisig input we sign, as consider_inputs()
        # would, but without first checking every input before it. A wallet the PSBT
        # proposes to import is then known while the heap is still in one piece: after
        # the input checks, there may be no block left big enough to show its details.
        from opcodes import OP_CHECKMULTISIG

        if not self.xpubs:
            # Only the PSBT's global xpubs can propose a wallet to import.
            return

        for i, txi in self.input_iter():
            inp = self.inputs[i]
            # A cheap filter: determine_my_signing_key() decides what the input is.
            ks = inp.witness_script or inp.redeem_script
            if not ks or not inp.has_utxo() or inp.get(ks)[-1] != OP_CHECKMULTISIG:
                continue
            inp.determine_my_signing_key(i, inp.get_utxo(txi.prevout.n), self.my_xfp, self)
            if self.active_multisig or self.active_policy:
                return

    def find_signed_wallet(self):
        # With no input left for us to sign, consider_inputs() finds no multisig wallet or
        # P2WSH policy, and its change would show as a payment. Find the registered one
        # that the inputs we signed already spend from, so the review shows what it did
        # when we signed. Nothing is signed here, so an input that matches none isn't
        # refused.
        if self.signs_any or self.active_multisig or self.active_policy:
            return

        for i, txi in self.input_iter():
            if i % _GC_EVERY == 0:
                gc.collect()
            inp = self.inputs[i]
            if inp.fully_signed or not inp.num_our_keys or not inp.part_sig:
                continue
            try:
                inp.determine_my_signing_key(i, inp.get_utxo(txi.prevout.n), self.my_xfp, self,
                                             already_signed=True)
            except MemoryError:
                raise
            except Exception:
                # Maybe after finding a wallet by its paths, but whose script this isn't.
                self.active_multisig = None
            if not self.active_policy:
                # We only sign for one wallet at a time, so the first input settles it. A
                # policy's review also needs each input's spending paths.
                break

        self.wallet_already_signed = bool(self.active_multisig or self.active_policy)

    def handle_xpubs(self, M, N):
        # Discover a legacy wallet for an input that did not match a registered
        # policy. Global metadata alone must never activate a legacy wallet.
        assert not self.active_multisig
        assert not self.active_policy

        xfp_paths = []
        has_mine = 0
        for k, _ in self.xpubs:
            h = unpack_from('<%dI' % (len(k) // 4), k, 0)
            assert len(h) >= 1
            xfp_paths.append(h)

            if h[0] == self.my_xfp:
                has_mine += 1

        if not has_mine:
            raise FatalPSBTIssue('My XFP not involved')

        # Only wallets of the network Passport is set to: a BIP45 or custom path has no
        # coin type, so the same keys can be a wallet on each network. One saved only
        # for the other network is refused, not offered for import again.
        import chains
        candidates = MultisigWallet.find_candidates(xfp_paths, chain_type=chains.current_chain().ctype)
        if not candidates:
            other = MultisigWallet.find_candidates(xfp_paths)
            if other:
                raise _saved_for_other_network(other[0])

        if len(candidates) == 1:
            # exact match (by xfp+deriv set) .. normal case
            self.active_multisig = candidates[0]
        else:
            assert N == len(xfp_paths)

            for c in candidates:
                if c.M == M:
                    assert c.N == N
                    self.active_multisig = c
                    break

        del candidates

        if not self.active_multisig:
            # Maybe create wallet, for today, forever, or fail, etc.
            proposed, need_approval = MultisigWallet.import_from_psbt(M, N, self.xpubs)

            # print('proposed={}, need_approval={}'.format(proposed, need_approval))

            # Gen1.2 We don't do the UI part of this here, but in SignPsbtCommonFlow
            if need_approval:
                self.multisig_import_needs_approval = True
            #     # do a complex UX sequence, which lets them save new wallet
            #     ch = await proposed.confirm_import()
            #     if ch != 'y':
            #         raise FatalPSBTIssue("Refused to import new wallet")

            self.active_multisig = proposed
        else:
            # Validate good match here. The xpubs must be exactly right, but
            # we're going to use our own values from setup time anyway and not trusting
            # new values without user interaction.
            # Check:
            # - chain codes match what we have stored already
            # - pubkey vs. path will be checked later
            # - xfp+path already checked above when selecting wallet
            # Any issue here is a fraud attempt in some way, not innocent.
            self.active_multisig.validate_psbt_xpubs(self.xpubs)

        if not self.active_multisig:
            # not clear if an error... might be part-way to importing, and
            # the data is optional anyway, etc. If they refuse to import,
            # we should not reach this point (ie. raise something to abort signing)
            return

    async def validate(self):
        # Do a first pass over the txn. Raise assertions, be terse tho because
        # these messages are rarely seen. These are syntax/fatal errors.
        #
        assert self.txn[1] > 63, 'too short'

        # Inputs that spend a script have a lower cap. Past it, the first such input
        # settles it: refuse there, before validating it or any input after it.
        # Read at the call: Gen 1 devices set their own limit at startup.
        from constants import PSBT_MAX_SCRIPT_INPUTS
        over_script_cap = self.num_inputs > PSBT_MAX_SCRIPT_INPUTS

        # this parses the input TXN in-place
        progress.count(self.num_inputs)
        for idx, txin in self.input_iter():
            if idx % _GC_EVERY == 0:
                gc.collect()
            inp = self.inputs[idx]
            # Spends a script: a witness script, a redeem script other than P2WPKH's,
            # or a Taproot script tree, by the rules signing uses. Only one redeem
            # script of 22 bytes can be P2WPKH's, so only those are read.
            redeem = inp.redeem_script
            if over_script_cap and (inp.witness_script or (redeem and (
                    redeem[1] != 22 or not _is_p2wpkh(inp.get(redeem)))) or
                    _spends_tap_script(inp)):
                raise FatalPSBTIssue(TOO_MANY_INPUTS)
            inp.validate(idx, txin, self.my_xfp)
            del inp
            progress.step()

        if isinstance(self.inputs, _InputTable):
            # Inputs parsed from here on get what validate() worked out for them.
            self.inputs.validated = True

        gc.collect()

        assert len(self.inputs) == self.num_inputs, 'ni mismatch'

        assert self.num_outputs >= 1, 'need outs'

        # if DEBUG:
        #     our_keys = sum(1 for i in self.inputs if i.num_our_keys)
        #
        #     print("PSBT: %d inputs, %d output, %d fully-signed, %d ours" % (
        #            self.num_inputs, self.num_outputs,
        #            sum(1 for i in self.inputs if i and i.fully_signed), our_keys))

    def consider_outputs(self):
        # scan ouputs:
        # - is it a change address, defined by redeem script (p2sh) or key we know is ours
        # - mark change outputs, so perhaps we don't show them to users

        total_change = 0
        total_burned = 0
        # print('len(self.outputs)={}'.format(len(self.outputs)))
        # The outputs are few; the change check after them reads every input.
        progress.part(0, 10)
        progress.count(len(self.outputs))
        for idx, txo in self.output_iter():
            self.outputs[idx].validate(idx, txo, self.my_xfp, self.active_multisig,
                                       self.active_policy)
            progress.step()

            if self.outputs[idx].is_change:
                total_change += txo.nValue

            if txo.scriptPubKey[:1] == b'\x6a':
                total_burned += txo.nValue

        if self.total_value_out is None:
            # this happens, but would expect this to have done already?
            for out_idx, txo in self.output_iter():
                pass

        # An OP_RETURN output can never be spent, so any value it carries is lost.
        # Review shows the amount on the output itself, but nothing there says it's gone.
        if total_burned:
            import chains
            amount = ' '.join(chains.current_chain().render_value(total_burned))
            self.warnings.append(
                ('Burned Amount',
                 '{} is sent to OP_RETURN and can never be spent.'.format(amount)))

        # A change script containing our key does not give us exclusive control
        # when any one of several cosigners can spend it. Keep existing wallets
        # usable, but disclose this on every spend, including self-sends and
        # transactions with no change output.
        if self.active_multisig and self.active_multisig.M == 1 and self.active_multisig.N > 1:
            self.warnings.append(
                ('1-of-{} Multisig'.format(self.active_multisig.N),
                 'Any other cosigner can spend funds in this wallet, including change, '
                 'without approval from this wallet.'))

        # check fee is reasonable
        total_non_change_out = self.total_value_out - total_change
        # print('total_non_change_out={} self.total_value_out={}  total_change={}'.format(total_non_change_out,
        #       self.total_value_out, total_change))
        fee = self.calculate_fee()
        if fee < 0:
            # No valid transaction does this. With an unverified fee, the amounts the PSBT
            # gives still contradict its outputs, so there is nothing sound to review.
            raise FatalPSBTIssue('Total output amount exceeds total input amount')
        if self.total_value_out and total_non_change_out == 0:
            self.self_send = True

        if not self.fee_is_verified:
            self.warnings.append(
                ('Unverified Fee',
                 'One or more input amounts were supplied by another wallet, '
                 'so Passport cannot verify the network fee.'))
        elif fee > total_non_change_out and not self.self_send:
            self.warnings.append(('Huge Fee', 'Network fee is larger than the amount you are sending.'))
        else:
            # The fee's share of the total, as Envoy shows it: the amount sent, or all of
            # a self-send, plus the fee.
            total = fee + (self.total_value_out if self.self_send else total_non_change_out)
            if total and fee * 100 >= 5 * total:
                self.warnings.append(('Big Fee', 'Fee is %.1f%% of total amount.' % (fee * 100 / total)))

        # Enforce policy related to change outputs
        self.consider_dangerous_change(self.my_xfp)

    def consider_dangerous_change(self, my_xfp):
        # Enforce some policy on change outputs:
        # - need to "look like" they are going to same wallet as inputs came from
        # - range limit last two path components (numerically)
        # - same pattern of hard/not hardened components
        # - MAX_PATH_DEPTH already enforced before this point
        #
        # Change is compared with our input paths of its own length, so keep the first
        # path and the range of last indexes of each length instead of every input's path.
        inputs_by_len = {}
        # Change at a length no input has is compared with the first path that has a prefix.
        first_len = None
        # Either byte order of the fingerprint makes a path ours, as in parse_subpaths(),
        # so a path in the other order gets the same checks.
        mine = (my_xfp, swab32(my_xfp))
        progress.part(10, 100)
        progress.count(len(self.inputs))
        for inp in self.inputs:
            progress.step()
            if inp.fully_signed:
                continue
            keys = inp.required_key
            if not keys and self.wallet_already_signed:
                keys = set(key for key in inp.part_sig if key in inp.subpaths)
            if not keys:
                continue
            # Only the keys we sign with: nothing checks the input's other derivation entries.
            for key in (keys if isinstance(keys, set) else (keys,)):
                path = inp.subpaths[key] if key in inp.subpaths else inp.tap_subpaths[key][0]
                if path[0] in mine:
                    path = path[1:]
                    last = path[-1] & 0x7fffffff if path else 0
                    known = inputs_by_len.get(len(path))
                    if known is None:
                        inputs_by_len[len(path)] = [path, last, last]
                    else:
                        known[1] = min(known[1], last)
                        known[2] = max(known[2], last)
                    if first_len is None and len(path) > 2:
                        first_len = len(path)

        if first_len is None:
            # We aren't adding any signatures? Can happen but we're going to be
            # showing a warning about that elsewhere. Or every path is too short
            # to have a prefix: they are probably doing weird stuff, so leave them alone.
            return

        # Assumption: hard/not hardened depths will match for all address in wallet
        def hard_bits(p):
            return [bool(i & 0x80000000) for i in p]

        for nout, out in enumerate(self.outputs):
            if not out.is_change:
                continue
            # validate() has already reconstructed a policy's change from the
            # registered descriptor and compared its complete script and derivation
            # map. That exact check replaces the path checks below and also supports
            # multipath policies such as Liana's {0,1} and {2,3} branches, but it
            # matches any address index, so only the index is checked.
            policy_change = self.active_policy is not None and out.policy_branch is not None
            # it's a change output, okay if a p2sh change; we're looking at paths
            paths = []
            if out.subpaths:
                paths.extend(out.subpaths.values())
            if out.tap_subpaths:
                paths.extend([path for (path, tap_hash) in out.tap_subpaths.values()])
            for path in paths:
                if path[0] not in mine:
                    continue          # possible in p2sh case

                path = path[1:]
                first_path, last_min, last_max = inputs_by_len.get(len(path), inputs_by_len[first_len])
                if len(first_path) <= 2:
                    continue          # too short to have a prefix

                # Assumption: common wallets modulate the last two components only
                # of the path. Typically m/.../change/index where change is {0, 1}
                # and index changes slowly over lifetime of wallet (increasing)
                # With the use of super-accounts that combine taproot and segwit
                # accounts of the same account index, the purpose (index 0)
                # can mismatch and still be part of the same super-account.
                path_len = len(first_path)
                if out.change_key is not None and len(path) != _SINGLE_SIG_LEVELS:
                    # Anyone with the account's xpub can fund an address of ours at any
                    # depth, so an input at this depth doesn't make change there normal.
                    path_len = _SINGLE_SIG_LEVELS
                full_path_prefix = first_path[0:-2]
                partial_path_prefix = first_path[1:-2]
                # They can fund any index too, so one input far past the others doesn't
                # raise the limit to its own.
                idx_max = min(last_max, last_min + _MAX_INDEX_SPREAD) + 200
                hard_pattern = hard_bits(first_path)

                partial_path_mismatch = partial_path_prefix != path[1:-2]
                purpose_mismatch = full_path_prefix[0] != path[0]
                mismatch_allowed = purpose_mismatch_allowed(full_path_prefix[0]) \
                    and purpose_mismatch_allowed(path[0])
                path_mismatch = partial_path_mismatch \
                    or (purpose_mismatch and not mismatch_allowed)

                if policy_change:
                    reason = None
                elif len(path) != path_len:
                    reason = "The path has %d levels; this wallet's change has %d." % (len(path), path_len)
                elif hard_bits(path) != hard_pattern:
                    reason = "The path's hardening differs from this wallet's %s/*%s/*%s." % (
                        keypath_to_str(full_path_prefix, skip=0),
                        "'" if hard_pattern[-2] else "", "'" if hard_pattern[-1] else "")
                elif path_mismatch:
                    reason = "The path is outside this wallet's account %s." % (
                        keypath_to_str(full_path_prefix, skip=0))
                elif (path[-2] & 0x7fffffff) not in {0, 1}:
                    reason = "Branch %d is neither receive (0) nor change (1)." % (path[-2] & 0x7fffffff)
                else:
                    reason = None

                if reason is None:
                    if (path[-1] & 0x7fffffff) <= idx_max:
                        # looks ok
                        continue
                    reason = "Address index %d is beyond the expected range of 0-%d." % (
                        path[-1] & 0x7fffffff, idx_max)

                # The review names the output's change card with the reason and path.
                self.warnings.append(('Suspicious Change Outputs', (nout, reason, keypath_to_str(path, skip=0))))
                break

    def consider_inputs(self):
        # Look an the UTXO's that we are spending. Do we have them? Do the
        # hashes match, and what values are we getting?
        # Important: parse incoming UTXO to build total input value
        missing = 0
        total_in = 0
        # One bit per input whose ownership is proven below.
        witness_inputs_to_verify = bytearray((self.num_inputs + 7) // 8)
        # One bit per SegWit v0 input without its previous transaction, whose amount
        # counts only if the history has it from verified data.
        amounts_to_prove = bytearray((self.num_inputs + 7) // 8)
        # Whether we make a signature that commits to its own input's amount only: any
        # but a Taproot one, which the signer makes for an input with Taproot paths.
        signs_one_amount = False
        # Whether an amount counts only because every signature of ours commits to it.
        relies_on_taproot = False
        # Whether we sign an input with a single key, that no multisig wallet or
        # registered policy describes.
        signs_single_key = False
        self.signs_any = False
        # The inputs given fully signed, only by keys of ours.
        signed_by_us = set()
        # One bit per digest of each outpoint seen so far, in a table of fixed size: a
        # set grows by reallocating, and the heap may have no free block big enough
        # for it. A digest already marked is checked exactly against earlier inputs.
        prevouts, tags = _outpoint_table(self.num_inputs)

        # Shares of this phase for the passes over the inputs below.
        progress.part(0, 70)
        progress.count(self.num_inputs)
        for i, txi in self.input_iter():
            if i % _GC_EVERY == 0:
                gc.collect()
            progress.step()
            # Reject repeated spends before review/signing, regardless of
            # ownership or amount. Otherwise post-sign recording can persist
            # the first claimed amount before a conflicting duplicate fails.
            bit = ((txi.prevout.hash & 0x3fffffff) ^ (txi.prevout.n * 40503)) % _PREVOUT_BITS
            byte, mask = bit >> 3, 1 << (bit & 7)
            if prevouts[byte] & mask and _spent_before(self, i, txi.prevout, tags):
                raise FatalPSBTIssue('Duplicate input #%d' % i)
            prevouts[byte] |= mask
            tag = _prevout_tag(txi.prevout)
            tags[i * 2] = tag & 0xff
            tags[i * 2 + 1] = tag >> 8
            inp = self.inputs[i]
            if inp.fully_signed:
                self.presigned_inputs.add(i)
                if inp.signed_only_by(self.my_xfp):
                    signed_by_us.add(i)

            if not inp.has_utxo():
                # maybe they didn't provide the UTXO
                missing += 1
                continue

            # pull out just the CTXOut object (expensive)
            utxo = inp.get_utxo(txi.prevout.n)

            if not 0 < utxo.nValue <= MAX_MONEY:
                raise FatalPSBTIssue('Invalid amount for input #%d' % i)

            total_in += utxo.nValue
            if total_in > MAX_MONEY:
                raise FatalPSBTIssue('Total input amount exceeds maximum at input #%d' % i)

            # Look at what kind of input this will be, and therefore what
            # type of signing will be required, and which key we need.
            # - also validates redeem_script when present
            # - also finds appropriate multisig wallet to be used
            inp.determine_my_signing_key(i, utxo, self.my_xfp, self)
            if inp.required_key:
                self.signs_any = True
            if inp.required_key and not inp.tap_subpaths:
                signs_one_amount = True
            if inp.required_key and inp.policy_leaves is None and not inp.is_multisig:
                signs_single_key = True

            if inp.witness_utxo and not inp.utxo:
                # Without its previous transaction, the input's amount is only what the
                # PSBT says. Deriving our key (below) proves the PSBT's scripts are
                # ours, not that the outpoint pays them that amount: in a transaction
                # with other wallets' inputs, one of theirs can be described as ours
                # with a smaller amount, so that each device is shown a smaller fee.
                # - SegWit v0: our signature commits only to its own input's amount, so
                #   the amount counts only if the history has it from verified data.
                # - Taproot: our signature commits to every input's amount, so a false
                #   one makes it invalid, and proving we sign a single-key input is
                #   enough, unless we also make a signature that doesn't (see below). A
                #   multisig one may be its other signers' alone, which they spend
                #   without us.
                is_taproot = utxo.get_address()[0] == 'p2tr'
                if inp.num_our_keys and inp.required_key and not inp.is_multisig:
                    witness_inputs_to_verify[i >> 3] |= 1 << (i & 7)
                elif is_taproot:
                    self.fee_is_verified = False
                if not is_taproot:
                    amounts_to_prove[i >> 3] |= 1 << (i & 7)

            del utxo, inp

        # The review of a registered policy describes its own inputs only: its pages
        # say "Policy transaction", and the prompt names the policy. Any other input
        # we signed would never be shown. Other mixes are refused as each input is
        # matched; only an input that matches no wallet gets here.
        if signs_single_key and self.active_policy:
            raise FatalPSBTIssue('Cannot mix registered wallet policy and single-sig inputs')

        # An output to the multisig wallet is change when we sign an input of that
        # wallet. With a single-sig input of ours beside it, the review would show our
        # own coins going to the cosigners as change, with no warning.
        if signs_single_key and self.active_multisig:
            raise FatalPSBTIssue('Cannot mix multisig and single-sig inputs')

        del prevouts
        if any(witness_inputs_to_verify):
            import stash
            with stash.SensitiveValues() as sv:
                # Parent nodes are derived once and wiped when this session ends.
                parents = {}
                progress.part(70, 76)
                progress.count(self.num_inputs)
                for i in range(self.num_inputs):
                    progress.step()
                    if not witness_inputs_to_verify[i >> 3] & (1 << (i & 7)):
                        continue
                    # Deriving the key is the proof; wipe it straight away.
                    node, _ = self.inputs[i].get_signing_node(sv, self.my_xfp, i, parents)
                    stash.blank_object(node)
                    del node

        # Check known amounts without recording unapproved PSBT data.
        progress.part(76, 88)
        progress.count(self.num_inputs)
        for i, txi in self.input_iter():
            progress.step()
            inp = self.inputs[i]
            if inp.is_segwit:
                verified = history.verify_amount(txi.prevout, inp.amount, i)
                # Recorded as verified once we sign.
                inp.amount_proven = bool(inp.utxo) or bool(verified)
                if inp.amount_proven:
                    continue
                if amounts_to_prove[i >> 3] & (1 << (i & 7)):
                    self.fee_is_verified = False
                elif witness_inputs_to_verify[i >> 3] & (1 << (i & 7)):
                    # Taproot, proven ours
                    relies_on_taproot = True

        # A claimed Taproot input proven ours may still be another wallet's output. Our
        # Taproot signatures then become invalid, but a SegWit v0 or legacy signature of
        # ours doesn't, and the transaction can spend our coins with that amount false.
        if relies_on_taproot and signs_one_amount:
            self.fee_is_verified = False

        gc.collect()

        # XXX scan witness data provided, and consider those ins signed if not multisig?

        if missing:
            # Should probably be a fatal msg; so risky... but
            # - maybe we aren't expected to sign that input? (coinjoin)
            # - assume for now, probably funny business so we should stop
            raise FatalPSBTIssue('Missing UTXO(s). Cannot determine value being signed.')
            # self.warnings.append(('Missing UTXOs',
            #        "We don't know enough about the inputs to this transaction to be sure "
            #        "of their value. This means the network fee could be huge, or resulting "
            #        "transaction's signatures invalid."))
            # self.total_value_in = None
        else:
            assert total_in > 0
            self.total_value_in = total_in

        if len(self.presigned_inputs) == self.num_inputs:
            # Maybe wrong for multisig cases? Maybe they want to add their
            # own signature, even tho N of M is satisfied?!
            raise FatalPSBTIssue('Transaction is already fully signed.')

        # We should know pubkey required for each input now.
        # - but we may not be the signer for those inputs, which is fine.
        # - TODO: but what if not SIGHASH_ALL
        no_keys = False
        progress.part(88, 100)
        progress.count(self.num_inputs)
        for inp in self.inputs:
            progress.step()
            # Only an input with a key of ours: other wallets' inputs have none to sign either.
            if inp.required_key is None and not inp.fully_signed and inp.num_our_keys:
                no_keys = True
                break

        gc.collect()

        if (no_keys or signed_by_us) and not self.signs_any:
            # This is seen when you re-sign same signed file by accident: in a multisig
            # input, or in a payjoin, where our inputs come fully signed by us. Only when
            # we have nothing left to sign: another input of ours still needs us.
            # - case of len(no_keys)==num_inputs is handled by consider_keys
            self.warnings.append(
                ('Already Signed',
                 'Passport has already signed this transaction. Other signatures are still required.'))

            gc.collect()

        # Our own signatures aren't other parties'.
        by_others = self.presigned_inputs - signed_by_us
        if by_others:
            # this isn't really even an issue for some complex usage cases
            self.warnings.append(('Partially Signed Already',
                                  'Some input(s) provided were already signed by other parties: ' +
                                  seq_to_str(by_others)))
            gc.collect()

    def consider_timelocks(self):
        # Warn about timelocks that delay when the transaction can confirm.
        from psbt_display import timelock_warnings
        # Read from flash on each pass over them, rather than listed up front. Counted
        # once: a second pass, when there is one, finishes at the end of this phase.
        progress.count(self.num_inputs)
        self.warnings.extend(timelock_warnings(self.txn_version, self.lock_time, _Sequences(self)))

    def calculate_fee(self):
        # what miner's reward is included in txn?
        if self.total_value_in is None:
            # print('Very odd that a txn has no total_value_in!  psbt={}'.format(self))
            return None

        return self.total_value_in - self.total_value_out

    def consider_keys(self):
        # check we possess the right keys for the inputs
        if self.signs_any:
            return

        names_ours = False
        for inp in self.inputs:
            if inp.num_our_keys:
                if inp.has_our_sig(self.my_xfp):
                    # We signed all we can before. The user gets the PSBT back as it is.
                    return
                names_ours = True
        if names_ours:
            # The PSBT gives our fingerprint to a key its scripts don't have, or it spends only
            # by paths of a policy that need other signers. We would sign nothing.
            raise IncorrectActiveKey('None of the coins in this transaction can be signed with the active key.')

        # collect a list of XFP's given in file that aren't ours
        others = set()
        for inp in self.inputs:
            if len(inp.subpaths) > 0:
                for path in inp.subpaths.values():
                    others.add(path[0])
            if len(inp.tap_subpaths) > 0:
                for (path, tap_hashes) in inp.tap_subpaths.values():
                    others.add(path[0])

        others.discard(self.my_xfp)
        found = ', '.join(sorted(xfp2str(i) for i in others))
        if len(others) > 1:
            msg = 'None of the keys involved in this transaction belong to this Passport (need {}, found {}).'
        else:
            msg = 'The key involved in this transaction does not belong to this wallet (need {}, found {}).'

        raise IncorrectActiveKey(msg.format(xfp2str(self.my_xfp), found))

    @classmethod
    def read_psbt(cls, fd):
        # read in a PSBT file. Captures fd and keeps it open.
        # Hash it before reading any of it: signing checks fd still holds these bytes.
        digest = flash_digest(fd)
        hdr = fd.read(5)
        if hdr != _MAGIC:
            raise ValueError("bad hdr")

        gc.collect()

        rv = cls()
        rv.validated_digest = digest

        gc.collect()

        # read main body (globals)
        rv.parse(fd)

        gc.collect()

        assert rv.txn, 'missing reqd section'

        # learn about the bitcoin transaction we are signing.
        rv.parse_txn()

        gc.collect()

        # Only note where each input's map starts. Passes parse inputs from flash.
        rv.inputs = _InputTable(fd, rv.num_inputs, rv.my_xfp, mem.psbt_records())
        progress.count(rv.num_inputs)
        for idx in range(rv.num_inputs):
            rv.inputs.set_pos(idx, fd.tell())
            _skip_map(fd)
            progress.step()
        gc.collect()
        rv.outputs = [psbtOutputProxy(fd, idx) for idx in range(rv.num_outputs)]
        gc.collect()

        return rv

    def serialize(self, out_fd, upgrade_txn=False):
        # Ouput into a file.

        def wr(*a):
            self.write(out_fd, *a)

        out_fd.write(_MAGIC)

        if upgrade_txn and self.is_complete():
            # write out the ready-to-transmit txn
            # - means we are also a PSBT combiner in this case
            # - hard tho, due to variable length data.
            # - XXX probably a bad idea, so disabled for now
            out_fd.write(b'\x01\x00')       # keylength=1, key=b'', PSBT_GLOBAL_UNSIGNED_TX

            with SizerFile() as fd:
                self.finalize(fd)
                txn_len = fd.tell()

            out_fd.write(ser_compact_size(txn_len))
            self.finalize(out_fd)
        else:
            # provide original txn (unchanged)
            wr(PSBT_GLOBAL_UNSIGNED_TX, self.txn)

        if self.xpubs:
            for v, k in self.xpubs:
                wr(PSBT_GLOBAL_XPUB, v, k)

        if self.psbt_version is not None:
            wr(PSBT_GLOBAL_VERSION, pack('<I', self.psbt_version))

        if self.unknowns:
            for k in self.unknowns:
                self.write(out_fd, k[0], self.unknowns[k], k[1:], raw=True)

        # sep between globals and inputs
        out_fd.write(b'\0')

        progress.count(self.num_inputs)
        for idx in range(self.num_inputs):
            progress.step()
            if self.inputs.get_sig(idx)[1]:
                self.inputs[idx].serialize(out_fd, idx)
            else:
                # Passport added nothing: the input goes back exactly as it came.
                pos = self.inputs.get_pos(idx)
                self.fd.seek(pos)
                self.copy(out_fd, pos, _skip_map(self.fd) - pos)
            out_fd.write(b'\0')

        for idx, outp in enumerate(self.outputs):
            outp.serialize(out_fd, idx)
            out_fd.write(b'\0')

    def make_txn_sighash(self, replace_idx, replacement, sighash_type):
        # calculate the hash value for one input of current transaction
        # - blank all script inputs
        # - except one single tx in, which is provided
        # - serialize that without witness data
        # - append SIGHASH_ALL=1 value (LE32)
        # - sha256 over that
        fd = self.fd
        old_pos = fd.tell()
        rv = trezorcrypto.sha256()

        # version number
        rv.update(pack('<i', self.txn_version))           # nVersion

        # inputs
        rv.update(ser_compact_size(self.num_inputs))
        for in_idx, txi in self.input_iter():

            if in_idx == replace_idx:
                assert not self.inputs[in_idx].witness_utxo
                assert not self.inputs[in_idx].is_segwit
                assert replacement.scriptSig
                rv.update(replacement.serialize())
            else:
                txi.scriptSig = b''
                rv.update(txi.serialize())

        # outputs
        rv.update(ser_compact_size(self.num_outputs))
        for _ in self.copy_outputs(rv.update):
            pass

        # locktime
        rv.update(pack('<I', self.lock_time))

        # Commit to the type we are about to serialize beside the signature, so the
        # digest and the trailing DER flag byte cannot disagree
        assert sighash_type == SIGHASH_ALL, 'Unsupported sighash type for legacy input'
        rv.update(pack('<I', sighash_type))

        fd.seek(old_pos)

        # double SHA256
        return trezorcrypto.sha256(rv.digest()).digest()

    def make_txn_segwit_sighash(self, replace_idx, replacement, amount, scriptCode, sighash_type):
        # Implement BIP 143 hashing algo for signature of segwit programs.
        # see <https://github.com/bitcoin/bips/blob/master/bip-0143.mediawiki>
        #

        fd = self.fd
        old_pos = fd.tell()

        # add support for others here
        assert sighash_type == SIGHASH_ALL, 'Unsupported sighash type for segwit v0 input'

        if self.hashPrevouts is None:
            # First time thru, we'll need to hash up this stuff.

            po = trezorcrypto.sha256()
            sq = trezorcrypto.sha256()

            # input side
            for in_idx, txi in self.input_iter():
                po.update(txi.prevout.serialize())
                sq.update(pack("<I", txi.nSequence))

            self.hashPrevouts = trezorcrypto.sha256(po.digest()).digest()
            self.hashSequence = trezorcrypto.sha256(sq.digest()).digest()

            del po, sq, txi

            # output side
            ho = trezorcrypto.sha256()
            for _ in self.copy_outputs(ho.update):
                pass

            self.hashOutputs = trezorcrypto.sha256(ho.digest()).digest()

            del ho
            gc.collect()

            # print('hPrev: %s' % str(b2a_hex(self.hashPrevouts), 'ascii'))
            # print('hSeq : %s' % str(b2a_hex(self.hashSequence), 'ascii'))
            # print('hOuts: %s' % str(b2a_hex(self.hashOutputs), 'ascii'))

        rv = trezorcrypto.sha256()

        # version number
        rv.update(pack('<i', self.txn_version))       # nVersion
        rv.update(self.hashPrevouts)
        rv.update(self.hashSequence)

        rv.update(replacement.prevout.serialize())

        # the "scriptCode" ... not well understood
        assert scriptCode, 'need scriptCode here'
        rv.update(scriptCode)

        rv.update(pack("<q", amount))
        rv.update(pack("<I", replacement.nSequence))

        rv.update(self.hashOutputs)

        # locktime, hashType
        rv.update(pack('<II', self.lock_time, sighash_type))

        fd.seek(old_pos)

        # double SHA256
        return trezorcrypto.sha256(rv.digest()).digest()

    def make_txn_taproot_sighash(self, input_idx, sighash_type, annex=None,
                                 leaf_hash=None):
        # Implement BIP 341 hashing algo for signature of segwit programs.
        # see <https://github.com/bitcoin/bips/blob/master/bip-0341.mediawiki#signature-validation-rules>

        fd = self.fd
        old_pos = fd.tell()

        # Both documented ALL modes are supported: the type goes into the message as
        # its leading hash_type byte below, and taproot_sign_key() appends it to the
        # signature for anything but SIGHASH_DEFAULT (BIP-341)
        assert sighash_type in VALID_SIGHASHES, 'Unsupported sighash type for taproot input'
        # A script path signature (BIP342) commits to the leaf being spent.
        ext_flag = 0 if leaf_hash is None else 1

        if self.tap_hashPrevouts is None:
            # First time thru, we'll need to hash up this stuff.

            prevouts = trezorcrypto.sha256()
            amounts = trezorcrypto.sha256()
            script_pubkeys = trezorcrypto.sha256()
            sequences = trezorcrypto.sha256()

            # input side
            for in_idx, txi in self.input_iter():
                utxo = self.inputs[in_idx].get_utxo(txi.prevout.n)
                prevouts.update(txi.prevout.serialize())
                amounts.update(pack("<q", utxo.nValue))
                script_pubkeys.update(ser_string(utxo.scriptPubKey))
                sequences.update(pack("<I", txi.nSequence))

            self.tap_hashPrevouts = prevouts.digest()
            self.hashAmounts = amounts.digest()
            self.hashScriptPubkeys = script_pubkeys.digest()
            self.tap_hashSequence = sequences.digest()

            del prevouts, amounts, script_pubkeys, sequences, txi

            # output side
            outputs = trezorcrypto.sha256()
            for _ in self.copy_outputs(outputs.update):
                pass

            self.tap_hashOutputs = outputs.digest()

            del outputs
            gc.collect()

        data = bytes([sighash_type])
        data += pack('<i', self.txn_version)
        data += pack('<I', self.lock_time)
        data += self.tap_hashPrevouts
        data += self.hashAmounts
        data += self.hashScriptPubkeys
        data += self.tap_hashSequence
        data += self.tap_hashOutputs

        spend_type = (2 * ext_flag) + (1 if annex is not None else 0)
        data += pack('B', spend_type)

        data += pack('<I', input_idx)

        if annex is not None:
            data += trezorcrypto.sha256(ser_string(annex)).digest()

        if leaf_hash is not None:
            # The leaf, key version 0, and no OP_CODESEPARATOR executed (BIP342).
            assert len(leaf_hash) == 32, 'Taproot leaf hash'
            data += leaf_hash + b'\x00' + b'\xff\xff\xff\xff'

        fd.seek(old_pos)
        return tagged_hash('TapSighash', bytes([0]) + data)

    def is_complete(self):
        # Are all the inputs (now) signed? Each counts once: given signed, if finalize()
        # can put its signature in, or signed by us now. Any other given signature, even
        # a Taproot one with no derivation, leaves the PSBT for the coordinator. Of our
        # Taproot signatures, only a key path one completes an input: script path ones
        # leave it for the coordinator to finalize.
        for idx, inp in enumerate(self.inputs):
            if inp.is_multisig:
                # but we can't combine/finalize multisig stuff, so will never't be 'final'
                return False

            if idx in self.presigned_final:
                continue
            if idx in self.presigned_inputs or not (inp.added_sig or inp.added_tap_sig):
                return False

        return True

    def finalize(self, fd):
        # Stream out the finalized transaction, with signatures applied
        # - assumption is it's complete already.
        # - returns the TXID of resulting transaction
        # - but in segwit case, needs to re-read to calculate it
        # - fd must be read/write and seekable to support txid calc

        fd.write(pack('<i', self.txn_version))           # nVersion

        # does this txn require witness data to be included?
        # - yes, if we did a segwit signature on any input
        # Each input is parsed from flash, so a legacy-only transaction reads them all.
        needs_witness = False
        for inp in self.inputs:
            progress.refresh()
            if inp and inp.is_segwit:
                needs_witness = True
                break

        if needs_witness:
            # zero marker, and flags=0x01
            fd.write(b'\x00\x01')

        body_start = fd.tell()

        # Shares of the progress shown. With witness data, the inputs are read a second
        # time for the witnesses, and the transaction is read back for its ID. 100% is
        # left for the end.
        progress.phase(0, 45 if needs_witness else 99)

        # inputs
        fd.write(ser_compact_size(self.num_inputs))
        progress.count(self.num_inputs)
        for in_idx, txi in self.input_iter():
            progress.step()
            inp = self.inputs[in_idx]

            if inp.is_segwit:

                if inp.is_p2sh:
                    # multisig (p2sh) segwit still requires the script here.
                    # (the script _script_info() uses as the scriptSig)
                    txi.scriptSig = ser_string(inp.get(inp.witness_script or inp.redeem_script))
                else:
                    # major win for segwit (p2pkh): no redeem script bloat anymore
                    txi.scriptSig = b''

                # Actual signature will be in witness data area

            elif inp.added_sig or in_idx in self.presigned_final:
                # insert the new signature(s)
                assert not inp.is_multisig, 'Multisig PSBT combine not supported'

                pubkey, der_sig = inp.added_sig or inp.given_sig()

                s = b''
                s += ser_push_data(der_sig)
                s += ser_push_data(pubkey)

                txi.scriptSig = s

            fd.write(txi.serialize())

        # outputs, and the change ones to record once the txid is known: kept here, so
        # that a finalization that fails records none of them
        change = []
        fd.write(ser_compact_size(self.num_outputs))
        for out_idx, amount in self.copy_outputs(fd.write):
            # print('self.outputs[{}].is_change: {}  self.outputs[{}].witness_script: {}'.format(
            #     out_idx, self.outputs[out_idx].is_change, out_idx, self.outputs[out_idx].witness_script))

            # capture change output amounts (if segwit)
            if self.outputs[out_idx].is_change and self.outputs[out_idx].witness_script:
                change.append((out_idx, amount))

        body_end = fd.tell()

        if needs_witness:
            # witness values
            # - preserve any given ones, add ours
            progress.phase(45, 90)
            progress.count(self.num_inputs)
            for in_idx, wit in self.input_witness_iter():
                progress.step()
                inp = self.inputs[in_idx]

                given = in_idx in self.presigned_final
                if inp.is_segwit and (inp.added_sig or inp.added_tap_sig or given):
                    # put in new sig: wit is a CTxInWitness
                    assert not wit.scriptWitness.stack, 'replacing non-empty?'
                    assert not inp.is_multisig, 'Multisig PSBT combine not supported'

                    if inp.added_sig or (given and not inp.tap_subpaths):
                        pubkey, der_sig = inp.added_sig or inp.given_sig()
                        assert pubkey[0] in {0x02, 0x03} and len(pubkey) == 33, "bad v0 pubkey"
                        wit.scriptWitness.stack = [der_sig, pubkey]
                    else:
                        # A Taproot key path: the signature alone, ours or the one given
                        wit.scriptWitness.stack = [inp.added_tap_sig or inp.get(inp._tap_key_sig_raw)]

                fd.write(wit.serialize())

        # locktime
        fd.write(pack('<I', self.lock_time))

        # calc transaction ID
        if not needs_witness:
            # easy w/o witness data
            txid = trezorcrypto.sha256(fd.checksum.digest()).digest()
        else:
            # legacy cost here for segwit: re-read what we just wrote
            progress.phase(90, 99)
            progress.count((body_end - body_start + 255) // 256)
            txid = calc_txid(fd, (0, fd.tell()), (body_start, body_end - body_start), steps=True)

        history.add_segwit_utxos_finalize(txid, change)

        return B2A(bytes(reversed(txid)))


# EOF
