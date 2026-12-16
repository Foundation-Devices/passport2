# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The error for a PSBT that no key of the active key can sign: its text from the
# production psbt.py, loaded as in test_review_regressions.py, and the title and
# advice the signing flow adds for the state Passport is in.

import asyncio
import runpy
import sys
import types

import pytest

from test_review_regressions import MODULES, psbt_module  # noqa: F401

HARDENED = 0x80000000
OURS = 0x11111111
INCORRECT_KEY = 'incorrect key'
SENTENCE = 'The key involved in this transaction does not belong to this wallet (need 11111111, found 22222222).'
PASSPHRASE_ADVICE = 'A passphrase is active. Check the passphrase and try again.'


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
                      '(need {}, found {}).'.format(xfp2str(OURS), xfp2str(0x22222222)))

    # Multisig, or a Taproot policy: each key the PSBT names, once.
    others = [0x44444444, 0x22222222, 0x33333333]
    multi = error_text(psbt_module, foreign_input(others[:2]), foreign_input([], tap_xfps=others[1:]))
    found = ', '.join(sorted(map(xfp2str, others)))
    assert multi == ('None of the keys involved in this transaction belong to this Passport '
                     '(need {}, found {}).'.format(xfp2str(OURS), found))


@pytest.fixture
def show_error(monkeypatch):
    """The signing flow's show_psbt_error(), with Passport's state stubbed."""
    state = {}
    shown = []

    class ErrorPage:
        def __init__(self, text, card_header=None):
            shown.append((text, card_header))

        async def show(self):
            return True

    def module(name, **attrs):
        value = types.ModuleType(name)
        value.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, value)

    module('flows', Flow=object)
    module('microns')
    module('styles')
    module('styles.colors', HIGHLIGHT_TEXT_HEX=None, BLACK_HEX=None, COPPER_HEX=None, TEXT_GREY_HEX=None)
    module('tasks', validate_psbt_task=None)
    module('errors', Error=types.SimpleNamespace(PSBT_INCORRECT_ACTIVE_KEY=INCORRECT_KEY))
    module('pages', ErrorPage=ErrorPage)
    module('utils', b2a_hex=None, escape_text=lambda text: text.replace('#', '##'),
           spinner_task=None, recolor=None, stylize_address=None,
           has_temporary_seed=lambda: state['temporary'],
           has_permanent_seed=lambda: state['main'],
           is_passphrase_active=lambda: state['passphrase'])
    flow_class = runpy.run_path(str(MODULES / 'flows/sign_psbt_common_flow.py'))['SignPsbtCommonFlow']
    flow = flow_class.__new__(flow_class)

    def show(**device):
        state.update(device)
        asyncio.run(flow.show_psbt_error(SENTENCE, INCORRECT_KEY))
        return shown

    return show


@pytest.mark.parametrize('temporary,main,passphrase,advice', [
    # The main seed.
    (False, True, False, 'Check the active key or passphrase and try again.'),
    (False, True, True, PASSPHRASE_ADVICE),
    # A temporary seed from Key Manager or More, over the main seed.
    (True, True, False, 'A temporary seed is active. If this transaction is for the main seed, '
                        'clear the temporary seed and try again.'),
    # A temporary seed from onboarding, with no main seed.
    (True, False, False, 'A temporary seed is active. Check the temporary seed and try again.'),
    # A passphrase over a temporary seed: the passphrase advice.
    (True, True, True, PASSPHRASE_ADVICE),
    (True, False, True, PASSPHRASE_ADVICE),
])
def test_incorrect_active_key_advice_fits_the_active_seed(show_error, temporary, main, passphrase, advice):
    shown = show_error(temporary=temporary, main=main, passphrase=passphrase)
    assert shown == [(SENTENCE + '\n\n' + advice, {'title': 'Incorrect Active Key'})]
