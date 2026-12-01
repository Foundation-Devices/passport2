# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The PSBT bookkeeping around Taproot wallet policy inputs, with the production psbt.py
# loaded as in test_review_regressions.py.

import sys
import types

import pytest

from test_review_regressions import psbt_module  # noqa: F401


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
