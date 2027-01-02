# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Test PSBT input-value validation and fee review rendering.

from uio import BytesIO
from ustruct import pack

import history
import stash
from exceptions import FatalPSBTIssue
from flows.sign_psbt_common_flow import SignPsbtCommonFlow
from psbt import psbtInputProxy, psbtObject
from public_constants import (
    MAX_MONEY,
    PSBT_IN_BIP32_DERIVATION,
    PSBT_IN_NON_WITNESS_UTXO,
    PSBT_IN_WITNESS_UTXO,
)
from serializations import CTxOut, hash160, ser_compact_size
from styles.colors import HIGHLIGHT_TEXT_HEX, TEXT_GREY_HEX
from utils import recolor


P2WPKH_SCRIPT = b'\x00\x14' + (b'\x11' * 20)
MY_XFP = 0x12345678
OWNED_PUBKEY = b'\x02' + (b'\x55' * 32)
FORGED_PUBKEY = b'\x03' + (b'\x66' * 32)
TAPROOT_PUBKEY = b'\x77' * 32
DERIVED_PUBKEYS = {
    'm/0': OWNED_PUBKEY,
    'm/1': b'\x02' + TAPROOT_PUBKEY,
}


def psbt_field(key_type, value, key=b''):
    full_key = bytes([key_type]) + key
    return ser_compact_size(len(full_key)) + full_key + ser_compact_size(len(value)) + value


def previous_tx(txout):
    txin = (b'\x00' * 32) + pack('<I', 0) + b'\x00' + pack('<I', 0xffffffff)
    return pack('<i', 2) + b'\x01' + txin + b'\x01' + txout.serialize() + pack('<I', 0)


def make_input(witness_txout, non_witness_txout=None):
    data = b''
    if non_witness_txout:
        data += psbt_field(PSBT_IN_NON_WITNESS_UTXO, previous_tx(non_witness_txout))
    data += psbt_field(PSBT_IN_WITNESS_UTXO, witness_txout.serialize())
    return psbtInputProxy(BytesIO(data + b'\x00'), 0)


def make_owned_input(pubkey=OWNED_PUBKEY):
    txout = CTxOut(2000, b'\x00\x14' + hash160(pubkey))
    data = psbt_field(PSBT_IN_WITNESS_UTXO, txout.serialize())
    data += psbt_field(PSBT_IN_BIP32_DERIVATION, pack('<II', MY_XFP, 0), pubkey)
    return psbtInputProxy(BytesIO(data + b'\x00'), 0)


def assert_raises(exc_type, callback):
    try:
        callback()
    except exc_type:
        return
    raise AssertionError('Expected {}'.format(exc_type))


matching = CTxOut(1000, P2WPKH_SCRIPT)
matching_input = make_input(matching, matching)
loaded = matching_input.get_utxo(0)
assert loaded.nValue == matching.nValue
assert loaded.scriptPubKey == matching.scriptPubKey
assert matching_input.is_segwit

amount_mismatch = make_input(CTxOut(999, P2WPKH_SCRIPT), matching)
assert_raises(AssertionError, lambda: amount_mismatch.get_utxo(0))

script_mismatch = make_input(CTxOut(1000, b'\x00\x14' + (b'\x33' * 20)), matching)
assert_raises(AssertionError, lambda: script_mismatch.get_utxo(0))


class MockPrevout:
    hash = 1
    n = 0


class MockTxIn:
    prevout = MockPrevout()


class MockNode:
    def __init__(self, public_key=None):
        self._public_key = public_key

    def public_key(self):
        return self._public_key

    # Signing and the ownership proof derive each input's key from a cached parent.
    def clone(self):
        node = MockNode()
        derived_nodes.append(node)
        return node

    def derive(self, index):
        self._public_key = DERIVED_PUBKEYS['m/%d' % index]


class MockSensitiveValues:
    def __enter__(self):
        return self

    def __exit__(self, _exc_type, _exc, _traceback):
        pass

    @staticmethod
    def derive_path(path, register=True):
        if register:
            # Only a cached parent is left for SensitiveValues to wipe.
            assert path == 'm'
            return MockNode()
        # Every other node is wiped where it is used.
        node = MockNode(DERIVED_PUBKEYS[path])
        derived_nodes.append(node)
        return node


class MockSigningInput:
    policy_leaves = None


class MockInputPSBT:
    def __init__(self, psbt_input, my_xfp=0):
        self.inputs = [psbt_input]
        self.my_xfp = my_xfp
        self.active_multisig = None
        self.active_policy = None
        self.total_value_in = None
        self.fee_is_verified = True
        self.presigned_inputs = set()
        self.num_inputs = 1
        self.warnings = []

    def input_iter(self):
        yield 0, MockTxIn()


derived_nodes = []
wiped_nodes = []


def wiped(node):
    return any(node is w for w in wiped_nodes)


verified_amounts = []
# What the history says of each amount: None when nothing is recorded, else whether
# it was recorded from verified data.
history_says = None


def mock_verify_amount(_prevout, amount, idx):
    verified_amounts.append((amount, idx))
    return history_says


original_verify_amount = history.verify_amount
original_sensitive_values = stash.SensitiveValues
original_blank_object = stash.blank_object
history.verify_amount = mock_verify_amount
stash.SensitiveValues = MockSensitiveValues
stash.blank_object = wiped_nodes.append
try:
    external_input_psbt = MockInputPSBT(make_input(CTxOut(2000, P2WPKH_SCRIPT)))
    psbtObject.consider_inputs(external_input_psbt)
    assert not external_input_psbt.fee_is_verified

    # Passport's own SegWit v0 input, without its previous transaction: proving the
    # key doesn't prove the amount, which counts only if the history has it from
    # verified data.
    for history_says, fee_is_verified in ((None, False), (False, False), (True, True)):
        owned_input = make_owned_input()
        owned_input.validate(0, MockTxIn(), MY_XFP)
        owned_input_psbt = MockInputPSBT(owned_input, MY_XFP)
        psbtObject.consider_inputs(owned_input_psbt)
        assert owned_input_psbt.fee_is_verified == fee_is_verified
        assert owned_input.amount_proven == fee_is_verified
    assert owned_input.num_our_keys == 1
    assert owned_input.required_key == OWNED_PUBKEY
    # The key derived to prove ownership is wiped as soon as the proof is done.
    assert derived_nodes and all(wiped(n) for n in derived_nodes)

    forged_input = make_owned_input(FORGED_PUBKEY)
    forged_input.validate(0, MockTxIn(), MY_XFP)
    forged_input_psbt = MockInputPSBT(forged_input, MY_XFP)
    assert_raises(AssertionError, lambda: psbtObject.consider_inputs(forged_input_psbt))
    # A key that turns out not to match is wiped before the error is raised.
    assert all(wiped(n) for n in derived_nodes)

    # A node handed back for signing is left for the signer to wipe after use.
    derived_nodes.clear()
    wiped_nodes.clear()
    multisig_input = MockSigningInput()
    multisig_input.is_multisig = True
    multisig_input.required_key = {OWNED_PUBKEY}
    multisig_input.subpaths = {OWNED_PUBKEY: [MY_XFP, 0]}
    node, which_key = psbtInputProxy.get_signing_node(
        multisig_input, MockSensitiveValues(), MY_XFP, 0)
    assert node.public_key() == OWNED_PUBKEY
    assert which_key == OWNED_PUBKEY
    assert not wiped(node)
finally:
    history.verify_amount = original_verify_amount
    stash.SensitiveValues = original_sensitive_values
    stash.blank_object = original_blank_object

assert verified_amounts == [(2000, 0)] * 4

taproot_input = MockSigningInput()
taproot_input.is_multisig = False
taproot_input.required_key = TAPROOT_PUBKEY
taproot_input.subpaths = {}
taproot_input.tap_subpaths = {TAPROOT_PUBKEY: ([MY_XFP, 1], [])}
node, which_key = psbtInputProxy.get_signing_node(
    taproot_input, MockSensitiveValues(), MY_XFP, 0)
assert node.public_key()[1:] == TAPROOT_PUBKEY
assert which_key == TAPROOT_PUBKEY

missing_path_input = MockSigningInput()
missing_path_input.is_multisig = False
missing_path_input.required_key = OWNED_PUBKEY
missing_path_input.subpaths = {}
missing_path_input.tap_subpaths = {}
assert_raises(
    AssertionError,
    lambda: psbtInputProxy.get_signing_node(
        missing_path_input, MockSensitiveValues(), MY_XFP, 0),
)


class MockOutputProxy:
    is_change = False

    def validate(self, _idx, _txout, _xfp, _active_multisig, _active_policy):
        pass


class MockOutputPSBT:
    def __init__(self, fee_is_verified):
        self.outputs = [MockOutputProxy()]
        self.total_value_out = 1000
        self.total_value_in = 5000
        self.fee_is_verified = fee_is_verified
        self.self_send = False
        self.warnings = []
        self.my_xfp = 0
        self.active_multisig = None
        self.active_policy = None

    def output_iter(self, scripts=None):
        yield 0, CTxOut(self.total_value_out, P2WPKH_SCRIPT)

    def calculate_fee(self):
        return self.total_value_in - self.total_value_out

    def consider_dangerous_change(self, _xfp):
        pass


unverified_fee_psbt = MockOutputPSBT(external_input_psbt.fee_is_verified)
psbtObject.consider_outputs(unverified_fee_psbt)
assert unverified_fee_psbt.warnings[0][0] == 'Unverified Fee'
assert all(label not in {'Big Fee', 'Huge Fee'} for label, _text in unverified_fee_psbt.warnings)

verified_fee_psbt = MockOutputPSBT(owned_input_psbt.fee_is_verified)
psbtObject.consider_outputs(verified_fee_psbt)
assert verified_fee_psbt.warnings[0][0] == 'Huge Fee'


def fee_warnings(total_in, total_out, change=False, fee_is_verified=True):
    # The fee warnings for one output of total_out sats, as change or sent away.
    transaction = MockOutputPSBT(fee_is_verified)
    transaction.total_value_in = total_in
    transaction.total_value_out = total_out
    transaction.outputs[0].is_change = change
    psbtObject.consider_outputs(transaction)
    return [warning for warning in transaction.warnings if warning[0] in ('Big Fee', 'Huge Fee')]


# The fee's share of the amount sent plus the fee: 50 of 1050 sats is under 5%.
assert fee_warnings(1050, 1000) == []
assert fee_warnings(1060, 1000) == [('Big Fee', 'Fee is 5.7% of total amount.')]
assert fee_warnings(1500, 1000) == [('Big Fee', 'Fee is 33.3% of total amount.')]
assert fee_warnings(2001, 1000) == [('Huge Fee', 'Network fee is larger than the amount you are sending.')]
# A self-send's total is all of its outputs plus the fee.
assert fee_warnings(1050, 1000, change=True) == []
assert fee_warnings(3000, 1000, change=True) == [('Big Fee', 'Fee is 66.7% of total amount.')]

# The outputs can't add up to more than the inputs, whoever gave the input amounts. No fee
# at all is fine.
for change in (False, True):
    for verified in (False, True):
        assert fee_warnings(1000, 1000, change, verified) == []
        for total_out in (1001, 2000, MAX_MONEY):
            assert_raises(FatalPSBTIssue, lambda: fee_warnings(1000, total_out, change, verified))


class MockChain:
    ctype_sats = 'sats'

    def render_value(self, value):
        return str(value), 'sats'


class MockFlow:
    chain = MockChain()

    def __init__(self, psbt):
        self.psbt = psbt


review = SignPsbtCommonFlow.render_fee(MockFlow(unverified_fee_psbt), 1000)
assert 'Unverified' in review
assert '4000 sats' not in review
assert '5000 sats' not in review

review = SignPsbtCommonFlow.render_fee(MockFlow(verified_fee_psbt), 1000)
# The total is the 1000 sats sent plus the fee.
assert review == [recolor(HIGHLIGHT_TEXT_HEX, 'Network Fee'), ('ICON_SATS', TEXT_GREY_HEX, '4000'),
                  '\n' + recolor(HIGHLIGHT_TEXT_HEX, 'Total'), ('ICON_SATS', TEXT_GREY_HEX, '5000')]

return_value.write(b'OK')
