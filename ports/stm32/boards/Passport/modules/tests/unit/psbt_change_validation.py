# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Regression tests for PSBT change classification edge-cases.

from exceptions import (FraudulentChangeOutput, CHANGE_ADDRESS_NOT_OURS,
                        CHANGE_MULTISIG_SETUP_MISMATCH, CHANGE_WRONG_ACCOUNT_TYPE)
from multisig_wallet import MultisigWallet
from public_constants import AF_P2SH
from psbt import psbtObject, psbtOutputProxy
from serializations import CTxOut, hash160
from taproot import output_script
from ubinascii import unhexlify
from utils import swab32
import common
import trezorcrypto


MY_XFP = 0x12345678
PURPOSE_44 = 0x80000000 | 44
PURPOSE_49 = 0x80000000 | 49
PURPOSE_48 = 0x80000000 | 48
PURPOSE_84 = 0x80000000 | 84
PURPOSE_86 = 0x80000000 | 86
COIN_0 = 0x80000000
ACCOUNT_0 = 0x80000000
PUBKEY = b'\x02' + (b'\x11' * 32)
TAP_PUBKEY = b'\x33' * 32
PUBKEY_HASH = hash160(PUBKEY)
MULTISIG_SCRIPT = b'\x51\x21' + PUBKEY + b'\x51\xae'
MULTISIG_SCRIPT_HASH = trezorcrypto.sha256(MULTISIG_SCRIPT).digest()
P2PK_SCRIPT = b'\x21' + PUBKEY + b'\xac'
REDEEM_SCRIPT = b'\x00\x14' + PUBKEY_HASH
GOOD_P2SH = b'\xa9\x14' + hash160(REDEEM_SCRIPT) + b'\x87'
BAD_P2SH = b'\xa9\x14' + (b'\x22' * 20) + b'\x87'
NATIVE_P2WPKH = b'\x00\x14' + PUBKEY_HASH
P2PKH = b'\x76\xa9\x14' + PUBKEY_HASH + b'\x88\xac'
LEGACY_P2SH = b'\xa9\x14' + hash160(MULTISIG_SCRIPT) + b'\x87'
P2WSH_REDEEM_SCRIPT = b'\x00\x20' + MULTISIG_SCRIPT_HASH
NESTED_P2WSH = b'\xa9\x14' + hash160(P2WSH_REDEEM_SCRIPT) + b'\x87'
NATIVE_P2WSH = b'\x00\x20' + MULTISIG_SCRIPT_HASH
TAPROOT_SCRIPT = output_script(TAP_PUBKEY, None)
BIP44_SUBPATH = [MY_XFP, PURPOSE_44, COIN_0, ACCOUNT_0, 1, 7]
BIP49_SUBPATH = [MY_XFP, PURPOSE_49, COIN_0, ACCOUNT_0, 1, 7]
BIP48_SUBPATH = [MY_XFP, PURPOSE_48, COIN_0, ACCOUNT_0, 0x80000000 | 2, 1, 7]
BIP84_INPUT_SUBPATH = [MY_XFP, PURPOSE_84, COIN_0, ACCOUNT_0, 0, 3]
BIP84_CHANGE_SUBPATH = [MY_XFP, PURPOSE_84, COIN_0, ACCOUNT_0, 1, 7]
BIP86_INPUT_SUBPATH = [MY_XFP, PURPOSE_86, COIN_0, ACCOUNT_0, 0, 9]
BIP86_CHANGE_SUBPATH = [MY_XFP, PURPOSE_86, COIN_0, ACCOUNT_0, 1, 8]
BIP84_SHORT_SUBPATH = [MY_XFP, PURPOSE_84]
BIP_UNKNOWN_SUBPATH = [MY_XFP, 0x80000000 | 123, COIN_0, ACCOUNT_0, 1, 7]
# Someone else's keys, at another fingerprint. The x-only key is 2G's.
OTHER_XFP = 0x0badf00d
OTHER_TAP_PUBKEY = unhexlify('c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5')
OTHER_PUBKEY = b'\x02' + OTHER_TAP_PUBKEY
OTHER_BIP84_SUBPATH = [OTHER_XFP, PURPOSE_84, COIN_0, ACCOUNT_0, 1, 7]
OTHER_BIP86_SUBPATH = [OTHER_XFP, PURPOSE_86, COIN_0, ACCOUNT_0, 1, 8]


class Settings:
    # Only the network, which decides the coin type change must have: Mainnet unless set.
    chain = 'BTC'

    def get(self, key, default=None):
        return self.chain if key == 'chain' else default


original_settings = common.settings
settings = common.settings = Settings()


class MockOutput:
    validate = psbtOutputProxy.validate
    other_chain_path = psbtOutputProxy.other_chain_path

    def __init__(self, script_pubkey, subpaths=None, tap_subpaths=None, redeem_script=None,
                 witness_script=None):
        self.subpaths = subpaths
        self.tap_subpaths = tap_subpaths
        self.redeem_script = redeem_script
        self.witness_script = witness_script
        self.is_change = False
        self.change_key = None
        self._txo = CTxOut(0, script_pubkey)

    def parse_subpaths(self, my_xfp):
        assert my_xfp == MY_XFP
        return 1

    def get(self, value):
        return value


def must_fail(script_pubkey, expected_message):
    try:
        MockOutput(script_pubkey,
                   subpaths={PUBKEY: BIP49_SUBPATH},
                   redeem_script=REDEEM_SCRIPT).validate(0, CTxOut(0, script_pubkey), MY_XFP, None)
    except FraudulentChangeOutput as exc:
        assert exc.args[0] == expected_message
        return

    raise RuntimeError('expected FraudulentChangeOutput')


def validate_must_fail(output, expected_message, active_multisig=None):
    try:
        output.validate(0, output._txo, MY_XFP, active_multisig)
    except FraudulentChangeOutput as exc:
        assert exc.args[0] == expected_message
        return

    raise RuntimeError('expected FraudulentChangeOutput')


class MockInput:
    def __init__(self, subpaths=None, tap_subpaths=None, required_key=None):
        self.subpaths = subpaths or {}
        self.tap_subpaths = tap_subpaths or {}
        self.required_key = required_key
        self.fully_signed = False


class MockPsbt:
    consider_dangerous_change = psbtObject.consider_dangerous_change

    def __init__(self, inputs, outputs):
        self.inputs = inputs
        self.outputs = outputs
        self.warnings = []
        self.active_policy = None


class OneOfOneMultisig:
    scans_change = MultisigWallet.scans_change
    xpubs = [(MY_XFP, "m/48'/0'/0'/2'", None)]
    addr_fmt = AF_P2SH

    def validate_script(self, script, subpaths, same_suffix=False):
        assert script == MULTISIG_SCRIPT
        assert subpaths == {PUBKEY: BIP48_SUBPATH}
        # Change keeps every cosigner on our key's suffix (SFT-8765).
        assert same_suffix
        return BIP48_SUBPATH[-2:]


class MismatchedMultisig:
    def validate_script(self, script, subpaths, same_suffix=False):
        raise ValueError('wrong M/N')


def assert_no_change_warning(inputs, outputs):
    mock_psbt = MockPsbt(inputs, outputs)
    mock_psbt.consider_dangerous_change(MY_XFP)
    assert mock_psbt.warnings == []


segwit_inputs = [MockInput(subpaths={PUBKEY: BIP84_INPUT_SUBPATH}, required_key=PUBKEY)]
taproot_inputs = [MockInput(tap_subpaths={TAP_PUBKEY: (BIP86_INPUT_SUBPATH, [])},
                            required_key=TAP_PUBKEY)]
mixed_inputs = segwit_inputs + taproot_inputs


valid = MockOutput(GOOD_P2SH,
                   subpaths={PUBKEY: BIP49_SUBPATH},
                   redeem_script=REDEEM_SCRIPT)
valid.validate(0, CTxOut(0, GOOD_P2SH), MY_XFP, None)
assert valid.is_change is True

must_fail(BAD_P2SH, CHANGE_ADDRESS_NOT_OURS)
must_fail(NATIVE_P2WPKH, CHANGE_WRONG_ACCOUNT_TYPE)

# Raw P2PK outputs and unknown derivations remain visible rather than being
# treated as change or aborting a signing operation.
raw_p2pk = MockOutput(P2PK_SCRIPT, subpaths={PUBKEY: BIP84_CHANGE_SUBPATH})
raw_p2pk.validate(0, raw_p2pk._txo, MY_XFP, None)
assert raw_p2pk.is_change is False

# Taproot metadata is only valid for a BIP86-derived P2TR output.
validate_must_fail(MockOutput(TAPROOT_SCRIPT,
                              tap_subpaths={TAP_PUBKEY: (BIP84_CHANGE_SUBPATH, [])}),
                   CHANGE_WRONG_ACCOUNT_TYPE)

# A single-sig path without a recognized full account derivation is not safe to
# classify as change, but should not prevent signing.
for path in (BIP84_SHORT_SUBPATH, BIP_UNKNOWN_SUBPATH):
    unsupported_path = MockOutput(NATIVE_P2WPKH, subpaths={PUBKEY: path})
    unsupported_path.validate(0, unsupported_path._txo, MY_XFP, None)
    assert unsupported_path.is_change is False


# BIP48 1-of-1 script wallets have one of our derivation entries, but still
# require registered-wallet script validation rather than the single-sig path.
for script_pubkey, redeem_script, witness_script in (
        (LEGACY_P2SH, MULTISIG_SCRIPT, None),
        (NESTED_P2WSH, P2WSH_REDEEM_SCRIPT, MULTISIG_SCRIPT),
        (NATIVE_P2WSH, None, MULTISIG_SCRIPT)):
    one_of_one_change = MockOutput(script_pubkey,
                                   subpaths={PUBKEY: BIP48_SUBPATH},
                                   redeem_script=redeem_script,
                                   witness_script=witness_script)
    one_of_one_change.validate(0, one_of_one_change._txo, MY_XFP, OneOfOneMultisig())
    assert one_of_one_change.is_change is True


# A script-wallet path must not use the single-sig nested-P2WPKH branch.
# Reject it as fraud rather than hashing the absent single-sig public key.
for purpose in (45, 48):
    script_wallet_path = list(BIP48_SUBPATH)
    script_wallet_path[1] = 0x80000000 | purpose
    validate_must_fail(MockOutput(GOOD_P2SH,
                                  subpaths={PUBKEY: script_wallet_path},
                                  redeem_script=REDEEM_SCRIPT),
                       CHANGE_WRONG_ACCOUNT_TYPE,
                       active_multisig=OneOfOneMultisig())


validate_must_fail(MockOutput(LEGACY_P2SH,
                              subpaths={PUBKEY: BIP48_SUBPATH},
                              redeem_script=MULTISIG_SCRIPT),
                   CHANGE_MULTISIG_SETUP_MISMATCH,
                   active_multisig=MismatchedMultisig())


# During a registered multisig spend, an output to one of this seed's single-sig
# keys leaves the quorum: it's shown as a payment, never as change (SFT-8863).
# The same outputs are change when no multisig is active.
class RegisteredMultisig:
    def validate_script(self, script, subpaths, same_suffix=False):
        raise AssertionError('a single-key output is not a multisig script')


for script_pubkey, subpaths, tap_subpaths, redeem_script in (
        (NATIVE_P2WPKH, {PUBKEY: BIP84_CHANGE_SUBPATH}, None, None),
        (GOOD_P2SH, {PUBKEY: BIP49_SUBPATH}, None, REDEEM_SCRIPT),
        (P2PKH, {PUBKEY: BIP44_SUBPATH}, None, None),
        (TAPROOT_SCRIPT, None, {TAP_PUBKEY: (BIP86_CHANGE_SUBPATH, [])}, None)):
    for active_multisig, expect_change in ((None, True), (RegisteredMultisig(), False)):
        output = MockOutput(script_pubkey, subpaths=subpaths, tap_subpaths=tap_subpaths,
                            redeem_script=redeem_script)
        output.validate(0, output._txo, MY_XFP, active_multisig)
        assert output.is_change is expect_change, (script_pubkey, active_multisig)
        assert (output.change_key is not None) is expect_change


valid_mixed_segwit_change = MockOutput(NATIVE_P2WPKH, subpaths={PUBKEY: BIP84_CHANGE_SUBPATH})
valid_mixed_segwit_change.validate(0, CTxOut(0, NATIVE_P2WPKH), MY_XFP, None)
assert valid_mixed_segwit_change.is_change is True
for inputs in (segwit_inputs, taproot_inputs, mixed_inputs):
    assert_no_change_warning(inputs, [valid_mixed_segwit_change])

valid_mixed_taproot_change = MockOutput(TAPROOT_SCRIPT,
                                        tap_subpaths={TAP_PUBKEY: (BIP86_CHANGE_SUBPATH, [])})
valid_mixed_taproot_change.validate(0, CTxOut(0, TAPROOT_SCRIPT), MY_XFP, None)
assert valid_mixed_taproot_change.is_change is True
for inputs in (segwit_inputs, taproot_inputs, mixed_inputs):
    assert_no_change_warning(inputs, [valid_mixed_taproot_change])

wrong_tap_metadata_for_segwit = MockOutput(NATIVE_P2WPKH,
                                           tap_subpaths={TAP_PUBKEY: (BIP86_CHANGE_SUBPATH, [])})
validate_must_fail(wrong_tap_metadata_for_segwit,
                   CHANGE_WRONG_ACCOUNT_TYPE)

wrong_segwit_metadata_for_taproot = MockOutput(TAPROOT_SCRIPT, subpaths={PUBKEY: BIP84_CHANGE_SUBPATH})
validate_must_fail(wrong_segwit_metadata_for_taproot,
                   CHANGE_WRONG_ACCOUNT_TYPE)

# Change records the key it matched to the output script, for the change check to
# derive. Multisig change is checked through its script instead.
assert valid_mixed_segwit_change.change_key == PUBKEY
assert valid_mixed_taproot_change.change_key == TAP_PUBKEY
assert one_of_one_change.change_key is None

# Only the derivation map for the output's script can make it change (SFT-8764).
#
# The decoy: a P2TR output paying someone else's Taproot key, beside one of our BIP32
# entries, which the change check would derive instead.
validate_must_fail(MockOutput(output_script(OTHER_TAP_PUBKEY, None),
                              subpaths={PUBKEY: BIP84_CHANGE_SUBPATH, OTHER_PUBKEY: OTHER_BIP84_SUBPATH},
                              tap_subpaths={OTHER_TAP_PUBKEY: (OTHER_BIP86_SUBPATH, [])}),
                   CHANGE_WRONG_ACCOUNT_TYPE)

# The burn: an output paying the hash of our x-only key, which only a Taproot entry
# with that script's change path describes. No key can spend it, whether the hash is
# paid as P2WPKH, as P2WPKH nested in P2SH, or as P2PKH.
TAP_PUBKEY_HASH = hash160(TAP_PUBKEY)
TAP_REDEEM_SCRIPT = b'\x00\x14' + TAP_PUBKEY_HASH
for script_pubkey, path, redeem_script in (
        (b'\x00\x14' + TAP_PUBKEY_HASH, BIP84_CHANGE_SUBPATH, None),
        (b'\xa9\x14' + hash160(TAP_REDEEM_SCRIPT) + b'\x87', BIP49_SUBPATH, TAP_REDEEM_SCRIPT),
        (b'\x76\xa9\x14' + TAP_PUBKEY_HASH + b'\x88\xac', BIP44_SUBPATH, None)):
    validate_must_fail(MockOutput(script_pubkey, tap_subpaths={TAP_PUBKEY: (path, [])},
                                  redeem_script=redeem_script),
                       CHANGE_WRONG_ACCOUNT_TYPE)

# The reverse: a P2WPKH output paying someone else's key, with our key in the Taproot map.
validate_must_fail(MockOutput(b'\x00\x14' + hash160(OTHER_PUBKEY),
                              subpaths={OTHER_PUBKEY: OTHER_BIP84_SUBPATH},
                              tap_subpaths={TAP_PUBKEY: (BIP86_CHANGE_SUBPATH, [])}),
                   CHANGE_WRONG_ACCOUNT_TYPE)

# Someone else's single key never makes change: the output shows as a payment.
for script_pubkey, subpaths, tap_subpaths in (
        (b'\x00\x14' + hash160(OTHER_PUBKEY), {OTHER_PUBKEY: OTHER_BIP84_SUBPATH}, None),
        (output_script(OTHER_TAP_PUBKEY, None), {OTHER_PUBKEY: OTHER_BIP84_SUBPATH},
         {OTHER_TAP_PUBKEY: (OTHER_BIP86_SUBPATH, [])})):
    payment = MockOutput(script_pubkey, subpaths=subpaths, tap_subpaths=tap_subpaths)
    payment.validate(0, payment._txo, MY_XFP, None)
    assert payment.is_change is False and payment.change_key is None


# A path is ours in either byte order of the fingerprint, so the change check
# treats both alike, on inputs and on change (SFT-8807).
def change_warnings(input_xfp, change_xfp, change_index):
    inputs = [MockInput(subpaths={PUBKEY: [input_xfp] + BIP84_INPUT_SUBPATH[1:]},
                        required_key=PUBKEY)]
    change = MockOutput(NATIVE_P2WPKH,
                        subpaths={PUBKEY: [change_xfp] + BIP84_CHANGE_SUBPATH[1:-1] + [change_index]})
    change.validate(0, change._txo, MY_XFP, None)
    assert change.is_change is True
    mock_psbt = MockPsbt(inputs, [change])
    mock_psbt.consider_dangerous_change(MY_XFP)
    return [title for title, _ in mock_psbt.warnings]


for input_xfp in (MY_XFP, swab32(MY_XFP)):
    for change_xfp in (MY_XFP, swab32(MY_XFP)):
        assert change_warnings(input_xfp, change_xfp, 7) == []
        # The inputs' largest index is 3, so 1000 is beyond the gap.
        assert change_warnings(input_xfp, change_xfp, 1000) == ['Suspicious Change Outputs']


# Change is compared with our inputs of its own path length, so inputs at several
# lengths still get it checked (SFT-8868).
def mixed_depth_warnings(other_input_path, change):
    inputs = [MockInput(subpaths={PUBKEY: BIP84_INPUT_SUBPATH}, required_key=PUBKEY),
              MockInput(subpaths={PUBKEY: other_input_path}, required_key=PUBKEY)]
    mock_psbt = MockPsbt(inputs, [change])
    mock_psbt.consider_dangerous_change(MY_XFP)
    return [title for title, _ in mock_psbt.warnings]


def single_sig_change(subpath):
    change = MockOutput(NATIVE_P2WPKH, subpaths={PUBKEY: subpath})
    change.validate(0, change._txo, MY_XFP, None)
    assert change.is_change is True
    return change


# A single-sig and a multisig input, with the multisig's change.
assert mixed_depth_warnings(BIP48_SUBPATH[:-2] + [0, 3], one_of_one_change) == []

# An input one level below a receive address, which anyone with the account xpub can
# fund. Change is still held to the other input's gap, and deeper than any input is flagged.
BELOW_RECEIVE_SUBPATH = BIP84_INPUT_SUBPATH + [1]
assert mixed_depth_warnings(BELOW_RECEIVE_SUBPATH, single_sig_change(BIP84_CHANGE_SUBPATH)) == []
for subpath in (BIP84_CHANGE_SUBPATH[:-1] + [1000], BIP84_CHANGE_SUBPATH + [0, 7]):
    assert mixed_depth_warnings(BELOW_RECEIVE_SUBPATH, single_sig_change(subpath)) == \
        ['Suspicious Change Outputs'], subpath

# Change on the other network's coin type is refused, in each direction.
COIN_1 = 0x80000000 | 1
settings.chain = 'TBTC'
single_sig_change([MY_XFP, PURPOSE_84, COIN_1, ACCOUNT_0, 1, 7])
for network, coin, name in (('TBTC', COIN_0, 'Testnet'), ('BTC', COIN_1, 'Mainnet')):
    settings.chain = network
    validate_must_fail(MockOutput(NATIVE_P2WPKH, subpaths={PUBKEY: [MY_XFP, PURPOSE_84, coin, ACCOUNT_0, 1, 7]}),
                       "Output #0 is on another network: key path m/84'/%d'/0'/1/7 is not for %s." % (
                           coin & 0x7fffffff, name))

common.settings = original_settings
return_value.write(b'OK')
