# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: a multisig wallet or wallet policy is used only when its MAC, keyed
from the seed, matches. Whoever can rewrite the external flash can change the stored
records, but can't make a MAC for them."""

import asyncio
import binascii
import builtins
import json
import re
import runpy
import struct
import sys
import types
from pathlib import Path

import pytest


MODULES = Path(__file__).resolve().parents[2]
if str(MODULES) not in sys.path:
    sys.path.insert(0, str(MODULES))

import registration_mac  # noqa: E402
from registration_mac import HELD, REFUSED, VERIFIED, RegistrationKey  # noqa: E402
from test_wallet_policy import KEY_INFO, RECOVERY_KEY_INFO, XPUB  # noqa: E402
from test_wallet_policy_flows import flow_method  # noqa: E402
from wallet_policy import MiniscriptPolicy, WalletPolicyRegistry  # noqa: E402

# Seeds as SecretStash encodes 12 words: the main one, a temporary one.
MAIN_SECRET = bytes([0x80]) + bytes(range(1, 17)) + bytes(55)
TEMPORARY_SECRET = bytes([0x80]) + bytes(range(17, 33)) + bytes(55)

DERIVATION = "m/48'/0'/0'/2'"
MY_XFP, OTHER_XFP, ATTACKER_XFP = 0x11111111, 0x22222222, 0x33333333
AF_P2WSH = 14
OTHER_POLICY_KEY = "[0d1e2f3a/84'/0'/0']" + XPUB.replace(XPUB[-1], '2')


class SecureElement:
    """common.pa: each fetch() is a new copy of the secret, as the bootloader's."""

    def __init__(self):
        self.fetched = []

    def fetch(self):
        secret = bytearray(MAIN_SECRET)
        self.fetched.append(secret)
        return secret


class Settings:
    def __init__(self, temporary_seed=None):
        self.current = {}
        self.temporary_mode = temporary_seed is not None
        # A volatile override, as ExtSettings keeps it.
        self.overrides = {} if temporary_seed is None else {'temporary_seed': temporary_seed}
        self.saves = 0

    def get(self, key, default=None):
        return self.overrides.get(key, self.current.get(key, default))

    def set(self, key, value):
        self.current[key] = value

    def save(self):
        self.saves += 1

    def save_value(self, key, value):
        self.set(key, value)
        self.save()

    def check_room(self, key, value, spare):
        pass


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setattr(builtins, 'const', lambda value: value, raising=False)
    wiped = []

    def blank_object(item):
        wiped.append(item)
        if isinstance(item, bytearray):
            item[:] = bytes(len(item))

    def module(name, **attrs):
        value = types.ModuleType(name)
        value.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, value)
        return value

    def str_to_keypath(xfp, path):
        return [xfp] + [int(part.rstrip("'")) | (0x80000000 if part.endswith("'") else 0)
                        for part in path.split('/')[1:]]

    se = SecureElement()
    settings = Settings()
    common = module('common', settings=settings, pa=se, noise=None)
    module('stash', blank_object=blank_object)
    module('chains')
    module('tcc')
    module('trezorcrypto')
    module('ustruct', **vars(struct))
    module('ure', **vars(re))
    module('ubinascii', hexlify=binascii.hexlify, unhexlify=binascii.unhexlify)
    module('utils', xfp2str=lambda xfp: struct.pack('<I', xfp).hex().upper(), str2xfp=None,
           cleanup_deriv_path=None, keypath_to_str=None, str_to_keypath=str_to_keypath, swab32=None)
    module('constants', MAX_MULTISIG_NAME_LEN=20, PSBT_MAX_SIZE=2 * 1024 * 1024)
    module('errors', Error=types.SimpleNamespace(
        USER_SETTINGS_FULL='full', USER_SETTINGS_SAVE_FAILED='failed', MULTISIG_STORAGE_IDX_ERROR='index'))
    module('ext_settings', SettingsOutOfSpace=type('SettingsOutOfSpace', (Exception,), {}))
    for name in ('public_constants', 'exceptions', 'opcodes'):
        module(name, **runpy.run_path(str(MODULES / (name + '.py'))))
    multisig = module('multisig_wallet')
    # CPython can't compile the await MicroPython allows in from_file(), unused here.
    source = (MODULES / 'multisig_wallet.py').read_text(encoding='utf-8').replace('await spinner_task', 'spinner_task')
    exec(compile(source, 'multisig_wallet.py', 'exec'), multisig.__dict__)
    return types.SimpleNamespace(common=common, se=se, wiped=wiped, MultisigWallet=multisig.MultisigWallet)


def run_task(path, *args, name=None):
    results = []

    async def on_done(*result):
        results.append(result)

    task = runpy.run_path(str(MODULES / 'tasks' / path))[name or path[:-3]]
    asyncio.run(task(on_done, *args))
    assert len(results) == 1
    return results[0][0]


def make_wallet(env, name='Vault'):
    keys = [(MY_XFP, DERIVATION, 'xpub-mine'), (OTHER_XFP, DERIVATION, 'xpub-cosigner')]
    return env.MultisigWallet(name, (2, 2), keys, 'id-1', addr_fmt=AF_P2WSH, deriv=DERIVATION)


def import_wallet(env, name='Vault'):
    # As the import flows do once the user accepts it, then read back from flash.
    assert run_task('save_multisig_wallet_task.py', make_wallet(env, name)) is None
    settings = env.common.settings.current
    settings['multisig'] = json.loads(json.dumps(settings['multisig']))
    return settings['multisig']


def swap_cosigner(record):
    # What someone who rewrites the external flash could do: keep everything, MAC
    # included, but put their own key in place of a cosigner's.
    _, _, xpubs, opts, _, _ = record
    xpubs[1] = (ATTACKER_XFP, 'xpub-attacker')
    return record


def used(env):
    # Every read that decides addresses and signing.
    MultisigWallet = env.MultisigWallet
    paths = make_wallet(env).get_xfp_paths()
    return {
        'iter_wallets': [ms.name for ms in MultisigWallet.iter_wallets()],
        'get_by_idx': getattr(MultisigWallet.get_by_idx(0), 'name', None),
        'get_by_id': getattr(MultisigWallet.get_by_id('id-1'), 'name', None),
        'get_by_xfp': [ms.name for ms in MultisigWallet.get_by_xfp(MY_XFP)],
        'find_match': getattr(MultisigWallet.find_match(2, 2, paths), 'name', None),
        'find_candidates': [ms.name for ms in MultisigWallet.find_candidates(paths)],
    }


NOT_USED = {'iter_wallets': [], 'get_by_idx': None, 'get_by_id': None, 'get_by_xfp': [],
            'find_match': None, 'find_candidates': []}
USED = {'iter_wallets': ['Vault'], 'get_by_idx': 'Vault', 'get_by_id': 'Vault', 'get_by_xfp': ['Vault'],
        'find_match': 'Vault', 'find_candidates': ['Vault']}


def test_fields_are_encoded_apart():
    def encode(fields):
        return b''.join(registration_mac._encode(fields))

    assert encode(['ab', 'c']) != encode(['a', 'bc'])
    assert encode([1]) != encode(['1'])
    assert encode(['a', '']) != encode(['a'])
    with pytest.raises(TypeError):
        encode([1.0])


def test_key_comes_from_the_secure_element_and_is_wiped(env):
    wallet = make_wallet(env)
    with RegistrationKey() as key:
        key.sign(wallet)
        key.sign(wallet)
        derived = key.key
        # One read of the secret for all the MACs, wiped once the key is made from it.
        assert len(env.se.fetched) == 1
        assert env.se.fetched[0] == bytes(len(MAIN_SECRET))
    assert derived in env.wiped
    assert key.key is None


def test_a_blank_seed_makes_no_key(env):
    env.se.fetch = lambda: bytearray(len(MAIN_SECRET))
    with pytest.raises(ValueError), RegistrationKey() as key:
        key.sign(make_wallet(env))


def test_states(env):
    wallet = make_wallet(env)
    with RegistrationKey() as key:
        assert key.state(wallet) == HELD
        key.sign(wallet)
        assert key.state(wallet) == VERIFIED
        for mac in (wallet.mac[:-2] + '00', '', 'not hex', 12):
            wallet.mac = mac
            assert key.state(wallet) == REFUSED


def test_a_failed_seed_read_is_not_a_refusal(env):
    # Telling the user to delete wallets because the Secure Element failed once would
    # do more harm than the error.
    wallet = make_wallet(env)
    wallet.mac = '00' * 32

    def fail():
        raise RuntimeError('SE_FAIL')

    env.se.fetch = fail
    with pytest.raises(RuntimeError), RegistrationKey() as key:
        key.state(wallet)


def test_import_adds_the_mac(env):
    record = import_wallet(env)[0]
    assert record[3]['mac']
    assert env.MultisigWallet.list_states()[0][1] == VERIFIED
    assert used(env) == USED


def test_a_swapped_cosigner_is_refused_everywhere(env):
    swap_cosigner(import_wallet(env)[0])
    assert used(env) == NOT_USED
    ms, state = env.MultisigWallet.get_state_by_idx(0)
    assert state == REFUSED and ms.xpubs[1][0] == ATTACKER_XFP


@pytest.mark.parametrize('change', ['M', 'format', 'network', 'derivation', 'xfp'])
def test_every_field_that_decides_addresses_is_covered(env, change):
    record = import_wallet(env)[0]
    if change == 'M':
        record[1] = (1, 2)
    elif change == 'format':
        record[3]['ft'] = 26
    elif change == 'network':
        record[3]['ch'] = 'TBTC'
    elif change == 'derivation':
        record[3]['pp'] = "m/48'/0'/1'/2'"
    else:
        record[2][1] = (ATTACKER_XFP, record[2][1][1])
    assert env.MultisigWallet.get_state_by_idx(0)[1] == REFUSED


def test_a_wallet_without_a_mac_is_held_back(env):
    # As saved before this check, or by someone who removed the MAC.
    del swap_cosigner(import_wallet(env)[0])[3]['mac']
    assert used(env) == NOT_USED
    assert env.MultisigWallet.get_state_by_idx(0)[1] == HELD


def test_keeping_a_held_wallet_adds_its_mac_in_place(env):
    del import_wallet(env)[0][3]['mac']
    ms, state = env.MultisigWallet.get_state_by_idx(0)
    assert state == HELD
    assert run_task('save_multisig_wallet_task.py', ms) is None
    assert len(env.common.settings.current['multisig']) == 1
    assert used(env) == USED


class Page:
    def __init__(self, text=None, **kwargs):
        # A page with the wallet's details must be read to its end.
        assert 'card_header' not in kwargs or kwargs['require_scroll_to_end']
        Page.shown.append(text)

    async def show(self):
        return True


async def spinner_task(_text, task, args):
    results = []

    async def on_done(*result):
        results.append(result)

    await task(on_done, *args)
    return results[0]


def import_again(env, wallet):
    # ImportMultisigWalletFlow's first page, then the save once the user accepts it.
    states = []
    show_overview = flow_method('import_multisig_wallet_flow.py', 'ImportMultisigWalletFlow', 'show_overview')
    show_overview.__globals__.update(LongTextPage=Page, ErrorPage=Page)
    Page.shown = []
    # Its duplicate check needs the chain modules. The simulator test runs it.
    wallet.format_overview = lambda: ('', False)
    flow = types.SimpleNamespace(ms=wallet, goto=states.append, refuse='refuse', show_details='details')
    asyncio.run(show_overview(flow))
    if states == ['details']:
        assert run_task('save_multisig_wallet_task.py', wallet) is None
    return states


@pytest.mark.parametrize('saved', ['held', 'refused', 'other'])
def test_importing_a_saved_wallet_again(env, saved):
    record = import_wallet(env)[0]
    if saved == 'refused':
        # The wallet as the coordinator has it, but its MAC doesn't match.
        record[3]['mac'] = '00' * 32
    else:
        del record[3]['mac']
    before = json.loads(json.dumps(env.common.settings.current['multisig']))
    # As a PSBT proposes it: its own name, no ID, and the cosigners in another order.
    xpubs = make_wallet(env).xpubs[::-1]
    if saved == 'other':
        xpubs[0] = (ATTACKER_XFP, DERIVATION, 'xpub-attacker')
    states = import_again(env, env.MultisigWallet('PSBT-2-of-2', (2, 2), xpubs, -1, addr_fmt=AF_P2WSH))
    found = [(ms.name, ms.id, ms.my_deriv, state) for ms, state in env.MultisigWallet.list_states()]
    if saved == 'held':
        # Approved in place: one wallet, under its own name and ID.
        assert states == ['details']
        assert found == [('Vault', 'id-1', DERIVATION, VERIFIED)]
    elif saved == 'refused':
        assert states == ['refuse']
        assert env.common.settings.current['multisig'] == before
    else:
        assert states == ['details']
        assert found == [('Vault', 'id-1', DERIVATION, HELD), ('PSBT-2-of-2', -1, None, VERIFIED)]


def test_rename_keeps_the_mac_valid(env):
    import_wallet(env)
    ms = env.MultisigWallet.get_by_idx(0)
    assert run_task('rename_multisig_task.py', ms, 'Renamed') is None
    assert [(ms.name, state) for ms, state in env.MultisigWallet.list_states()] == [('Renamed', VERIFIED)]


@pytest.mark.parametrize('state', [HELD, REFUSED])
def test_held_and_refused_wallets_can_be_deleted(env, state):
    record = import_wallet(env)[0]
    if state == HELD:
        del record[3]['mac']
    else:
        swap_cosigner(record)
    ms, found = env.MultisigWallet.get_state_by_idx(0)
    assert found == state
    assert run_task('delete_multisig_task.py', ms) is None
    assert env.common.settings.current['multisig'] == []


def test_a_passphrase_session_checks_with_the_same_key(env):
    import_wallet(env)
    # Applying a passphrase changes the wallet, not the Secure Element's secret.
    env.common.settings.overrides['bip39_passphrase'] = 'secret'
    assert used(env) == USED


def test_a_temporary_seed_uses_its_own_key(env):
    import_wallet(env)
    main_records = env.common.settings.current['multisig']
    temporary_seed = bytearray(TEMPORARY_SECRET)
    env.common.settings = Settings(temporary_seed=temporary_seed)

    # The main seed's MAC doesn't hold for the temporary seed.
    env.common.settings.current['multisig'] = [list(main_records[0])]
    assert env.MultisigWallet.list_states()[0][1] == REFUSED

    env.common.settings.current['multisig'] = []
    import_wallet(env)
    assert used(env) == USED
    # The Secure Element isn't read, and the temporary seed is left to the settings.
    assert len(env.se.fetched) == 1
    assert temporary_seed == TEMPORARY_SECRET


def policy_registry(env):
    return WalletPolicyRegistry(env.common.settings)


def make_policy(name='Recovery'):
    return MiniscriptPolicy(name, 'BTC', 'wsh(or_d(pk(@0/**),and_v(v:pk(@1/**),older(65535))))',
                            (KEY_INFO, RECOVERY_KEY_INFO), (0,))


def swap_policy_key(record):
    # The record's id is a hash of its contents, so it's recomputed too.
    swapped = MiniscriptPolicy(record['n'], record['net'], record['t'], (record['k'][0], OTHER_POLICY_KEY),
                               tuple(record['o']))
    record.update(k=[key.canonical() for key in swapped.keys], id=swapped.policy_id)
    return swapped.registration_id


def policy_used(env, registration_id):
    registry = policy_registry(env)
    return (getattr(registry.get(registration_id), 'name', None),
            [policy.name for policy in registry.iter_policies()],
            [policy.name for policy in registry.iter_policies('6738736c')])


def test_running_out_of_memory_does_not_refuse_a_policy(env, monkeypatch):
    # A refused one is said to be changed, and only offers to be deleted.
    policy_registry(env).save(make_policy())

    def mac_fields(_self):
        raise MemoryError()

    monkeypatch.setattr(MiniscriptPolicy, 'mac_fields', mac_fields)
    with pytest.raises(MemoryError):
        policy_registry(env).list_states()


def test_policy_registration_adds_the_mac(env):
    policy = make_policy()
    policy_registry(env).save(policy)
    assert env.common.settings.current['wallet_policies'][0]['mac']
    assert policy_used(env, policy.registration_id) == ('Recovery', ['Recovery'], ['Recovery'])


def test_a_swapped_policy_key_is_refused(env):
    policy_registry(env).save(make_policy())
    registration_id = swap_policy_key(env.common.settings.current['wallet_policies'][0])
    assert policy_used(env, registration_id) == (None, [], [])
    assert policy_registry(env).find(registration_id)[1] == REFUSED


def test_a_changed_owned_key_is_refused(env):
    policy_registry(env).save(make_policy())
    env.common.settings.current['wallet_policies'][0]['o'] = [1]
    assert [state for _, state in policy_registry(env).list_states()] == [REFUSED]


def test_a_policy_without_a_mac_is_held_back_until_kept(env):
    policy = make_policy()
    policy_registry(env).save(policy)
    del env.common.settings.current['wallet_policies'][0]['mac']
    assert policy_used(env, policy.registration_id) == (None, [], [])
    held, state = policy_registry(env).find(policy.registration_id)
    assert state == HELD

    policy_registry(env).approve(held)
    assert len(env.common.settings.current['wallet_policies']) == 1
    assert policy_used(env, policy.registration_id) == ('Recovery', ['Recovery'], ['Recovery'])


def import_policy_again(env, monkeypatch, policy):
    # ImportWalletPolicyFlow's save, once the user confirms the import.
    class AutoBackupFlow:
        async def run(self):
            return True

    tasks = types.ModuleType('tasks.wallet_policy_task')
    tasks.__dict__.update(runpy.run_path(str(MODULES / 'tasks' / 'wallet_policy_task.py')))
    monkeypatch.setitem(sys.modules, 'tasks.wallet_policy_task', tasks)
    monkeypatch.setitem(sys.modules, 'pages', types.SimpleNamespace(ErrorPage=Page, SuccessPage=Page))
    monkeypatch.setitem(sys.modules, 'flows', types.SimpleNamespace(AutoBackupFlow=AutoBackupFlow))
    monkeypatch.setattr(sys.modules['utils'], 'spinner_task', spinner_task, raising=False)
    Page.shown = []
    states = []
    flow = types.SimpleNamespace(policy=policy, goto=states.append, set_result=states.append, refuse='refuse',
                                 choose_next_action='next')
    asyncio.run(flow_method('wallet_policy_flow.py', 'ImportWalletPolicyFlow', 'save_policy')(flow))
    return Page.shown, states


@pytest.mark.parametrize('state', [HELD, REFUSED, VERIFIED], ids=['held', 'refused', 'verified'])
def test_importing_a_saved_policy_again(env, monkeypatch, state):
    policy_registry(env).save(make_policy())
    record = env.common.settings.current['wallet_policies'][0]
    if state == HELD:
        del record['mac']
    elif state == REFUSED:
        record['mac'] = '00' * 32
    before = [dict(record)]
    shown, states = import_policy_again(env, monkeypatch, make_policy('Family'))
    if state == HELD:
        # Approved in place, under its own name.
        assert (shown, states) == (['Wallet policy registered'], ['next'])
        assert [(policy.name, found) for policy, found in policy_registry(env).list_states()] == \
            [('Recovery', VERIFIED)]
    else:
        assert (shown, states) == (([], ['refuse']) if state == REFUSED else
                                   (['This wallet policy is already registered.'], [False]))
        assert env.common.settings.current['wallet_policies'] == before


def test_policy_renames_keep_the_mac_valid(env):
    policy = make_policy()
    registry = policy_registry(env)
    registry.save(policy)
    registry.rename(policy.registration_id, 'Family')
    registry.rename_keys(policy.registration_id, ('', 'Sister'))
    registry.rename_key(policy.registration_id, 1, 'Brother')
    renamed = registry.get(policy.registration_id)
    assert (renamed.name, renamed.key_names) == ('Family', ('', 'Brother'))


def test_policy_rename_does_not_approve_a_held_policy(env):
    policy = make_policy()
    policy_registry(env).save(policy)
    del env.common.settings.current['wallet_policies'][0]['mac']
    policy_registry(env).rename(policy.registration_id, 'Family')
    assert policy_registry(env).find(policy.registration_id)[1] == HELD


@pytest.mark.parametrize('state', [HELD, REFUSED])
def test_held_and_refused_policies_can_be_deleted(env, state):
    policy_registry(env).save(make_policy())
    record = env.common.settings.current['wallet_policies'][0]
    if state == HELD:
        del record['mac']
        registration_id = make_policy().registration_id
    else:
        registration_id = swap_policy_key(record)
    assert run_task('wallet_policy_task.py', registration_id, name='delete_wallet_policy_task') is None
    assert env.common.settings.current['wallet_policies'] == []


def test_temporary_seed_policies_use_its_key(env):
    policy = make_policy()
    policy_registry(env).save(policy)
    main_record = dict(env.common.settings.current['wallet_policies'][0])
    env.common.settings = Settings(temporary_seed=bytearray(TEMPORARY_SECRET))
    env.common.settings.current['wallet_policies'] = [main_record]
    assert policy_registry(env).find(policy.registration_id)[1] == REFUSED
