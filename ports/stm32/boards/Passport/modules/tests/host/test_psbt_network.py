# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Passport signs only for the network it's set to. A signature commits to no network,
# so an input of the other network's wallet would be spent while the review shows it
# in this network's units and addresses. The production psbt.py and multisig_wallet.py,
# loaded as in test_review_regressions.py and test_registration_mac.py, in each
# direction: Passport on Mainnet with Testnet data, and on Testnet with Mainnet data.

import asyncio
import io
import json
import struct
import sys
import types

import pytest
from embit import bip32, script
from embit.ec import PublicKey
from embit.psbt import PSBT
from embit.transaction import Transaction, TransactionInput, TransactionOutput

from test_psbt_incorrect_key import COSIGNER, MAIN, OTHER, origin, pubkey, xfp
from test_registration_mac import AF_P2WSH, env  # noqa: F401
from test_review_regressions import multi_policy_input, psbt_module  # noqa: F401

HARDENED = 0x80000000
COIN_TYPES = {'BTC': 0, 'TBTC': 1}
NAMES = {'BTC': 'Mainnet', 'TBTC': 'Testnet'}
# Passport's network, and the other one.
NETWORKS = [('BTC', 'TBTC'), ('TBTC', 'BTC')]


def spend(utxo_script, describe_input, segwit=True):
    # One input, with its previous transaction, sent to a third wallet. Only a SegWit
    # input also carries its UTXO as a witness UTXO.
    previous = Transaction(vin=[TransactionInput(b'\x01' * 32, 0)],
                           vout=[TransactionOutput(100000, utxo_script)])
    psbt = PSBT(Transaction(vin=[TransactionInput(previous.txid(), 0)], vout=[
        TransactionOutput(90000, script.p2wpkh(pubkey(COSIGNER, "m/84h/1h/0h/0/5")))]))
    psbt.inputs[0].non_witness_utxo = previous
    if segwit:
        psbt.inputs[0].witness_utxo = previous.vout[0]
    describe_input(psbt.inputs[0])
    return psbt.serialize()


def single_sig(root, path, signed=False):
    key = pubkey(root, path)

    def describe_input(inp):
        inp.bip32_derivations[key] = origin(root, path)
        if signed:
            inp.partial_sigs[key] = b'\x30' + b'\x44' * 70
    return spend(script.p2wpkh(key), describe_input)


def legacy(root, path):
    key = pubkey(root, path)

    def describe_input(inp):
        inp.bip32_derivations[key] = origin(root, path)
    return spend(script.p2pkh(key), describe_input, segwit=False)


def taproot(root, path):
    key = pubkey(root, path)

    def describe_input(inp):
        inp.taproot_internal_key = key
        inp.taproot_bip32_derivations[key] = ([], origin(root, path))
    return spend(script.p2tr(key), describe_input)


def multisig(path):
    keys = sorted(((pubkey(root, path), root) for root in (MAIN, OTHER)), key=lambda pair: pair[0].sec())
    witness_script = script.multisig(2, [key for key, _ in keys])

    def describe_input(inp):
        inp.witness_script = witness_script
        for key, root in keys:
            inp.bip32_derivations[key] = origin(root, path)
    return spend(script.p2wsh(witness_script), describe_input)


@pytest.fixture
def validate(psbt_module):  # noqa: F811
    """psbtObject.validate() of a PSBT, with MAIN's key active on a network."""
    mem = sys.modules['passport'].mem
    mem.psbt_tmp256 = bytearray(256)
    mem.psbt_outpoints = bytearray(5 * 1024)

    def run(raw, network):
        values = {'xfp': xfp(MAIN), 'chain': network}
        sys.modules['common'].settings = types.SimpleNamespace(get=lambda key, default=None: values.get(key, default))
        psbt = psbt_module.psbtObject.read_psbt(io.BytesIO(raw))
        asyncio.run(psbt.validate())
        return psbt

    return run


def inputs_on(coin_type):
    return {
        'single-sig': single_sig(MAIN, "m/84h/{}h/0h/0/0".format(coin_type)),
        'BIP44': legacy(MAIN, "m/44h/{}h/0h/0/0".format(coin_type)),
        'Taproot': taproot(MAIN, "m/86h/{}h/0h/0/0".format(coin_type)),
        'multisig': multisig("m/48h/{}h/0h/2h/0/0".format(coin_type)),
    }


@pytest.mark.parametrize('network,other', NETWORKS)
@pytest.mark.parametrize('kind', ['single-sig', 'BIP44', 'Taproot', 'multisig'])
def test_an_input_of_the_other_networks_wallet_is_refused(validate, network, other, kind):
    validate(inputs_on(COIN_TYPES[network])[kind], network)

    issue = sys.modules['exceptions'].FatalPSBTIssue
    with pytest.raises(issue) as raised:
        validate(inputs_on(COIN_TYPES[other])[kind], network)
    assert raised.value.args[0].startswith('Input #0 is on another network: key path ')
    assert raised.value.args[0].endswith(' is not for {}.'.format(NAMES[network]))


@pytest.mark.parametrize('network', ['BTC', 'TBTC'])
@pytest.mark.parametrize('coin_type', ['0', '1', '2h'])
def test_an_input_on_any_other_coin_type_is_refused(validate, network, coin_type):
    # Only this network's hardened coin type matches: 0' on Mainnet, 1' on Testnet.
    with pytest.raises(sys.modules['exceptions'].FatalPSBTIssue) as raised:
        validate(single_sig(MAIN, "m/84h/{}/0h/0/0".format(coin_type)), network)
    assert raised.value.args[0].startswith('Input #0 is on another network: key path ')


@pytest.mark.parametrize('network', ['BTC', 'TBTC'])
@pytest.mark.parametrize('path', [
    # No coin type: nothing in the path names a network.
    "m/45h/0/0/0", "m/0/5", "m/84/0h/0h/0/0",
    # Another wallet's key: other signers sign it, Passport doesn't.
    None,
])
def test_an_input_without_our_coin_type_is_left_as_before(validate, network, path):
    if path is None:
        raw = single_sig(OTHER, "m/84h/{}h/0h/0/0".format(1 - COIN_TYPES[network]))
    else:
        raw = single_sig(MAIN, path)
    validate(raw, network)


@pytest.mark.parametrize('network,other', NETWORKS)
def test_a_signed_input_of_the_other_network_is_not_refused(validate, network, other):
    # Passport adds no signature to it.
    psbt = validate(single_sig(MAIN, "m/84h/{}h/0h/0/0".format(COIN_TYPES[other]), signed=True), network)
    assert psbt.inputs[0].fully_signed


def output(psbt_module, path, kind):  # noqa: F811
    # An output paying MAIN's key at path, with its derivation in the map for its script.
    derivation = bip32.parse_path(path)
    key = MAIN.derive(derivation).key.get_public_key()
    value = struct.pack('<{}I'.format(len(derivation) + 1), xfp(MAIN), *derivation)
    out = psbt_module.psbtOutputProxy(io.BytesIO(b'\x00'), 0)
    if kind == 'Taproot':
        value = b'\x00' + value
        out.tap_subpaths = {key.xonly(): (0, len(value))}
        spk = script.p2tr(key).data
    else:
        out.subpaths = {key.sec(): (0, len(value))}
        spk = script.p2wpkh(key).data
    out.fd = io.BytesIO(value)
    return out, sys.modules['serializations'].CTxOut(10000, spk)


@pytest.mark.parametrize('network,other', NETWORKS)
@pytest.mark.parametrize('kind,purpose', [('single-sig', 84), ('Taproot', 86)])
def test_change_on_the_other_networks_coin_type_is_refused(
        psbt_module, monkeypatch, network, other, kind, purpose):  # noqa: F811
    monkeypatch.setattr(sys.modules['common'], 'settings', {'chain': network}, raising=False)
    # BIP86: the output key is the key tweaked with no script tree.
    monkeypatch.setitem(psbt_module.psbtOutputProxy.validate.__globals__, 'output_script',
                        lambda xonly, tree: script.p2tr(PublicKey.parse(b'\x02' + xonly)).data)

    def validate(coin_type):
        out, txo = output(psbt_module, "m/{}h/{}h/0h/1/7".format(purpose, coin_type), kind)
        out.validate(0, txo, xfp(MAIN), None)
        return out

    assert validate(COIN_TYPES[network]).is_change

    with pytest.raises(sys.modules['exceptions'].FraudulentChangeOutput) as raised:
        validate(COIN_TYPES[other])
    assert raised.value.out_idx == 0
    # The host stub of keypath_to_str() gives the path as a tuple.
    path = (xfp(MAIN), purpose | HARDENED, COIN_TYPES[other] | HARDENED, HARDENED, 1, 7)
    assert raised.value.args[0] == 'Output #0 is on another network: key path {} is not for {}.'.format(
        path, NAMES[network])


@pytest.mark.parametrize('network', ['BTC', 'TBTC'])
@pytest.mark.parametrize('coin_type', ['0', '1', '2h'])
def test_change_on_any_other_coin_type_is_refused(psbt_module, monkeypatch, network, coin_type):  # noqa: F811
    monkeypatch.setattr(sys.modules['common'], 'settings', {'chain': network}, raising=False)
    out, txo = output(psbt_module, "m/84h/{}/0h/1/7".format(coin_type), 'single-sig')
    with pytest.raises(sys.modules['exceptions'].FraudulentChangeOutput):
        out.validate(0, txo, xfp(MAIN), None)


def test_a_multisig_wallet_is_found_only_on_its_own_network(env):  # noqa: F811
    from registration_mac import RegistrationKey
    # The same cosigners on each network: a BIP45 path has no coin type to tell them apart.
    keys = [(0x11111111, "m/45'", 'xpub-mine'), (0x22222222, "m/45'", 'xpub-cosigner')]
    wallets = [env.MultisigWallet(name, (2, 2), keys, name, addr_fmt=AF_P2WSH, chain_type=chain_type)
               for name, chain_type in (('Main', 'BTC'), ('Test', 'TBTC'))]
    with RegistrationKey() as key:
        env.common.settings.current['multisig'] = json.loads(json.dumps([key.sign(ms) for ms in wallets]))
    MultisigWallet = env.MultisigWallet
    paths = wallets[0].get_xfp_paths()

    assert MultisigWallet.find_match(2, 2, paths, chain_type='BTC').name == 'Main'
    assert MultisigWallet.find_match(2, 2, paths, chain_type='TBTC').name == 'Test'
    assert [ms.name for ms in MultisigWallet.find_candidates(paths, chain_type='TBTC')] == ['Test']
    # Listing and the other lookups still see every network's wallets.
    assert [ms.name for ms in MultisigWallet.find_candidates(paths)] == ['Main', 'Test']

    del env.common.settings.current['multisig'][1]
    assert MultisigWallet.find_match(2, 2, paths, chain_type='TBTC') is None


@pytest.mark.parametrize('network,saved', NETWORKS)
@pytest.mark.parametrize('global_xpubs', [False, True], ids=['wallet lookup', 'global xpubs'])
def test_a_multisig_wallet_saved_for_the_other_network_names_both(
        monkeypatch, psbt_module, multi_policy_input, network, saved, global_xpubs):  # noqa: F811
    # A BIP45 or custom path has no coin type, so only the saved wallet tells the network.
    _, make_input = multi_policy_input
    psbt, inp, txo = make_input(registered=False, include_global_xpubs=global_xpubs)
    monkeypatch.setattr(sys.modules['chains'].current_chain(), 'ctype', network)
    wallet = types.SimpleNamespace(M=2, N=2, chain_type=saved)
    lookups = []

    def find_match(M, N, paths, chain_type=None):
        lookups.append(('match', chain_type))
        return wallet if chain_type in (None, saved) else None

    def find_candidates(paths, chain_type=None):
        lookups.append(('candidates', chain_type))
        return [wallet] if chain_type in (None, saved) else []

    def import_from_psbt(*args):
        pytest.fail('The wallet saved for the other network was offered for import')

    namespace = psbt_module.psbtObject.handle_xpubs.__globals__
    monkeypatch.setitem(namespace, 'disassemble_multisig_mn', lambda _: (2, 2))
    monkeypatch.setitem(namespace, 'MultisigWallet', types.SimpleNamespace(
        find_match=find_match, find_candidates=find_candidates, import_from_psbt=import_from_psbt))
    with pytest.raises(sys.modules['exceptions'].FatalPSBTIssue) as raised:
        inp.determine_my_signing_key(0, txo, psbt.my_xfp, psbt)
    assert raised.value.args[0] == (
        'This multisig wallet is saved for {}. Passport is set to {}.\n\n'
        'Check the network in Settings > Bitcoin > Network.'.format(NAMES[saved], NAMES[network]))
    kind = 'candidates' if global_xpubs else 'match'
    assert lookups == [(kind, network), (kind, None)]
    assert psbt.active_multisig is None


@pytest.mark.parametrize('network', ['BTC', 'TBTC'])
def test_a_multisig_wallet_saved_for_neither_network_is_unknown(
        monkeypatch, psbt_module, multi_policy_input, network):  # noqa: F811
    _, make_input = multi_policy_input
    psbt, inp, txo = make_input(registered=False, include_global_xpubs=False)
    monkeypatch.setattr(sys.modules['chains'].current_chain(), 'ctype', network)
    namespace = psbt_module.psbtObject.handle_xpubs.__globals__
    monkeypatch.setitem(namespace, 'disassemble_multisig_mn', lambda _: (2, 2))
    monkeypatch.setitem(namespace, 'MultisigWallet', types.SimpleNamespace(
        find_match=lambda M, N, paths, chain_type=None: None))
    with pytest.raises(sys.modules['exceptions'].FatalPSBTIssue, match='^Unknown multisig wallet$'):
        inp.determine_my_signing_key(0, txo, psbt.my_xfp, psbt)
