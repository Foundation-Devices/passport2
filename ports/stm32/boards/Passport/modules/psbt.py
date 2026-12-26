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
from ustruct import unpack_from, unpack, pack
from utils import xfp2str, B2A, keypath_to_str, swab32
import trezorcrypto
import gc
import history
import sys
from sffile import SizerFile
from passport import mem
from public_constants import (
    MAX_MONEY, MAX_SIGNERS, AF_CLASSIC, AF_P2WPKH_P2SH, AF_P2WPKH, AF_P2TR
)
from multisig_wallet import MultisigWallet, disassemble_multisig_mn
from wallets.utils import get_addr_type_from_bip_numbers
from exceptions import (FatalPSBTIssue, FraudulentChangeOutput,
                        CHANGE_ADDRESS_NOT_OURS, CHANGE_MULTISIG_SETUP_MISMATCH,
                        CHANGE_WRONG_ACCOUNT_TYPE)
from serializations import ser_compact_size, deser_compact_size, hash160, deser_compact_size_bytes
from serializations import COutPoint, CTxIn, CTxInWitness, CTxOut, SIGHASH_ALL, VALID_SIGHASHES, SIGHASH_DEFAULT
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
    PSBT_OUT_TAP_INTERNAL_KEY, PSBT_OUT_TAP_TREE,
    PSBT_GLOBAL_TX_VERSION, PSBT_GLOBAL_FALLBACK_LOCKTIME,
    PSBT_GLOBAL_INPUT_COUNT, PSBT_GLOBAL_OUTPUT_COUNT,
    PSBT_GLOBAL_TX_MODIFIABLE, PSBT_GLOBAL_SP_ECDH_SHARE, PSBT_GLOBAL_SP_DLEQ,
    PSBT_IN_PREVIOUS_TXID, PSBT_IN_OUTPUT_INDEX, PSBT_IN_SEQUENCE,
    PSBT_IN_REQUIRED_TIME_LOCKTIME, PSBT_IN_REQUIRED_HEIGHT_LOCKTIME,
    PSBT_IN_SP_ECDH_SHARE, PSBT_IN_SP_DLEQ, PSBT_OUT_AMOUNT, PSBT_OUT_SCRIPT,
    PSBT_OUT_SP_V0_INFO, PSBT_OUT_SP_V0_LABEL
)

# print some things
# DEBUG = const(1)

_MAGIC = b'psbt\xff'


def seq_to_str(seq):
    # take a set or list of numbers and show a tidy list in order.
    return ', '.join(str(i) for i in sorted(seq))


def purpose_mismatch_allowed(purpose):
    return (purpose & 0x7fffffff) in [84, 86]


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


def calc_txid(fd, poslen, body_poslen=None):
    # Given the (pos,len) of a transaction in a file, return the txid for that txn.
    # - doesn't validate data
    # - does detect witness txn vs. old style
    # - simple double-sha256() if old style txn, otherwise witness data must be carefully skipped

    # see if witness encoding in effect
    fd.seek(poslen[0])

    txn_version, marker, flags = unpack("<iBB", fd.read(6))
    has_witness = (marker == 0 and flags != 0x0)

    if not has_witness:
        # txn does not have witness data, so txid==wtxix
        return get_hash256(fd, poslen)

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
    get_hash256(fd, body_poslen, hasher=rv)

    # assume last 4 bytes are the lock_time
    fd.seek(sum(poslen) - 4)

    rv.update(fd.read(4))

    return trezorcrypto.sha256(rv.digest()).digest()


def get_hash256(fd, poslen, hasher=None):
    # return the double-sha256 of a value, without loading it into memory
    pos, ll = poslen
    rv = hasher or trezorcrypto.sha256()

    fd.seek(pos)
    while ll:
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

    def parse(self, fd):
        self.fd = fd

        while True:
            ks = deser_compact_size(fd)
            if ks is None:
                break
            if ks == 0:
                break

            key = fd.read(ks)
            vs = deser_compact_size(fd)
            assert vs is not None, 'eof'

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
                self.fd.seek(pos)
                while ll:
                    t = self.fd.read(min(64, ll))
                    out_fd.write(t)
                    ll -= len(t)

        elif isinstance(val, list):
            # for subpaths lists (LE32 ints)
            assert ktype in (PSBT_IN_BIP32_DERIVATION, PSBT_OUT_BIP32_DERIVATION)
            out_fd.write(ser_compact_size(len(val) * 4))
            for i in val:
                out_fd.write(pack('<I', i))
        else:
            out_fd.write(ser_compact_size(len(val)))
            out_fd.write(val)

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


# Track details of each output of PSBT
#
class psbtOutputProxy(psbtProxy):
    short_values = {PSBT_OUT_AMOUNT, PSBT_OUT_SP_V0_LABEL}
    no_keys = {PSBT_OUT_REDEEM_SCRIPT, PSBT_OUT_WITNESS_SCRIPT,
               PSBT_OUT_TAP_INTERNAL_KEY, PSBT_OUT_TAP_TREE,
               PSBT_OUT_AMOUNT, PSBT_OUT_SCRIPT, PSBT_OUT_SP_V0_INFO,
               PSBT_OUT_SP_V0_LABEL}
    blank_flds = ('unknowns', 'subpaths', 'redeem_script', 'witness_script',
                  'is_change', 'num_our_keys', 'tap_internal_key', 'tap_tree',
                  'tap_subpaths', 'policy_branch', 'policy_address_index',
                  'amount', 'output_script', 'computed_script',
                  'sp_v0_info', 'sp_v0_label')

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
        elif kt == PSBT_OUT_AMOUNT:
            assert len(val) == 8, 'invalid PSBTv2 output amount'
            self.amount = unpack('<q', val)[0]
            if not 0 <= self.amount <= MAX_MONEY:
                raise FatalPSBTIssue('Invalid PSBTv2 output amount')
        elif kt == PSBT_OUT_SCRIPT:
            self.output_script = val
        elif kt == PSBT_OUT_SP_V0_INFO:
            assert val[1] == 66, 'invalid BIP375 output info'
            self.sp_v0_info = val
        elif kt == PSBT_OUT_SP_V0_LABEL:
            assert len(val) == 4, 'invalid BIP375 output label'
            self.sp_v0_label = unpack('<I', val)[0]
        else:
            self.unknowns[key] = val

    def validate_version(self, psbt_version):
        if psbt_version == 0:
            assert self.amount is None and self.output_script is None, \
                'PSBTv2 output field in PSBTv0'
            assert self.sp_v0_info is None and self.sp_v0_label is None, \
                'BIP375 output field in PSBTv0'
            return

        assert self.amount is not None, 'missing PSBTv2 output amount'
        assert self.output_script is not None or self.sp_v0_info is not None, \
            'missing PSBTv2 output script'
        if self.sp_v0_label is not None:
            assert self.sp_v0_info is not None, \
                'silent payment label without info'

    def get_output_script(self):
        if self.computed_script is not None:
            return self.computed_script
        if self.output_script is None:
            return None
        return self.get(self.output_script)

    def get_sp_v0_info(self):
        if self.sp_v0_info is None:
            return None
        return self.get(self.sp_v0_info)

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

        if self.amount is not None:
            wr(PSBT_OUT_AMOUNT, pack('<q', self.amount))

        output_script = self.computed_script or self.output_script
        if output_script:
            wr(PSBT_OUT_SCRIPT, output_script)

        if self.sp_v0_info:
            wr(PSBT_OUT_SP_V0_INFO, self.sp_v0_info)

        if self.sp_v0_label is not None:
            wr(PSBT_OUT_SP_V0_LABEL, pack('<I', self.sp_v0_label))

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

        if self.sp_v0_info is not None:
            # Show labeled or unlabeled silent payment outputs as payments
            # rather than trusting ordinary BIP32 change metadata.
            return

        num_ours = self.parse_subpaths(my_xfp)

        if num_ours == 0:
            # - not considered fraud because other signers looking at PSBT may have them
            # - user will see them as normal outputs, which they are from our PoV.
            return

        # - must match expected address for this output, coming from unsigned txn
        addr_type, addr_or_pubkey, is_segwit = txo.get_address()

        if active_policy and not (active_policy.context == 'wsh' and
                                  addr_type == 'p2sh' and is_segwit):
            # Owning a destination key does not preserve the policy's spending
            # conditions. Only an exact policy match may be hidden as change.
            self.is_change = False
            return

        if self.subpaths and len(self.subpaths) == 1:
            # p2pk, p2pkh, p2wpkh cases
            expect_pubkey, = self.subpaths.keys()
            single_key_path = next(iter(self.subpaths.values()))
            expected_addr_format = expected_single_sig_addr_format(single_key_path)
            is_script_wallet_path = len(single_key_path) >= 2 and \
                (single_key_path[1] & 0x7fffffff) in (45, 48)
        elif self.tap_subpaths and len(self.tap_subpaths) == 1:
            expect_pubkey, = self.tap_subpaths.keys()
            tap_path, _ = next(iter(self.tap_subpaths.values()))
            expected_addr_format = expected_single_sig_addr_format(tap_path)
            is_script_wallet_path = False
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

        if addr_type == 'p2pk':
            # Raw P2PK does not have a supported single-sig derivation policy.
            # Keep it visible instead of classifying it as change.
            return

        # Figure out what the hashed addr should be
        pkh = addr_or_pubkey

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

                # redeem script must be exactly what we expect
                # - pubkeys will be reconstructed from derived paths here
                # - BIP45, BIP67 rules applied
                # - p2sh-p2wsh needs witness script here, not redeem script value
                # - if details provided in output section, must our match multisig wallet
                try:
                    active_multisig.validate_script(witness_script or redeem_script,
                                                    subpaths=self.subpaths)
                except BaseException:
                    raise FraudulentChangeOutput(out_idx, CHANGE_MULTISIG_SETUP_MISMATCH)

                if is_segwit:
                    # p2wsh case
                    # - need witness script and check it's hash against proposed p2wsh value
                    assert len(addr_or_pubkey) == 32
                    expect_wsh = trezorcrypto.sha256(witness_script).digest()
                    if expect_wsh != addr_or_pubkey:
                        raise FraudulentChangeOutput(out_idx, CHANGE_ADDRESS_NOT_OURS)

                    self.is_change = True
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

        # We will check pubkey value at the last second, during signing.
        self.is_change = True


# Track details of each input of PSBT
#
class psbtInputProxy(psbtProxy):

    # just need to store a simple number for these
    short_values = {PSBT_IN_SIGHASH_TYPE, PSBT_IN_PREVIOUS_TXID,
                    PSBT_IN_OUTPUT_INDEX, PSBT_IN_SEQUENCE,
                    PSBT_IN_REQUIRED_TIME_LOCKTIME,
                    PSBT_IN_REQUIRED_HEIGHT_LOCKTIME}

    # only part-sigs have a key to be stored.
    no_keys = {PSBT_IN_NON_WITNESS_UTXO, PSBT_IN_WITNESS_UTXO, PSBT_IN_SIGHASH_TYPE,
               PSBT_IN_REDEEM_SCRIPT, PSBT_IN_WITNESS_SCRIPT, PSBT_IN_FINAL_SCRIPTSIG,
               PSBT_IN_FINAL_SCRIPTWITNESS, PSBT_IN_TAP_KEY_SIG, PSBT_IN_TAP_INTERNAL_KEY,
               PSBT_IN_TAP_MERKLE_ROOT, PSBT_IN_PREVIOUS_TXID, PSBT_IN_OUTPUT_INDEX,
               PSBT_IN_SEQUENCE, PSBT_IN_REQUIRED_TIME_LOCKTIME,
               PSBT_IN_REQUIRED_HEIGHT_LOCKTIME}

    blank_flds = ('unknowns',
                  'utxo', 'witness_utxo', 'sighash',
                  'redeem_script', 'witness_script', 'fully_signed',
                  'is_segwit', 'is_multisig', 'is_p2sh', 'num_our_keys',
                  'required_key', 'scriptSig', 'amount', 'scriptCode', 'added_sig',
                  'added_sigs',
                  'tap_internal_key', 'tap_key_sig', 'tap_merkle_root',
                  'policy_spend_plan', 'previous_txid', 'output_index',
                  'sequence', 'required_time_locktime',
                  'required_height_locktime')

    def __init__(self, fd, idx):
        super().__init__()

        # self.utxo = None
        # self.witness_utxo = None
        self.part_sig = {}
        # self.sighash = None
        self.subpaths = {}          # will typically be non-empty for all inputs
        self.tap_subpaths = {}
        self.tap_script_sigs = {}
        self.tap_leaf_scripts = {}
        self.sp_ecdh_shares = {}
        self.sp_dleq_proofs = {}
        # self.redeem_script = None
        # self.witness_script = None

        # Non-zero if one or more of our signing keys involved in input
        # self.num_our_keys = None

        # things we've learned
        # self.fully_signed = False

        # we can't really learn this until we take apart the UTXO's scriptPubKey
        # self.is_segwit = None
        # self.is_multisig = None
        # self.is_p2sh = False

        # self.required_key = None    # which of our keys will be used to sign input
        # self.scriptSig = None
        # self.amount = None
        # self.scriptCode = None      # only expected for segwit inputs

        # after signing, we'll have a signature to add to output PSBT
        # self.added_sig = None
        # self.tap_key_sig = None

        self.parse(fd)
        gc.collect()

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

        # sighash, but we're probably going to ignore anyway.
        is_taproot = len(self.tap_subpaths) > 0

        if self.sighash is None:
            # Taproot PSBTs can be built with no explicit sighash
            self.sighash = SIGHASH_DEFAULT if is_taproot else SIGHASH_ALL

        # Which types are supported depends on how this input gets signed.
        # SIGHASH_DEFAULT only exists for taproot (BIP-341); elsewhere zero is not a
        # defined hash type, so the signers below have nothing to do with it.
        # - someday we will expand to other types, but not yet
        supported = VALID_SIGHASHES if is_taproot else (SIGHASH_ALL,)

        if self.sighash not in supported:
            raise FatalPSBTIssue('Input #%d: unsupported sighash type %d' % (idx, self.sighash))

        # How complete is the set of signatures so far?
        # - assuming PSBT creator doesn't give us extra data not required
        # - seems harmless if they fool us into thinking already signed; we do nothing
        # - could also look at pubkey needed vs. sig provided
        # - could consider structure of MofN in p2sh cases
        num_subpaths = len(self.subpaths)

        if len(self.tap_subpaths) > 0:
            # For key-path taproot signing, presence of tap_key_sig means the input is signed.
            self.fully_signed = self.tap_key_sig is not None
        elif num_subpaths > 0:
            self.fully_signed = len(self.part_sig) >= num_subpaths
        else:
            # No signatures at all yet for this input (typical non multisig)
            self.fully_signed = False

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

    def determine_my_signing_key(self, my_idx, utxo, my_xfp, psbt):
        # See what it takes to sign this particular input
        # - type of script
        # - which pubkey needed
        # - scriptSig value
        # - also validates redeem_script when present

        self.amount = utxo.nValue

        if (not self.subpaths and not self.tap_subpaths) or self.fully_signed:
            # without xfp+path we will not be able to sign this input
            # - okay if fully signed
            # - okay if payjoin or other multi-signer (not multisig) txn
            self.required_key = None
            return

        self.is_multisig = False
        self.is_p2sh = False
        which_key = None
        matched_policy = False

        addr_type, addr_or_pubkey, addr_is_segwit = utxo.get_address()
        if addr_is_segwit and not self.is_segwit:
            self.is_segwit = True

        if addr_type == 'p2sh':
            # multisig input
            self.is_p2sh = True

            # we must have the redeem script already (else fail)
            ks = self.witness_script or self.redeem_script
            if not ks:
                raise FatalPSBTIssue("Missing redeem/witness script for input #%d" % my_idx)

            redeem_script = self.get(ks)
            self.scriptSig = redeem_script

            # new cheat: psbt creator probably telling us exactly what key
            # to use, by providing exactly one. This is ideal for p2sh wrapped p2pkh
            if len(self.subpaths) == 1:
                which_key, = self.subpaths.keys()
            else:
                # Assume we'll be signing with any key we know
                # - limitation: we cannot be two legs of a multisig
                # - but if partial sig already in place, ignore that one
                for pubkey, path in self.subpaths.items():
                    if self.part_sig and (pubkey in self.part_sig):
                        # pubkey has already signed, so ignore
                        continue

                    if path[0] == my_xfp or path[0] == swab32(my_xfp):
                        # slight chance of dup xfps, so handle
                        if not which_key:
                            which_key = set()

                        which_key.add(pubkey)

            if not addr_is_segwit and \
                    len(redeem_script) == 22 and \
                    redeem_script[0] == 0 and redeem_script[1] == 20:
                # it's actually segwit p2pkh inside p2sh
                addr_type = 'p2sh-p2wpkh'
                addr = redeem_script[2:22]
                self.is_segwit = True
            else:
                # multiple keys involved, we probably can't do the finalize step
                self.is_multisig = True

            if self.witness_script and not self.is_segwit and self.is_multisig:
                # bugfix
                addr_type = 'p2sh-p2wsh'
                self.is_segwit = True

        elif addr_type == 'p2pkh':
            # input is hash160 of a single public key
            self.scriptSig = utxo.scriptPubKey
            addr = addr_or_pubkey

            for pubkey in self.subpaths:
                if hash160(pubkey) == addr:
                    which_key = pubkey
                    break

        elif addr_type == 'p2pk':
            # input is single public key (less common)
            self.scriptSig = utxo.scriptPubKey
            assert len(addr_or_pubkey) == 33

            if addr_or_pubkey in self.subpaths:
                which_key = addr_or_pubkey

        elif addr_type == 'p2tr':
            # input is an x-only public key or merkle tree root
            self.scriptSig = utxo.scriptPubKey

            if len(self.tap_subpaths) == 1:  # No script path
                subpath = list(self.tap_subpaths.items())[0]
                pubkey, (path, tap_hashes) = subpath
                tweaked_pubkey = output_script(pubkey, None)[2:] if not tap_hashes else None
                if not self.tap_leaf_scripts and path and path[0] == my_xfp and \
                        tweaked_pubkey == addr_or_pubkey:
                    which_key = pubkey

            if self.tap_leaf_scripts or any(hashes for _, hashes in self.tap_subpaths.values()):
                raise FatalPSBTIssue('Taproot script-path signing is not supported')
        else:
            # we don't know how to "solve" this type of input
            pass

        if addr_is_segwit and self.witness_script and self.is_multisig and which_key:
            # Native P2WSH registered policies are matched before the legacy
            # CHECKMULTISIG disassembler.  Only an immutable SpendPlan crosses
            # from policy parsing into the signing task.
            from common import settings
            policy_records = settings.get('wallet_policies', [])
            if policy_records:
                from wallet_policy import WalletPolicyRegistry
                import chains
                matches = []
                for policy in WalletPolicyRegistry(settings).iter_policies(xfp2str(my_xfp).lower()):
                    try:
                        plan = policy.make_spend_plan(
                            my_idx, self.subpaths, utxo.scriptPubKey,
                            redeem_script, chains.current_chain(), my_xfp,
                            self.sighash)
                        matches.append((policy, plan))
                    except MemoryError:
                        raise
                    except Exception:
                        pass
                if len(matches) > 1:
                    raise FatalPSBTIssue('Input #%d matches multiple wallet policies' % my_idx)
                if matches:
                    policy, plan = matches[0]
                    if psbt.active_multisig:
                        raise FatalPSBTIssue('Cannot mix registered wallet policy and legacy multisig inputs')
                    if psbt.active_policy and psbt.active_policy.policy_id != policy.policy_id:
                        raise FatalPSBTIssue('Cannot sign inputs from multiple wallet policies')
                    psbt.active_policy = policy
                    self.policy_spend_plan = plan
                    unsigned_keys = set(plan.expected_pubkeys) - set(self.part_sig)
                    which_key = unsigned_keys or None
                    matched_policy = True

            if not matched_policy:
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
                if psbt.xpubs:
                    psbt.handle_xpubs(M, N)
                if not psbt.active_multisig:
                    psbt.active_multisig = MultisigWallet.find_match(M, N, xfp_paths)
                if not psbt.active_multisig:
                    raise FatalPSBTIssue('Unknown multisig wallet')

            # Check the actual input even when global XPUBs selected the wallet.
            psbt.active_multisig.assert_matching(M, N, xfp_paths)

            # validate redeem script, by disassembling it and checking all pubkeys
            try:
                psbt.active_multisig.validate_script(redeem_script, subpaths=self.subpaths)
            except BaseException as exc:
                sys.print_exception(exc)
                raise FatalPSBTIssue('Input #%d: %s' % (my_idx, exc))

        # if not which_key and DEBUG:
        #     print("no key: input #%d: type=%s segwit=%d a_or_pk=%s scriptPubKey=%s" % (
        #             my_idx, addr_type, self.is_segwit or 0,
        #             b2a_hex(addr_or_pubkey), b2a_hex(utxo.scriptPubKey)))

        self.required_key = which_key

        if self.is_segwit:
            if ('pkh' in addr_type):
                # This comment from <https://bitcoincore.org/en/segwit_wallet_dev/>:
                #
                #   Please note that for a P2SH-P2WPKH, the scriptCode is always 26
                #   bytes including the leading size byte, as 0x1976a914{20-byte keyhash}88ac,
                #   NOT the redeemScript nor scriptPubKey
                #
                # Also need this scriptCode for native segwit p2pkh
                #
                assert not self.is_multisig
                self.scriptCode = b'\x19\x76\xa9\x14' + addr + b'\x88\xac'
            elif addr_type == 'p2tr':
                pass
            elif not self.scriptCode:
                # Segwit P2SH. We need the witness script to be provided.
                if not self.witness_script:
                    raise FatalPSBTIssue('Need witness script for input #%d' % my_idx)

                # "scriptCode is witnessScript preceeded by a
                #  compactSize integer for the size of witnessScript"
                self.scriptCode = ser_string(self.get(self.witness_script))

        # Could probably free self.subpaths and self.redeem_script now, but only if we didn't
        # need to re-serialize as a PSBT.

    def get_signing_node(self, sv, my_xfp, my_idx):
        if self.is_multisig:
            # The fingerprint is only a hint. Derive each candidate to prove
            # that Passport owns one of the public keys required by the script.
            for which_key in self.required_key:
                skp = keypath_to_str(self.subpaths[which_key])
                node = sv.derive_path(skp, register=True)
                if node.public_key() == which_key:
                    return node, which_key

            raise AssertionError("Input #%d needs pubkey this Passport doesn't have." % my_idx)

        which_key = self.required_key

        if self.subpaths and \
                (self.subpaths[which_key][0] == my_xfp or
                 self.subpaths[which_key][0] == swab32(my_xfp)):
            skp = keypath_to_str(self.subpaths[which_key])
            node = sv.derive_path(skp, register=True)
            pubkey = node.public_key()
        elif self.tap_subpaths and \
                (self.tap_subpaths[which_key][0][0] == my_xfp or
                 self.tap_subpaths[which_key][0][0] == swab32(my_xfp)):
            skp = keypath_to_str(self.tap_subpaths[which_key][0])
            node = sv.derive_path(skp, register=True)
            pubkey = node.public_key()[1:]
        else:
            raise AssertionError("Input #%d has no Passport signing path." % my_idx)

        if pubkey != which_key:
            raise AssertionError("Path (%s) led to wrong pubkey for input #%d" % (skp, my_idx))

        return node, which_key

    def store(self, kt, key, val):
        # Capture what we are interested in.

        if kt == PSBT_IN_NON_WITNESS_UTXO:
            self.utxo = val
        elif kt == PSBT_IN_WITNESS_UTXO:
            self.witness_utxo = val
        elif kt == PSBT_IN_PARTIAL_SIG:
            self.part_sig[key[1:]] = val
        elif kt == PSBT_IN_BIP32_DERIVATION:
            self.subpaths[key[1:]] = val
        elif kt == PSBT_IN_REDEEM_SCRIPT:
            self.redeem_script = val
        elif kt == PSBT_IN_WITNESS_SCRIPT:
            self.witness_script = val
        elif kt == PSBT_IN_SIGHASH_TYPE:
            self.sighash = unpack('<I', val)[0]
        elif kt == PSBT_IN_TAP_KEY_SIG:
            self.tap_key_sig = val
        elif kt == PSBT_IN_TAP_SCRIPT_SIG:
            self.tap_script_sigs[key[1:]] = val
        elif kt == PSBT_IN_TAP_LEAF_SCRIPT:
            self.tap_leaf_scripts[key[1:]] = val
        elif kt == PSBT_IN_TAP_BIP32_DERIVATION:
            self.tap_subpaths[key[1:]] = val
        elif kt == PSBT_IN_TAP_INTERNAL_KEY:
            self.tap_internal_key = val
        elif kt == PSBT_IN_TAP_MERKLE_ROOT:
            self.tap_merkle_root = val
        elif kt == PSBT_IN_PREVIOUS_TXID:
            assert len(val) == 32, 'invalid PSBTv2 previous txid'
            self.previous_txid = val
        elif kt == PSBT_IN_OUTPUT_INDEX:
            assert len(val) == 4, 'invalid PSBTv2 output index'
            self.output_index = unpack('<I', val)[0]
        elif kt == PSBT_IN_SEQUENCE:
            assert len(val) == 4, 'invalid PSBTv2 sequence'
            self.sequence = unpack('<I', val)[0]
        elif kt == PSBT_IN_REQUIRED_TIME_LOCKTIME:
            assert len(val) == 4, 'invalid PSBTv2 time locktime'
            self.required_time_locktime = unpack('<I', val)[0]
            assert self.required_time_locktime >= 500000000, \
                'invalid PSBTv2 time locktime'
        elif kt == PSBT_IN_REQUIRED_HEIGHT_LOCKTIME:
            assert len(val) == 4, 'invalid PSBTv2 height locktime'
            self.required_height_locktime = unpack('<I', val)[0]
            assert 0 < self.required_height_locktime < 500000000, \
                'invalid PSBTv2 height locktime'
        elif kt == PSBT_IN_SP_ECDH_SHARE:
            assert len(key) == 34 and val[1] == 33, \
                'invalid BIP375 input ECDH share'
            self.sp_ecdh_shares[key[1:]] = val
        elif kt == PSBT_IN_SP_DLEQ:
            assert len(key) == 34 and val[1] == 64, \
                'invalid BIP375 input DLEQ proof'
            self.sp_dleq_proofs[key[1:]] = val
        else:
            # including: PSBT_IN_FINAL_SCRIPTSIG, PSBT_IN_FINAL_SCRIPTWITNESS
            self.unknowns[key] = val

    def validate_version(self, psbt_version):
        has_v2 = any(value is not None for value in (
            self.previous_txid, self.output_index, self.sequence,
            self.required_time_locktime, self.required_height_locktime))
        has_bip375 = bool(self.sp_ecdh_shares or self.sp_dleq_proofs)
        if psbt_version == 0:
            assert not has_v2 and not has_bip375, \
                'PSBTv2 input field in PSBTv0'
            return

        assert self.previous_txid is not None, 'missing PSBTv2 previous txid'
        assert self.output_index is not None, 'missing PSBTv2 output index'

    def enforce_silent_payment_sighash(self):
        if self.sighash is not None and self.sighash != SIGHASH_ALL:
            raise FatalPSBTIssue('Silent payments require SIGHASH_ALL')
        for signature in self.part_sig.values():
            signature = self.get(signature)
            if not signature or signature[-1] != SIGHASH_ALL:
                raise FatalPSBTIssue('Silent payments require SIGHASH_ALL')
        if self.tap_key_sig is not None:
            signature = (self.get(self.tap_key_sig)
                         if isinstance(self.tap_key_sig, tuple)
                         else self.tap_key_sig)
            if len(signature) != 65 or signature[-1] != SIGHASH_ALL:
                raise FatalPSBTIssue('Silent payments require SIGHASH_ALL')
        for signature in self.tap_script_sigs.values():
            signature = (self.get(signature)
                         if isinstance(signature, tuple)
                         else signature)
            if len(signature) != 65 or signature[-1] != SIGHASH_ALL:
                raise FatalPSBTIssue('Silent payments require SIGHASH_ALL')
        self.sighash = SIGHASH_ALL

    def serialize(self, out_fd, my_idx):
        # Output this input's values; might include signatures that weren't there before

        def wr(*a):
            self.write(out_fd, *a)

        if self.utxo:
            wr(PSBT_IN_NON_WITNESS_UTXO, self.utxo)
        if self.witness_utxo:
            wr(PSBT_IN_WITNESS_UTXO, self.witness_utxo)

        if self.part_sig:
            for pk in self.part_sig:
                wr(PSBT_IN_PARTIAL_SIG, self.part_sig[pk], pk)

        if self.added_sig:
            pubkey, sig = self.added_sig
            wr(PSBT_IN_PARTIAL_SIG, sig, pubkey)
        if self.added_sigs:
            for pubkey, sig in self.added_sigs.items():
                wr(PSBT_IN_PARTIAL_SIG, sig, pubkey)

        if self.sighash is not None:
            wr(PSBT_IN_SIGHASH_TYPE, pack('<I', self.sighash))

        for k in self.subpaths:
            wr(PSBT_IN_BIP32_DERIVATION, self.subpaths[k], k)

        if self.redeem_script:
            wr(PSBT_IN_REDEEM_SCRIPT, self.redeem_script)

        if self.witness_script:
            wr(PSBT_IN_WITNESS_SCRIPT, self.witness_script)

        if self.tap_key_sig:
            wr(PSBT_IN_TAP_KEY_SIG, self.tap_key_sig)

        for k in self.tap_script_sigs:
            wr(PSBT_IN_TAP_SCRIPT_SIG, self.tap_script_sigs[k], k)

        for control_block in self.tap_leaf_scripts:
            wr(PSBT_IN_TAP_LEAF_SCRIPT, self.tap_leaf_scripts[control_block],
               control_block)

        for k in self.tap_subpaths:
            wr(PSBT_IN_TAP_BIP32_DERIVATION, self.tap_subpaths[k], k)

        if self.tap_internal_key:
            wr(PSBT_IN_TAP_INTERNAL_KEY, self.tap_internal_key)

        if self.tap_merkle_root:
            wr(PSBT_IN_TAP_MERKLE_ROOT, self.tap_merkle_root)

        if self.previous_txid is not None:
            wr(PSBT_IN_PREVIOUS_TXID, self.previous_txid)
        if self.output_index is not None:
            wr(PSBT_IN_OUTPUT_INDEX, pack('<I', self.output_index))
        if self.sequence is not None:
            wr(PSBT_IN_SEQUENCE, pack('<I', self.sequence))
        if self.required_time_locktime is not None:
            wr(PSBT_IN_REQUIRED_TIME_LOCKTIME,
               pack('<I', self.required_time_locktime))
        if self.required_height_locktime is not None:
            wr(PSBT_IN_REQUIRED_HEIGHT_LOCKTIME,
               pack('<I', self.required_height_locktime))
        for scan_key in self.sp_ecdh_shares:
            wr(PSBT_IN_SP_ECDH_SHARE,
               self.sp_ecdh_shares[scan_key], scan_key)
        for scan_key in self.sp_dleq_proofs:
            wr(PSBT_IN_SP_DLEQ, self.sp_dleq_proofs[scan_key], scan_key)

        for k in self.unknowns:
            self.write(out_fd, k[0], self.unknowns[k], k[1:], raw=True)


class psbtObject(psbtProxy):
    "Just? parse and store"

    short_values = {PSBT_GLOBAL_TX_VERSION, PSBT_GLOBAL_FALLBACK_LOCKTIME,
                    PSBT_GLOBAL_INPUT_COUNT, PSBT_GLOBAL_OUTPUT_COUNT,
                    PSBT_GLOBAL_TX_MODIFIABLE}
    blank_flds = ('unknowns', 'psbt_version', 'fallback_locktime',
                  'tx_modifiable', 'silent_payment_shares_only')
    no_keys = {PSBT_GLOBAL_UNSIGNED_TX, PSBT_GLOBAL_TX_VERSION,
               PSBT_GLOBAL_FALLBACK_LOCKTIME, PSBT_GLOBAL_INPUT_COUNT,
               PSBT_GLOBAL_OUTPUT_COUNT, PSBT_GLOBAL_TX_MODIFIABLE}

    def __init__(self):
        super().__init__()

        # global objects
        self.txn = None
        self.psbt_version = None  # Absent means version 0; preserve explicit 0 on export.
        self.xpubs = []         # tuples(xfp_path, xpub)
        self.fallback_locktime = None
        self.tx_modifiable = None
        self.sp_ecdh_shares = {}
        self.sp_dleq_proofs = {}
        self.silent_payment_shares_only = False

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

        self.warnings = []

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
            if self.psbt_version is not None:
                raise FatalPSBTIssue('Duplicate PSBT version field')
            # BIP174 / BIP370: no key data and four little-endian version bytes.
            version = unpack('<I', self.get(val))[0]
            if version not in (0, 2):
                raise FatalPSBTIssue('Unsupported PSBT version')
            self.psbt_version = version
        elif kt == PSBT_GLOBAL_TX_VERSION:
            assert len(val) == 4, 'invalid PSBTv2 transaction version'
            self.txn_version = unpack('<i', val)[0]
        elif kt == PSBT_GLOBAL_FALLBACK_LOCKTIME:
            assert len(val) == 4, 'invalid PSBTv2 fallback locktime'
            self.fallback_locktime = unpack('<I', val)[0]
        elif kt in (PSBT_GLOBAL_INPUT_COUNT, PSBT_GLOBAL_OUTPUT_COUNT):
            count, encoded_len = deser_compact_size_bytes(val)
            assert encoded_len == len(val) and count > 0, 'invalid PSBTv2 count'
            if kt == PSBT_GLOBAL_INPUT_COUNT:
                self.num_inputs = count
            else:
                self.num_outputs = count
        elif kt == PSBT_GLOBAL_TX_MODIFIABLE:
            assert len(val) == 1, 'invalid PSBTv2 modifiable flags'
            self.tx_modifiable = val[0]
            assert self.tx_modifiable & ~7 == 0, \
                'unsupported PSBTv2 modifiable flags'
        elif kt == PSBT_GLOBAL_SP_ECDH_SHARE:
            assert len(key) == 34 and val[1] == 33, \
                'invalid BIP375 global ECDH share'
            self.sp_ecdh_shares[key[1:]] = val
        elif kt == PSBT_GLOBAL_SP_DLEQ:
            assert len(key) == 34 and val[1] == 64, \
                'invalid BIP375 global DLEQ proof'
            self.sp_dleq_proofs[key[1:]] = val
        else:
            self.unknowns[key] = val

    def output_iter(self):
        # yield the txn's outputs: index, (CTxOut object) for each
        if self.psbt_version == 2:
            total_out = 0
            for idx, output in enumerate(self.outputs):
                script = output.get_output_script()
                if script is None:
                    raise FatalPSBTIssue(
                        'Silent payment output #%d has not been computed' % idx)
                if not 0 <= output.amount <= MAX_MONEY:
                    raise FatalPSBTIssue('Invalid amount for output #%d' % idx)
                tx_out = CTxOut(output.amount, script)
                total_out += tx_out.nValue
                if total_out > MAX_MONEY:
                    raise FatalPSBTIssue(
                        'Total output amount exceeds maximum at output #%d' % idx)
                yield idx, tx_out
            if self.total_value_out is None:
                self.total_value_out = total_out
            else:
                assert self.total_value_out == total_out
            return

        assert self.vout_start is not None      # must call input_iter/validate first

        fd = self.fd
        fd.seek(self.vout_start)

        total_out = 0
        tx_out = CTxOut()
        for idx in range(self.num_outputs):

            tx_out.deserialize(fd)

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

    def has_silent_payment_outputs(self):
        outputs = getattr(self, 'outputs', None) or ()
        return any(getattr(output, 'sp_v0_info', None) is not None
                   for output in outputs)

    def validate_bip375_structure(self):
        has_outputs = self.has_silent_payment_outputs()
        has_data = bool(self.sp_ecdh_shares or self.sp_dleq_proofs or any(
            item.sp_ecdh_shares or item.sp_dleq_proofs
            for item in self.inputs))
        if not has_outputs:
            assert not has_data, 'BIP375 proof data without silent payment output'
            return

        assert self.psbt_version == 2, 'silent payment output requires PSBTv2'
        assert set(self.sp_ecdh_shares) == set(self.sp_dleq_proofs), \
            'incomplete BIP375 global proof data'
        for item in self.inputs:
            assert set(item.sp_ecdh_shares) == set(item.sp_dleq_proofs), \
                'incomplete BIP375 input proof data'
        if any(output.output_script is not None for output in self.outputs
               if output.sp_v0_info is not None):
            assert not self.tx_modifiable, \
                'computed silent payment output remains modifiable'

    def prepare_silent_payment_outputs(self, sensitive_values):
        if not self.has_silent_payment_outputs():
            return True

        self.silent_payment_shares_only = False
        from silent_payments import create_bip375_data_from_psbt

        output_info = [(index, output.get_sp_v0_info())
                       for index, output in enumerate(self.outputs)
                       if output.sp_v0_info is not None]
        scripts, global_data = create_bip375_data_from_psbt(
            self, output_info, sensitive_values)

        if scripts is None:
            self.silent_payment_shares_only = True
            return False

        for index, expected_script in scripts.items():
            supplied_script = self.outputs[index].get_output_script()
            if supplied_script is not None and supplied_script != expected_script:
                raise FatalPSBTIssue(
                    'Silent payment output #%d is incorrect' % index)

        for index, expected_script in scripts.items():
            self.outputs[index].computed_script = expected_script
        self.sp_ecdh_shares = {
            scan_key: data[0] for scan_key, data in global_data.items()}
        self.sp_dleq_proofs = {
            scan_key: data[1] for scan_key, data in global_data.items()}
        self.tx_modifiable = 0
        return True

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

        self.num_inputs = num_in
        # print('self.num_inputs = {}'.format(self.num_inputs ))

        # all the ins are in sequence starting at this position
        self.vin_start = _skip_n_objs(fd, num_in, 'CTxIn')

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

        if self.psbt_version == 2:
            for idx, psbt_input in enumerate(self.inputs):
                prevout = COutPoint(
                    uint256_from_bytes(psbt_input.previous_txid),
                    psbt_input.output_index)
                sequence = (psbt_input.sequence
                            if psbt_input.sequence is not None
                            else 0xffffffff)
                yield idx, CTxIn(prevout, bytes(), sequence)
            return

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

        candidates = MultisigWallet.find_candidates(xfp_paths)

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
        if self.psbt_version == 2:
            assert self.txn is None, 'PSBTv2 must not contain unsigned transaction'
            assert self.txn_version == 2, 'bad txn version'
        else:
            assert self.txn[1] > 63, 'too short'

        # this parses the input TXN in-place
        has_silent_outputs = self.has_silent_payment_outputs()
        for idx, txin in self.input_iter():
            gc.collect()
            if has_silent_outputs:
                self.inputs[idx].enforce_silent_payment_sighash()
            self.inputs[idx].validate(idx, txin, self.my_xfp)

        gc.collect()

        assert len(self.inputs) == self.num_inputs, 'ni mismatch'

        gc.collect()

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
        for idx, txo in self.output_iter():
            self.outputs[idx].validate(idx, txo, self.my_xfp, self.active_multisig,
                                       self.active_policy)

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
        per_fee = None
        if self.total_value_out == 0:
            per_fee = 100
        elif total_non_change_out == 0:
            self.self_send = True
        elif self.fee_is_verified:
            # Calculate fee based on non-change output value
            per_fee = (fee / total_non_change_out) * 100

        if not self.fee_is_verified:
            self.warnings.append(
                ('Unverified Fee',
                 'One or more input amounts were supplied by another wallet, '
                 'so Passport cannot verify the network fee.'))
        elif self.self_send:
            # self.warnings.append(('Self-Send', 'All outputs are being sent back to this wallet.'))
            per_fee = (fee / self.total_value_out) * 100
            if per_fee >= 5:
                self.warnings.append(('Big Fee', 'Network fee is more than '
                                      '5%% of total non-change value (%.1f%%).' % per_fee))
        else:
            if fee > total_non_change_out:
                self.warnings.append(('Huge Fee', 'Network fee is larger than the amount you are sending.'))
            elif per_fee >= 5:
                self.warnings.append(('Big Fee', 'Network fee is more than '
                                      '5%% of total non-change value (%.1f%%).' % per_fee))

        # Enforce policy related to change outputs
        self.consider_dangerous_change(self.my_xfp)

    def consider_dangerous_change(self, my_xfp):
        # Enforce some policy on change outputs:
        # - need to "look like" they are going to same wallet as inputs came from
        # - range limit last two path components (numerically)
        # - same pattern of hard/not hardened components
        # - MAX_PATH_DEPTH already enforced before this point
        #
        in_paths = []
        for inp in self.inputs:
            if inp.fully_signed:
                continue
            if not inp.required_key:
                continue
            if not inp.subpaths and not inp.tap_subpaths:
                continue        # not expected if we're signing it
            paths = []
            if inp.subpaths:
                paths.extend(inp.subpaths.values())
            if inp.tap_subpaths:
                paths.extend([path for (path, tap_hash) in inp.tap_subpaths.values()])
            for path in paths:
                if path[0] == my_xfp:
                    in_paths.append(path[1:])

        if not in_paths:
            # We aren't adding any signatures? Can happen but we're going to be
            # showing a warning about that elsewhere.
            return

        shortest = min(len(i) for i in in_paths)
        longest = max(len(i) for i in in_paths)
        if shortest != longest or shortest <= 2:
            # We aren't seeing shared input path lengths.
            # They are probbably doing weird stuff, so leave them alone.
            return

        # Assumption: hard/not hardened depths will match for all address in wallet
        def hard_bits(p):
            return [bool(i & 0x80000000) for i in p]

        # Assumption: common wallets modulate the last two components only
        # of the path. Typically m/.../change/index where change is {0, 1}
        # and index changes slowly over lifetime of wallet (increasing)
        # With the use of super-accounts that combine taproot and segwit
        # accounts of the same account index, the purpose (index 0)
        # can mismatch and still be part of the same super-account.
        path_len = shortest
        full_path_prefix = in_paths[0][0:-2]
        partial_path_prefix = in_paths[0][1:-2]
        idx_max = max(i[-1] & 0x7fffffff for i in in_paths) + 200
        hard_pattern = hard_bits(in_paths[0])

        probs = []
        for nout, out in enumerate(self.outputs):
            if not out.is_change:
                continue
            if self.active_policy is not None and out.policy_branch is not None:
                # validate() has already reconstructed this output from the
                # registered descriptor and compared its complete script and
                # derivation map. That exact check is stronger than the legacy
                # {0,1}/index-gap heuristic below and also supports multipath
                # policies such as Liana's {0,1} and {2,3} branches.
                continue
            # it's a change output, okay if a p2sh change; we're looking at paths
            paths = []
            if out.subpaths:
                paths.extend(out.subpaths.values())
            if out.tap_subpaths:
                paths.extend([path for (path, tap_hash) in out.tap_subpaths.values()])
            for path in paths:
                if path[0] != my_xfp:
                    continue          # possible in p2sh case

                path = path[1:]

                partial_path_mismatch = partial_path_prefix != path[1:-2]
                purpose_mismatch = full_path_prefix[0] != path[0]
                mismatch_allowed = purpose_mismatch_allowed(full_path_prefix[0]) \
                    and purpose_mismatch_allowed(path[0])
                path_mismatch = partial_path_mismatch \
                    or (purpose_mismatch and not mismatch_allowed)

                if len(path) != path_len:
                    iss = "has wrong path length (%d not %d)" % (len(path), path_len)
                elif hard_bits(path) != hard_pattern:
                    iss = "has different hardening pattern"
                elif path_mismatch:
                    iss = "goes to different path prefix"
                elif (path[-2] & 0x7fffffff) not in {0, 1}:
                    iss = "second last component not 0 or 1"
                elif (path[-1] & 0x7fffffff) > idx_max:
                    iss = "last component beyond reasonable gap"
                else:
                    # looks ok
                    continue

                probs.append("Output #%d: %s: %s not %s/{0~1}%s/{0~%d}%s expected"
                             % (nout, iss, keypath_to_str(path, skip=0),
                                keypath_to_str(full_path_prefix, skip=0),
                                "'" if hard_pattern[-2] else "",
                                idx_max, "'" if hard_pattern[-1] else "",
                                ))
                break

        for p in probs:
            self.warnings.append(('Suspicious Change Outputs', p))

    def consider_inputs(self):
        # Look an the UTXO's that we are spending. Do we have them? Do the
        # hashes match, and what values are we getting?
        # Important: parse incoming UTXO to build total input value
        missing = 0
        total_in = 0
        witness_inputs_to_verify = []
        prevouts = set()

        for i, txi in self.input_iter():
            gc.collect()
            # Reject repeated spends before review/signing, regardless of
            # ownership or amount. Otherwise post-sign recording can persist
            # the first claimed amount before a conflicting duplicate fails.
            prevout = (txi.prevout.hash, txi.prevout.n)
            if prevout in prevouts:
                raise FatalPSBTIssue('Duplicate input #%d' % i)
            prevouts.add(prevout)
            inp = self.inputs[i]
            if inp.fully_signed:
                self.presigned_inputs.add(i)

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

            if inp.witness_utxo and not inp.utxo:
                # A false amount for an input we prove we sign makes our
                # signature invalid, and the history cache catches changed
                # amounts across attempts. Derivation proves the PSBT's
                # ownership metadata before that argument is applied.
                if inp.num_our_keys and inp.required_key:
                    witness_inputs_to_verify.append(i)
                else:
                    self.fee_is_verified = False

            gc.collect()

            del utxo

        del prevouts
        if witness_inputs_to_verify:
            import stash
            with stash.SensitiveValues() as sv:
                for i in witness_inputs_to_verify:
                    self.inputs[i].get_signing_node(sv, self.my_xfp, i)

        # Check known amounts without recording unapproved PSBT data.
        for i, txi in self.input_iter():
            inp = self.inputs[i]
            if inp.is_segwit:
                history.verify_amount(txi.prevout, inp.amount, i)
                gc.collect()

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
        no_keys = set(n for n, inp in enumerate(self.inputs)
                      if inp.required_key is None and not inp.fully_signed)

        gc.collect()

        if no_keys:
            # This is seen when you re-sign same signed file by accident (multisig)
            # - case of len(no_keys)==num_inputs is handled by consider_keys
            self.warnings.append(
                ('Already Signed',
                 'Passport has already signed this transaction. Other signatures are still required.'))

            gc.collect()

        if self.presigned_inputs:
            # this isn't really even an issue for some complex usage cases
            self.warnings.append(('Partially Signed Already',
                                  'Some input(s) provided were already signed by other parties: ' +
                                  seq_to_str(self.presigned_inputs)))
            gc.collect()

    def consider_timelocks(self):
        # Warn about timelocks that delay when the transaction can confirm.
        from psbt_display import timelock_warnings
        sequences = [txi.nSequence for _, txi in self.input_iter()]
        self.warnings.extend(timelock_warnings(self.txn_version, self.lock_time, sequences))

    def calculate_fee(self):
        # what miner's reward is included in txn?
        if self.total_value_in is None:
            # print('Very odd that a txn has no total_value_in!  psbt={}'.format(self))
            return None

        return self.total_value_in - self.total_value_out

    def consider_keys(self):
        # check we possess the right keys for the inputs
        cnt = sum(1 for i in self.inputs if i.num_our_keys)
        if cnt:
            return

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
        msg = ', '.join(xfp2str(i) for i in others)

        raise FatalPSBTIssue('None of the keys involved in this transaction '
                             'belong to this Passport (need %s, found %s).'
                             % (msg, xfp2str(self.my_xfp)))

    @classmethod
    def read_psbt(cls, fd):
        # read in a PSBT file. Captures fd and keeps it open.
        hdr = fd.read(5)
        if hdr != _MAGIC:
            raise ValueError("bad hdr")

        gc.collect()

        rv = cls()

        gc.collect()

        # read main body (globals)
        rv.parse(fd)

        gc.collect()

        effective_version = rv.psbt_version or 0
        if effective_version == 0:
            assert rv.txn, 'missing reqd section'
            assert (rv.txn_version is None and rv.fallback_locktime is None and
                    rv.num_inputs is None and rv.num_outputs is None and
                    rv.tx_modifiable is None), 'PSBTv2 global field in PSBTv0'
            assert not rv.sp_ecdh_shares and not rv.sp_dleq_proofs, \
                'BIP375 global field in PSBTv0'
            # learn about the bitcoin transaction we are signing.
            rv.parse_txn()
        else:
            assert rv.txn is None, 'PSBTv2 contains unsigned transaction'
            assert rv.txn_version is not None, 'missing PSBTv2 transaction version'
            assert rv.num_inputs is not None, 'missing PSBTv2 input count'
            assert rv.num_outputs is not None, 'missing PSBTv2 output count'
            rv.had_witness = False

        gc.collect()

        rv.inputs = [psbtInputProxy(fd, idx) for idx in range(rv.num_inputs)]
        gc.collect()
        rv.outputs = [psbtOutputProxy(fd, idx) for idx in range(rv.num_outputs)]
        gc.collect()

        for psbt_input in rv.inputs:
            psbt_input.validate_version(effective_version)
        for psbt_output in rv.outputs:
            psbt_output.validate_version(effective_version)

        rv.validate_bip375_structure()

        if effective_version == 2:
            rv.lock_time = rv.determine_v2_lock_time()

        return rv

    def determine_v2_lock_time(self):
        constrained = [item for item in self.inputs
                       if item.required_time_locktime is not None or
                       item.required_height_locktime is not None]
        if not constrained:
            return self.fallback_locktime or 0

        use_height = all(
            item.required_height_locktime is not None for item in constrained)
        use_time = all(
            item.required_time_locktime is not None for item in constrained)
        if use_height:
            return max(item.required_height_locktime for item in constrained)
        if use_time:
            return max(item.required_time_locktime for item in constrained)
        raise FatalPSBTIssue('PSBTv2 inputs require incompatible lock times')

    def serialize(self, out_fd, upgrade_txn=False):
        # Ouput into a file.

        def wr(*a):
            self.write(out_fd, *a)

        out_fd.write(_MAGIC)

        if self.psbt_version == 2:
            wr(PSBT_GLOBAL_TX_VERSION, pack('<i', self.txn_version))
            if self.fallback_locktime is not None:
                wr(PSBT_GLOBAL_FALLBACK_LOCKTIME,
                   pack('<I', self.fallback_locktime))
            wr(PSBT_GLOBAL_INPUT_COUNT, ser_compact_size(self.num_inputs))
            wr(PSBT_GLOBAL_OUTPUT_COUNT, ser_compact_size(self.num_outputs))
            if self.tx_modifiable is not None:
                wr(PSBT_GLOBAL_TX_MODIFIABLE, bytes([self.tx_modifiable]))
            for scan_key in self.sp_ecdh_shares:
                wr(PSBT_GLOBAL_SP_ECDH_SHARE,
                   self.sp_ecdh_shares[scan_key], scan_key)
            for scan_key in self.sp_dleq_proofs:
                wr(PSBT_GLOBAL_SP_DLEQ,
                   self.sp_dleq_proofs[scan_key], scan_key)
        elif upgrade_txn and self.is_complete():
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

        for idx, inp in enumerate(self.inputs):
            inp.serialize(out_fd, idx)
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
        for out_idx, txo in self.output_iter():
            rv.update(txo.serialize())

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
            for out_idx, txo in self.output_iter():
                ho.update(txo.serialize())

            self.hashOutputs = trezorcrypto.sha256(ho.digest()).digest()

            del ho, txo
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
                                 ext_flag=0):
        # Implement BIP 341 hashing algo for signature of segwit programs.
        # see <https://github.com/bitcoin/bips/blob/master/bip-0341.mediawiki#signature-validation-rules>

        fd = self.fd
        old_pos = fd.tell()

        # Both documented ALL modes are supported: the type goes into the message as
        # its leading hash_type byte below, and taproot_sign_key() appends it to the
        # signature for anything but SIGHASH_DEFAULT (BIP-341)
        assert sighash_type in VALID_SIGHASHES, 'Unsupported sighash type for taproot input'
        assert ext_flag == 0, 'Taproot script-path signing is not supported'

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
            for out_idx, txo in self.output_iter():
                outputs.update(txo.serialize())

            self.tap_hashOutputs = outputs.digest()

            del outputs, txo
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

        fd.seek(old_pos)
        return tagged_hash('TapSighash', bytes([0]) + data)

    def is_complete(self):
        # Are all the inputs (now) signed?
        if self.silent_payment_shares_only:
            return False

        # some might have been given as signed
        signed = len(self.presigned_inputs)

        # plus we added some signatures
        for inp in self.inputs:
            if inp.is_multisig:
                # but we can't combine/finalize multisig stuff, so will never't be 'final'
                return False

            if inp.added_sig or inp.tap_key_sig:
                signed += 1

        return signed == self.num_inputs

    def finalize(self, fd):
        # Stream out the finalized transaction, with signatures applied
        # - assumption is it's complete already.
        # - returns the TXID of resulting transaction
        # - but in segwit case, needs to re-read to calculate it
        # - fd must be read/write and seekable to support txid calc

        fd.write(pack('<i', self.txn_version))           # nVersion

        # does this txn require witness data to be included?
        # - yes, if we did a segwit signature on any input
        needs_witness = any(i.is_segwit for i in self.inputs if i)

        if needs_witness:
            # zero marker, and flags=0x01
            fd.write(b'\x00\x01')

        body_start = fd.tell()

        # inputs
        fd.write(ser_compact_size(self.num_inputs))
        for in_idx, txi in self.input_iter():
            inp = self.inputs[in_idx]

            if inp.is_segwit:

                if inp.is_p2sh:
                    # multisig (p2sh) segwit still requires the script here.
                    txi.scriptSig = ser_string(inp.scriptSig)
                else:
                    # major win for segwit (p2pkh): no redeem script bloat anymore
                    txi.scriptSig = b''

                # Actual signature will be in witness data area

            elif inp.added_sig:
                # insert the new signature(s)
                assert not inp.is_multisig, 'Multisig PSBT combine not supported'

                pubkey, der_sig = inp.added_sig

                s = b''
                s += ser_push_data(der_sig)
                s += ser_push_data(pubkey)

                txi.scriptSig = s

            fd.write(txi.serialize())

        # outputs
        fd.write(ser_compact_size(self.num_outputs))
        for out_idx, txo in self.output_iter():
            fd.write(txo.serialize())

            # print('self.outputs[{}].is_change: {}  self.outputs[{}].witness_script: {}'.format(
            #     out_idx, self.outputs[out_idx].is_change, out_idx, self.outputs[out_idx].witness_script))

            # capture change output amounts (if segwit)
            if self.outputs[out_idx].is_change and self.outputs[out_idx].witness_script:
                history.add_segwit_utxos(out_idx, txo.nValue)

        body_end = fd.tell()

        if needs_witness:
            # witness values
            # - preserve any given ones, add ours
            for in_idx, wit in self.input_witness_iter():
                inp = self.inputs[in_idx]

                if inp.is_segwit and (inp.added_sig or inp.tap_key_sig):
                    # put in new sig: wit is a CTxInWitness
                    assert not wit.scriptWitness.stack, 'replacing non-empty?'
                    assert not inp.is_multisig, 'Multisig PSBT combine not supported'

                    if inp.added_sig:
                        pubkey, der_sig = inp.added_sig
                        assert pubkey[0] in {0x02, 0x03} and len(pubkey) == 33, "bad v0 pubkey"
                        wit.scriptWitness.stack = [der_sig, pubkey]
                    else:
                        wit.scriptWitness.stack = [inp.tap_key_sig]

                fd.write(wit.serialize())

        # locktime
        fd.write(pack('<I', self.lock_time))

        # calc transaction ID
        if not needs_witness:
            # easy w/o witness data
            txid = trezorcrypto.sha256(fd.checksum.digest()).digest()
        else:
            # legacy cost here for segwit: re-read what we just wrote
            txid = calc_txid(fd, (0, fd.tell()), (body_start, body_end - body_start))

        # print('Calling add_segwit_utxos_finalize for txid:\n  {}'.format(txid))
        history.add_segwit_utxos_finalize(txid)

        return B2A(bytes(reversed(txid)))


# EOF
