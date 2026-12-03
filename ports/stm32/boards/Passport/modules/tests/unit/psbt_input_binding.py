# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# An input's redeem and witness scripts must be the ones its UTXO pays. Otherwise a
# PSBT could describe someone else's input with Passport's keys, and its amount,
# which nothing then checks, would pass as verified. Nor does Passport's signature
# verify a multisig input's amount when the other signers can spend it without it.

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
    PSBT_IN_REDEEM_SCRIPT,
    PSBT_IN_WITNESS_SCRIPT,
    PSBT_IN_WITNESS_UTXO,
)
from serializations import CTxOut, hash160, ser_compact_size


MY_XFP = 0x12345678
OTHER_XFP = 0x0badf00d
OWNED_PUBKEY = b'\x02' + (b'\x55' * 32)
OTHER_PUBKEY = b'\x03' + (b'\x66' * 32)
THIRD_XFP = 0x0c0ffee0
THIRD_PUBKEY = b'\x02' + (b'\x77' * 32)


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


class MockPrevout:
    hash = 1
    n = 0


class MockTxIn:
    prevout = MockPrevout()


def make_input(script_pubkey, redeem_script=None, witness_script=None, keys=None):
    # keys: pubkey => fingerprint, each at path m/0
    utxo = CTxOut(5000, script_pubkey)
    data = psbt_field(PSBT_IN_WITNESS_UTXO, utxo.serialize())
    if redeem_script:
        data += psbt_field(PSBT_IN_REDEEM_SCRIPT, redeem_script)
    if witness_script:
        data += psbt_field(PSBT_IN_WITNESS_SCRIPT, witness_script)
    for pubkey, xfp in (keys or {OWNED_PUBKEY: MY_XFP}).items():
        data += psbt_field(PSBT_IN_BIP32_DERIVATION, pack('<II', xfp, 0), pubkey)
    inp = psbtInputProxy(BytesIO(data + b'\x00'), 0)
    inp.validate(0, MockTxIn(), MY_XFP)
    return inp, utxo


class MockMultisig:
    # Matching the wallet isn't what is tested here.
    def __init__(self, m=1, n=1):
        self.M, self.N = m, n

    def assert_matching(self, _m, _n, _xfp_paths):
        pass

    def validate_script(self, _script, subpaths):
        pass


class MockPSBT:
    def __init__(self, inp, multisig=None):
        self.inputs = [inp]
        self.my_xfp = MY_XFP
        self.fee_is_verified = True
        self.presigned_inputs = set()
        self.num_inputs = 1
        self.warnings = []
        self.active_multisig = multisig or MockMultisig()
        self.active_policy = None
        self.xpubs = {}

    def input_iter(self):
        yield 0, MockTxIn()


def signing_key(inp, utxo):
    inp.determine_my_signing_key(0, utxo, MY_XFP, MockPSBT(inp))
    return inp.required_key


def refused(inp, utxo):
    try:
        signing_key(inp, utxo)
    except FatalPSBTIssue as exc:
        assert str(exc) == "Input #0: its scripts don't match its UTXO", exc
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


# An input that is Passport's has its amount verified by proving the key.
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


original_verify_amount = history.verify_amount
original_sensitive_values = stash.SensitiveValues
original_blank_object = stash.blank_object
history.verify_amount = lambda _prevout, _amount, _idx: None
stash.SensitiveValues = MockSensitiveValues
stash.blank_object = lambda _node: None
try:
    psbt = MockPSBT(make_input(p2sh(owned_rs), redeem_script=owned_rs)[0])
    psbtObject.consider_inputs(psbt)
    assert psbt.fee_is_verified

    # The redeem script pays someone else's key: the amount isn't verified.
    psbt = MockPSBT(make_input(p2sh(other_rs), redeem_script=other_rs)[0])
    psbtObject.consider_inputs(psbt)
    assert not psbt.fee_is_verified

    # A multisig input's amount is verified only if the other signers can't spend
    # it without Passport: in a 2-of-3, the other two can.
    common.settings = NoPolicies()
    pair = multisig_script(2, [OWNED_PUBKEY, OTHER_PUBKEY])
    inp = make_input(p2wsh(pair), witness_script=pair,
                     keys={OWNED_PUBKEY: MY_XFP, OTHER_PUBKEY: OTHER_XFP})[0]
    psbt = MockPSBT(inp, MockMultisig(2, 2))
    psbtObject.consider_inputs(psbt)
    assert psbt.fee_is_verified

    trio = multisig_script(2, [OWNED_PUBKEY, OTHER_PUBKEY, THIRD_PUBKEY])
    inp = make_input(p2wsh(trio), witness_script=trio,
                     keys={OWNED_PUBKEY: MY_XFP, OTHER_PUBKEY: OTHER_XFP,
                           THIRD_PUBKEY: THIRD_XFP})[0]
    psbt = MockPSBT(inp, MockMultisig(2, 3))
    psbtObject.consider_inputs(psbt)
    assert not psbt.fee_is_verified
finally:
    history.verify_amount = original_verify_amount
    stash.SensitiveValues = original_sensitive_values
    stash.blank_object = original_blank_object
    common.settings = original_settings

return_value.write(b'OK')
