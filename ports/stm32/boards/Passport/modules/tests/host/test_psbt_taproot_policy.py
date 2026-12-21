# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The PSBT bookkeeping around Taproot wallet policy inputs, with the production psbt.py
# loaded as in test_review_regressions.py.

import asyncio
import io
import runpy
import struct
import sys
import types

import pytest

from test_review_regressions import MODULES, psbt_module  # noqa: F401

HARDENED = 0x80000000
XFP = 0x12345678
OUR_XONLY = b'\x11' * 32
OTHER_XONLY = b'\x22' * 32
LEAF_HASH = b'\x33' * 32


def our_path(*tail):
    return [XFP, 48 | HARDENED, 1 | HARDENED, 0 | HARDENED, 2 | HARDENED] + list(tail)


@pytest.fixture(autouse=True)
def testnet(psbt_module, monkeypatch):  # noqa: F811
    # The paths here are on the test networks' coin type.
    monkeypatch.setattr(sys.modules['common'], 'settings', {'chain': 'TBTC'}, raising=False)


def proxy(added_sig=None, added_tap_sig=None):
    return types.SimpleNamespace(is_multisig=False, added_sig=added_sig, added_tap_sig=added_tap_sig)


def test_each_input_counts_once_toward_a_complete_transaction(psbt_module):  # noqa: F811
    complete = psbt_module.psbtObject.is_complete
    # Given signed with a signature finalize() can put in, someone else's unsigned
    # input, and one Passport signed through its key path.
    psbt = types.SimpleNamespace(
        inputs=[proxy(), proxy(), proxy(added_tap_sig=b'\x02' * 64)],
        presigned_inputs={0}, presigned_final={0})
    assert not complete(psbt)
    psbt.presigned_inputs = {0, 1}
    psbt.presigned_final = {0, 1}
    assert complete(psbt)
    # A given signature finalize() can't put in leaves it for the coordinator.
    psbt.presigned_final = {0}
    assert not complete(psbt)
    # Only script path signatures from Passport: the coordinator finalizes it.
    psbt.presigned_final = {0, 1}
    psbt.inputs[2] = proxy()
    assert not complete(psbt)


def test_signature_store_stays_in_the_outgoing_half(psbt_module, monkeypatch):  # noqa: F811
    opened = []

    class File:
        def __init__(self, start, max_size=0):
            opened.append(max_size)

    monkeypatch.setitem(sys.modules, 'sffile', types.SimpleNamespace(SFFile=File, SizerFile=object))
    limit = sys.modules['public_constants'].MAX_TXN_LEN
    psbt_module._FlashSigStore(10, limit - 10 * 220 - 256)
    assert opened == [limit]
    with pytest.raises(sys.modules['exceptions'].FatalPSBTIssue, match='more signatures'):
        psbt_module._FlashSigStore(10, limit - 10 * 220 - 255)
    assert opened == [limit]


def taproot_output(psbt_module, tap_entries, plain_entries=None):
    # A P2TR output's proxy: tap_entries maps x-only keys to (path, leaf hashes) for
    # PSBT_OUT_TAP_BIP32_DERIVATION, plain_entries keys to paths for the BIP32 map.
    data = b''
    output = psbt_module.psbtOutputProxy(io.BytesIO(b'\x00'), 0)
    output.tap_subpaths = {}
    for xonly, (path, hashes) in tap_entries.items():
        value = bytes([len(hashes)]) + b''.join(hashes) + struct.pack('<%dI' % len(path), *path)
        output.tap_subpaths[xonly] = (len(data), len(value))
        data += value
    if plain_entries:
        output.subpaths = {}
        for pubkey, path in plain_entries.items():
            value = struct.pack('<%dI' % len(path), *path)
            output.subpaths[pubkey] = (len(data), len(value))
            data += value
    output.fd = io.BytesIO(data)
    txo = sys.modules['serializations'].CTxOut(10000, b'\x51\x20' + OUR_XONLY)
    return output, txo


class TaprootPolicy:
    context = 'tr'

    def __init__(self):
        self.matched = []

    def match_taproot_change(self, *args):
        from policy_errors import PolicyMismatchError
        self.matched.append(args)
        raise PolicyMismatchError('not this policy')


def test_single_key_taproot_output_is_shown_under_a_taproot_policy(psbt_module):  # noqa: F811
    # A payment to one of this Passport's single-key Taproot addresses: not change of
    # the policy, but not fraud either.
    output, txo = taproot_output(psbt_module, {OUR_XONLY: ([XFP, 86 | HARDENED, 1 | HARDENED,
                                                            HARDENED, 1, 7], [])})
    policy = TaprootPolicy()
    output.validate(0, txo, XFP, None, policy)
    assert not output.is_change and policy.matched == []


@pytest.mark.parametrize('tap_entries', [
    {OUR_XONLY: (our_path(1, 7), [LEAF_HASH])},
    {OUR_XONLY: (our_path(1, 7), []), OTHER_XONLY: ([0x0badf00d, 1, 7], [LEAF_HASH])},
])
def test_taproot_output_like_a_policys_must_be_one(psbt_module, monkeypatch, tap_entries):  # noqa: F811
    output, txo = taproot_output(psbt_module, tap_entries)
    policy = TaprootPolicy()
    with pytest.raises(sys.modules['exceptions'].FraudulentChangeOutput, match='does not match'):
        output.validate(0, txo, XFP, None, policy)
    assert len(policy.matched) == 1


def test_our_key_in_the_wrong_map_is_fraud_under_a_taproot_policy(psbt_module):  # noqa: F811
    output, txo = taproot_output(psbt_module, {OTHER_XONLY: ([0x0badf00d, 1, 7], [LEAF_HASH])},
                                 {b'\x02' + OUR_XONLY: our_path(1, 7)})
    policy = TaprootPolicy()
    exceptions = sys.modules['exceptions']
    with pytest.raises(exceptions.FraudulentChangeOutput) as raised:
        output.validate(0, txo, XFP, None, policy)
    assert str(raised.value) == exceptions.CHANGE_WRONG_ACCOUNT_TYPE
    assert policy.matched == []


@pytest.mark.parametrize('context', ['tr', 'wsh'])
def test_change_double_check_derives_the_policys_own_map(psbt_module, monkeypatch, context):  # noqa: F811
    # A change output's x-only entry only counts under a Taproot policy: a P2WSH
    # policy's change is proven by its BIP32 entries alone.
    class Values:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def derive_path(self, path):
            return types.SimpleNamespace(public_key=lambda: b'\x02' + OUR_XONLY)

    monkeypatch.setitem(sys.modules, 'stash', types.SimpleNamespace(SensitiveValues=Values))
    monkeypatch.setitem(sys.modules, 'errors', types.SimpleNamespace(
        Error=types.SimpleNamespace(PSBT_FRAUDULENT_CHANGE_ERROR='fraud')))
    output = types.SimpleNamespace(is_change=True, change_key=None, subpaths={},
                                   tap_subpaths={OUR_XONLY: (our_path(1, 7), [LEAF_HASH])})
    results = []

    async def done(message, code):
        results.append(code)

    check = runpy.run_path(str(MODULES / 'tasks/double_check_psbt_change_task.py'))[
        'double_check_psbt_change_task']
    asyncio.run(check(done, types.SimpleNamespace(outputs=[output], my_xfp=XFP,
                                                  active_policy=types.SimpleNamespace(context=context))))
    assert results == ([None] if context == 'tr' else ['fraud'])
