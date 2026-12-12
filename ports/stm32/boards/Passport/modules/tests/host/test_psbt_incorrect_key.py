# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The error for a PSBT that no key of the active key can sign, with the production
# psbt.py loaded as in test_review_regressions.py.

import sys
import types

import pytest

from test_review_regressions import psbt_module  # noqa: F401

HARDENED = 0x80000000
OURS = 0x11111111
CHECK = '\n\nCheck the active key or passphrase and try again.'


def path(xfp):
    return [xfp, 84 | HARDENED, 0 | HARDENED, 0 | HARDENED, 0, 7]


def foreign_input(xfps, tap_xfps=()):
    # Derivations as parse_subpaths() leaves them, none of them ours.
    return types.SimpleNamespace(
        num_our_keys=0,
        subpaths={bytes([2, n]) + bytes(31): path(xfp) for n, xfp in enumerate(xfps)},
        tap_subpaths={bytes([n]) * 32: (path(xfp), []) for n, xfp in enumerate(tap_xfps)})


def error_text(psbt_module, *inputs):
    psbt = types.SimpleNamespace(inputs=list(inputs), my_xfp=OURS)
    with pytest.raises(sys.modules['exceptions'].IncorrectActiveKey) as raised:
        psbt_module.psbtObject.consider_keys(psbt)
    return raised.value.args[0]


def test_incorrect_active_key_names_ours_then_the_psbts(psbt_module):  # noqa: F811
    xfp2str = sys.modules['utils'].xfp2str
    # Single-sig: every input names the same key.
    single = error_text(psbt_module, foreign_input([0x22222222]), foreign_input([0x22222222]))
    assert single == ('The key involved in this transaction does not belong to this wallet '
                      '(need {}, found {}).'.format(xfp2str(OURS), xfp2str(0x22222222)) + CHECK)

    # Multisig, or a Taproot policy: each key the PSBT names, once.
    others = [0x44444444, 0x22222222, 0x33333333]
    multi = error_text(psbt_module, foreign_input(others[:2]), foreign_input([], tap_xfps=others[1:]))
    found = ', '.join(sorted(map(xfp2str, others)))
    assert multi == ('None of the keys involved in this transaction belong to this Passport '
                     '(need {}, found {}).'.format(xfp2str(OURS), found) + CHECK)
