# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: one wallet is registered once for each of Passport's keys in it, however its
template is written. With two copies in use for one key, each input matches both and nothing
can be signed."""

import asyncio
import hashlib
import sys
import types

import pytest

import host_taproot
from registration_mac import HELD, REFUSED, VERIFIED
from test_registration_mac import (MODULES, Page, env, import_policy_again, policy_registry,  # noqa: F401
                                   spinner_task)
from test_wallet_policy import DerivationChain, OwnedNode
from test_wallet_policy_flows import flow_method
from test_wallet_policy_taproot import A, B, C, Chain
from wallet_policy import MiniscriptPolicy, validate_backup_policy_records
from policy_errors import PolicyParseError


class TestnetChain(Chain):
    @staticmethod
    def p2sh_address(address_format, witness_script):
        return None


@pytest.fixture(autouse=True)
def taproot_module(monkeypatch):
    monkeypatch.setitem(sys.modules, 'taproot', host_taproot)


@pytest.fixture
def passport(env):  # noqa: F811
    sys.modules['trezorcrypto'].sha256 = hashlib.sha256
    return env


def policy(template, keys=(A, B), owned=0, name='Recovery', network='TBTC'):
    return MiniscriptPolicy(name, network, template, keys, (owned,))


RECOVERY = 'wsh(or_d(pk(@0/**),and_v(v:pk(@1/**),older(65535))))'
SAME = {
    'the branches written out': 'wsh(or_d(pk(@0/<0;1>/*),and_v(v:pk(@1/<0;1>/*),older(65535))))',
    'one key written out': 'wsh(or_d(pk(@0/**),and_v(v:pk(@1/<0;1>/*),older(65535))))',
    'pk() written out': 'wsh(or_d(c:pk_k(@0/**),and_v(vc:pk_k(@1/**),older(65535))))',
    'receive and change swapped': 'wsh(or_d(pk(@0/<1;0>/*),and_v(v:pk(@1/<1;0>/*),older(65535))))',
}
TAPROOT = 'tr(@0/<0;1>/*,{and_v(v:pk(@1/<0;1>/*),older(100)),and_v(v:pk(@2/<0;1>/*),older(200))})'
# Two policies, and whether they are one wallet.
PAIRS = {
    **{how: (policy(RECOVERY), policy(template), True) for how, template in SAME.items()},
    'another delay': (policy(RECOVERY), policy(RECOVERY.replace('65535', '65534')), False),
    'another key': (policy(RECOVERY), policy(RECOVERY, (A, C)), False),
    'the keys swapped': (policy(RECOVERY), policy(RECOVERY, (B, A), 1), False),
    'other branches': (policy(RECOVERY), policy(SAME['the branches written out'].replace(
        '@1/<0;1>', '@1/<2;3>')), False),
    'a multisig with its keys in another order': (
        policy('wsh(multi(2,@0/**,@1/**))'), policy('wsh(multi(2,@0/**,@1/**))', (B, A), 1), False),
    'Taproot written the other way': (
        policy(TAPROOT, (A, B, C)), policy(TAPROOT.replace('/<0;1>/*', '/**').replace('v:pk(', 'vc:pk_k('),
                                           (A, B, C)), True),
    'Taproot with its leaves swapped': (policy(TAPROOT, (A, B, C)), policy(
        'tr(@0/**,{and_v(v:pk(@1/**),older(200)),and_v(v:pk(@2/**),older(100))})', (A, C, B)), True),
    'Taproot with its delays swapped': (policy(TAPROOT, (A, B, C)), policy(TAPROOT, (A, C, B)), False),
    'Taproot with another internal key': (policy(TAPROOT, (A, B, C)), policy(TAPROOT, (B, A, C), 1), False),
}


@pytest.mark.parametrize('pair', PAIRS)
def test_one_wallet_is_recognised_by_its_scripts(pair):
    first, second, same = PAIRS[pair]
    assert first.policy_id != second.policy_id
    assert first.same_wallet(second) is second.same_wallet(first) is same
    # It says so without deriving keys. Their real addresses agree with it.
    scripts = [{item.derive(branch, 7, TestnetChain()).script_pubkey for branch in (0, 1)}
               for item in (first, second)]
    assert (scripts[0] == scripts[1]) is same


def test_the_same_keys_from_another_origin_are_another_wallet():
    # A PSBT lists each key with its origin, so only one of the two can sign it.
    other = policy(RECOVERY, (A, B.replace("[" + B[1:9], '[00000000')))
    assert not policy(RECOVERY).same_wallet(other)


def test_the_same_policy_on_another_network_is_another_wallet():
    assert not policy(RECOVERY).same_wallet(policy(RECOVERY, network='BTC'))


@pytest.mark.parametrize('how', SAME)
def test_a_wallet_is_registered_once(passport, how):
    registry = policy_registry(passport)
    registry.save(policy(RECOVERY))
    with pytest.raises(PolicyParseError, match='already registered'):
        registry.save(policy(SAME[how]))
    registry.save(policy(RECOVERY.replace('65535', '65534')))
    assert len(passport.common.settings.current['wallet_policies']) == 2


def without_mac(passport, position):
    del passport.common.settings.current['wallet_policies'][position]['mac']


@pytest.mark.parametrize('state', [HELD, REFUSED, VERIFIED], ids=['held', 'refused', 'verified'])
def test_importing_a_saved_policy_written_another_way(passport, monkeypatch, state):
    policy_registry(passport).save(policy(RECOVERY))
    record = passport.common.settings.current['wallet_policies'][0]
    if state == HELD:
        without_mac(passport, 0)
    elif state == REFUSED:
        record['mac'] = '00' * 32
    before = [dict(record)]
    shown, states = import_policy_again(passport, monkeypatch, policy(SAME['pk() written out'], name='Family'))
    if state == HELD:
        # The saved copy is approved in place, under its own name.
        assert (shown, states) == (['Wallet policy registered'], ['next'])
        assert [(item.name, found) for item, found in policy_registry(passport).list_states()] == \
            [('Recovery', VERIFIED)]
    else:
        assert (shown, states) == (([], ['refuse']) if state == REFUSED else
                                   (['This wallet policy is already registered.'], [False]))
        assert passport.common.settings.current['wallet_policies'] == before


# A seed and its passphrase wallet, each with its own key in one policy.
def fingerprint(key):
    return key[1:9]


@pytest.mark.parametrize('second', [RECOVERY, SAME['pk() written out']], ids=['same text', 'written another way'])
@pytest.mark.parametrize('state', [HELD, REFUSED, VERIFIED], ids=['held', 'refused', 'verified'])
def test_each_of_passports_keys_registers_the_policy(passport, monkeypatch, state, second):
    policy_registry(passport).save(policy(RECOVERY))
    if state == HELD:
        without_mac(passport, 0)
    elif state == REFUSED:
        passport.common.settings.current['wallet_policies'][0]['mac'] = '00' * 32
    other = policy(second, owned=1, name='Family')
    assert import_policy_again(passport, monkeypatch, other) == (['Wallet policy registered'], ['next'])

    registry = policy_registry(passport)
    assert [(item.name, found) for item, found in registry.list_states()] == \
        [('Recovery', state), ('Family', VERIFIED)]
    assert [[item.name for item, _ in registry.list_states(fingerprint(key))] for key in (A, B)] == \
        [['Recovery'], ['Family']]
    # Each is still registered only once.
    for item in (policy(RECOVERY), other):
        with pytest.raises(PolicyParseError, match='already registered'):
            registry.save(item)


def test_changing_one_registration_leaves_the_other(passport):
    registry = policy_registry(passport)
    first, second = policy(RECOVERY), policy(RECOVERY, owned=1, name='Family')
    assert first.policy_id == second.policy_id
    registry.save(first)
    registry.save(second)
    registry.rename(second.registration_id, 'Travel')
    registry.rename_keys(second.registration_id, ('Home', ''))
    without_mac(passport, 0)
    registry.approve(registry.find(first.registration_id)[0])

    def saved():
        return [(item.name, item.key_names, item.owned_key_indexes) for item in registry.iter_policies()]

    assert saved() == [('Recovery', ('', ''), (0,)), ('Travel', ('Home', ''), (1,))]
    registry.delete(first.registration_id)
    assert registry.get(first.registration_id) is None
    assert saved() == [('Travel', ('Home', ''), (1,))]
    registry.save(first)
    registry.delete(second.registration_id)
    assert saved() == [('Recovery', ('', ''), (0,))]


def register_twice(passport, monkeypatch):
    # As firmware before this check could.
    registry = policy_registry(passport)
    first, second = policy(RECOVERY), policy(SAME['pk() written out'], name='Family')
    registry.save(first)
    with monkeypatch.context() as patched:
        patched.setattr(MiniscriptPolicy, 'same_wallet', lambda self, other: False)
        registry.save(second)
    return first, second


def test_a_copy_in_use_is_found_before_one_held_back(passport, monkeypatch):
    first, second = register_twice(passport, monkeypatch)
    without_mac(passport, 0)
    found, state = policy_registry(passport).find_same(first)
    assert (found.policy_id, state) == (second.policy_id, VERIFIED)


def test_only_one_copy_is_kept_in_use_after_an_update(passport, monkeypatch):
    # Both were saved without a MAC. The user is asked about each.
    copies = register_twice(passport, monkeypatch)
    passport.common.settings.set('root_xfp', int.from_bytes(bytes.fromhex(copies[0].owned_key().fingerprint), 'little'))
    without_mac(passport, 0)
    without_mac(passport, 1)
    tasks = types.ModuleType('tasks.wallet_policy_task')
    exec((MODULES / 'tasks' / 'wallet_policy_task.py').read_text(), tasks.__dict__)
    monkeypatch.setitem(sys.modules, 'tasks.wallet_policy_task', tasks)
    monkeypatch.setitem(sys.modules, 'pages', types.SimpleNamespace(ErrorPage=Page, InfoPage=Page))
    monkeypatch.setattr(sys.modules['utils'], 'spinner_task', spinner_task, raising=False)
    Page.shown = []
    results = []
    for copy in copies:
        held, _ = policy_registry(passport).find(copy.registration_id)
        flow = types.SimpleNamespace(policy=held, set_result=results.append)
        asyncio.run(flow_method('wallet_policy_flow.py', 'ReviewWalletPolicyFlow', 'save_policy')(flow))
    assert results == [True, False]
    assert Page.shown == ['Make a new microSD backup so it includes this wallet policy.',
                          'This wallet policy is already registered. You can delete this copy.']
    assert [state for _, state in policy_registry(passport).list_states()] == [VERIFIED, HELD]


def test_a_backup_with_both_copies_restores_the_first():
    from test_wallet_policy import KEY_INFO, RECOVERY_KEY_INFO, XPUB
    keys = (KEY_INFO, RECOVERY_KEY_INFO)
    records = [policy(template, keys, name=name, network='BTC').serialize() for name, template in (
        ('Recovery', RECOVERY), ('Family', SAME['pk() written out']),
        ('Other', RECOVERY.replace('65535', '65534')))]
    restored = validate_backup_policy_records(
        records, '6738736c', lambda path: OwnedNode(XPUB), lambda network: DerivationChain())
    assert restored == [records[0], records[2]]
