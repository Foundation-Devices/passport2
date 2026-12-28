# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The error for a PSBT that no key of the active key can sign: its text from the
# production psbt.py, loaded as in test_review_regressions.py, the same for every
# kind of wallet whichever key is active, and the title and the advice, ahead of it,
# that the signing flow adds for the state Passport is in.

import ast
import asyncio
import base64
import io
import runpy
import sys
import types

import pytest
from embit import bip32, bip39, bip85, script
from embit.networks import NETWORKS
from embit.psbt import PSBT, DerivationPath
from embit.transaction import Transaction, TransactionInput, TransactionOutput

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
    psbt = types.SimpleNamespace(inputs=list(inputs), my_xfp=OURS, signs_any=False)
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


def seed_root(words, passphrase=''):
    return bip32.HDKey.from_seed(bip39.mnemonic_to_seed(words, passphrase), version=NETWORKS['test']['xprv'])


# BIP39 test vector seeds. The child seed is the main seed's first 12-word BIP85
# child, used as a temporary seed.
MAIN = seed_root('abandon ' * 11 + 'about')
ACTIVE_KEYS = {
    'main seed': MAIN,
    'passphrase': seed_root('abandon ' * 11 + 'about', 'TREZOR'),
    'child seed': seed_root(bip85.derive_mnemonic(MAIN, 12, 0)),
}
OTHER = seed_root('legal winner thank year wave sausage worth useful legal winner thank yellow')
COSIGNER = seed_root('letter advice cage absurd amount doctor acoustic avoid letter advice cage above')


def xfp(root):
    return int.from_bytes(root.my_fingerprint, 'little')


def origin(root, path):
    return DerivationPath(root.my_fingerprint, bip32.parse_path(path))


def pubkey(root, path):
    return root.derive(path).key.get_public_key()


def spend(utxo_script, describe_input, xpubs=()):
    # One input, with its previous transaction, sent to a third wallet.
    previous = Transaction(vin=[TransactionInput(b'\x01' * 32, 0)],
                           vout=[TransactionOutput(100000, utxo_script)])
    psbt = PSBT(Transaction(vin=[TransactionInput(previous.txid(), 0)], vout=[
        TransactionOutput(90000, script.p2wpkh(pubkey(COSIGNER, "m/84h/1h/0h/0/5")))]))
    psbt.inputs[0].non_witness_utxo = previous
    psbt.inputs[0].witness_utxo = previous.vout[0]
    describe_input(psbt.inputs[0])
    for root, path in xpubs:
        psbt.xpubs[root.derive(path).to_public()] = origin(root, path)
    return psbt.serialize()


def single_sig(root):
    path = "m/84h/1h/0h/0/0"
    key = pubkey(root, path)
    return spend(script.p2wpkh(key), lambda inp: inp.bip32_derivations.update({key: origin(root, path)}),
                 [(root, "m/84h/1h/0h")])


def multisig(*roots):
    # sortedmulti, with each cosigner's xpub.
    path = "m/48h/1h/0h/2h"
    keys = sorted(((pubkey(root, path + "/0/0"), root) for root in roots), key=lambda pair: pair[0].sec())
    witness_script = script.multisig(2, [key for key, _ in keys])

    def describe_input(inp):
        inp.witness_script = witness_script
        for key, root in keys:
            inp.bip32_derivations[key] = origin(root, path + "/0/0")
    return spend(script.p2wsh(witness_script), describe_input, [(root, path) for root in roots])


def taproot(root):
    path = "m/86h/1h/0h/0/0"
    key = pubkey(root, path)

    def describe_input(inp):
        inp.taproot_internal_key = key
        inp.taproot_bip32_derivations[key] = ([], origin(root, path))
    return spend(script.p2tr(key), describe_input)


def liana_taproot():
    # A Liana Taproot wallet's PSBT that spends by a leaf, from the simulator test that signs it.
    tree = ast.parse((MODULES / 'tests/unit/wallet_policy_taproot_signing.py').read_text())
    encoded = next(node.value for node in tree.body if isinstance(node, ast.Assign) and
                   getattr(node.targets[0], 'id', None) == 'PSBT_BASE64')
    return base64.b64decode(ast.literal_eval(encoded))


LIANA_KEYS = [int.from_bytes(bytes.fromhex(fingerprint), 'little') for fingerprint in ('71348c8a', '0ebce71a')]
# Each PSBT, and the fingerprints it names.
OTHER_WALLETS = {
    'single-sig': (lambda: single_sig(OTHER), [xfp(OTHER)]),
    'multisig': (lambda: multisig(OTHER, COSIGNER), [xfp(OTHER), xfp(COSIGNER)]),
    'Taproot': (lambda: taproot(OTHER), [xfp(OTHER)]),
    'Liana Taproot': (liana_taproot, LIANA_KEYS),
}
MAIN_SEED_WALLETS = {
    'main single-sig': (lambda: single_sig(MAIN), [xfp(MAIN)]),
    'main multisig': (lambda: multisig(MAIN, OTHER), [xfp(MAIN), xfp(OTHER)]),
}


@pytest.fixture
def scan(psbt_module):  # noqa: F811
    """validate_psbt_task()'s checks of a PSBT, in its order, with a key active."""
    mem = sys.modules['passport'].mem
    mem.psbt_tmp256 = bytearray(256)
    mem.psbt_outpoints = bytearray(5 * 1024)

    def run(raw, active_xfp):
        values = {'xfp': active_xfp, 'chain': 'TBTC'}
        sys.modules['common'].settings = types.SimpleNamespace(get=lambda key, default=None: values.get(key, default))
        psbt = psbt_module.psbtObject.read_psbt(io.BytesIO(raw))
        asyncio.run(psbt.validate())
        psbt.find_multisig_wallet()
        psbt.consider_inputs()
        psbt.find_signed_wallet()
        psbt.consider_keys()

    return run


@pytest.mark.parametrize('active,wallet', [(active, wallet) for active in ACTIVE_KEYS for wallet in OTHER_WALLETS] +
                         [(active, wallet) for active in ('passphrase', 'child seed') for wallet in MAIN_SEED_WALLETS])
def test_another_wallets_psbt_names_the_key_needed_and_found_whichever_key_is_active(scan, active, wallet):
    make_psbt, found = {**OTHER_WALLETS, **MAIN_SEED_WALLETS}[wallet]
    need = xfp(ACTIVE_KEYS[active])
    with pytest.raises(sys.modules['exceptions'].IncorrectActiveKey) as raised:
        scan(make_psbt(), need)
    xfp2str = sys.modules['utils'].xfp2str
    assert raised.value.args[0].endswith('(need {}, found {}).'.format(
        xfp2str(need), ', '.join(sorted(map(xfp2str, found)))))


def with_our_fingerprint(root):
    # Another wallet's coin, with one more derivation that gives our fingerprint to a key its script doesn't have.
    path = "m/84h/1h/0h/0/0"

    def describe(key, describe_input):
        def both(inp):
            describe_input(inp)
            inp.bip32_derivations[pubkey(MAIN, path)] = origin(MAIN, path)
        return both

    if root is OTHER:
        key = pubkey(OTHER, path)
        return spend(script.p2wpkh(key), describe(key, lambda inp: inp.bip32_derivations.update(
            {key: origin(OTHER, path)})))
    key = pubkey(COSIGNER, "m/86h/1h/0h/0/0")
    return spend(script.p2tr(key), describe(key, lambda inp: inp.taproot_bip32_derivations.update(
        {key: ([], origin(COSIGNER, "m/86h/1h/0h/0/0"))})))


@pytest.mark.parametrize('root', [OTHER, COSIGNER], ids=['single-sig', 'Taproot'])
def test_a_psbt_with_our_fingerprint_but_no_coin_we_can_sign_is_refused(scan, root):
    with pytest.raises(sys.modules['exceptions'].IncorrectActiveKey) as raised:
        scan(with_our_fingerprint(root), xfp(MAIN))
    assert raised.value.args[0] == 'None of the coins in this transaction can be signed with the active key.'


def test_a_multisig_psbt_we_signed_before_is_not_refused(scan):
    path = "m/48h/1h/0h/2h/0/0"
    psbt = PSBT.parse(multisig(MAIN, OTHER))
    psbt.inputs[0].partial_sigs[pubkey(MAIN, path)] = b'\x30' + bytes(70)
    scan(psbt.serialize(), xfp(MAIN))


@pytest.mark.parametrize('signature, ours', [
    ({}, False),
    ({'part_sig': {b'ours': 0}}, True),
    ({'part_sig': {b'theirs': 0}}, False),
    ({'part_sig': {b'unknown': 0}}, False),
    ({'is_taproot': True, 'tap_script_sigs': {b'O' * 32 + b'leaf' * 8: 0}}, True),
    ({'is_taproot': True, 'tap_script_sigs': {b'T' * 32 + b'leaf' * 8: 0}}, False),
    ({'is_taproot': True, '_tap_key_sig_raw': 0, 'signed_only_by': lambda my_xfp: True}, True),
    ({'is_taproot': True, '_tap_key_sig_raw': 0, 'signed_only_by': lambda my_xfp: False}, False),
])
def test_a_signature_is_ours_by_its_keys_fingerprint(psbt_module, signature, ours):  # noqa: F811
    inp = types.SimpleNamespace(**{
        'is_taproot': False, 'part_sig': {}, 'tap_script_sigs': {}, '_tap_key_sig_raw': None,
        'subpaths': {b'ours': path(OURS), b'theirs': path(0x22222222)},
        'tap_subpaths': {b'O' * 32: (path(OURS), [b'leaf' * 8]), b'T' * 32: (path(0x22222222), [b'leaf' * 8])},
        **signature})
    assert psbt_module.psbtInputProxy.has_our_sig(inp, OURS) is ours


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
    # The advice first, so that it shows without scrolling.
    assert shown == [(advice + '\n\n' + SENTENCE, {'title': 'Incorrect Active Key'})]
