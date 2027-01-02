# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

import gc
import hashlib
import json
import builtins
import os
import sys
import struct
import types

import pytest


MODULES = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
if MODULES not in sys.path:
    sys.path.insert(0, MODULES)

if not hasattr(builtins, 'const'):
    builtins.const = lambda value: value
sys.modules.setdefault('public_constants', types.SimpleNamespace(
    AF_P2SH=8, AF_P2WSH=14, AF_P2WSH_P2SH=26))

from descriptor import append_checksum, split_checksum  # noqa: E402
from policy_errors import (PolicyMismatchError, PolicyParseError,  # noqa: E402
                           PolicyResourceError, PolicyTypeError)
from wallet_policy import (KeyInfo, MAX_ORIGIN_DEPTH, MiniscriptPolicy,  # noqa: E402
                           WalletPolicyRegistry,
                           descriptor_to_policy_template,
                           validate_backup_policy_records)
from policy_transport import (bounded_transport_read,  # noqa: E402
                              decode_address_request,
                              decode_policy_transport,
                              encode_address_response,
                              encode_policy_transport)


XPUB = ('xpub6Br37sWxruYfT8ASpCjVHKGwgdnYFEn98DwiN76i2oyY6fgH1LAPmmDcF46x'
        'jxJr22gw4jmVjTE2E3URMnRPEPYyo1zoPSUba563ESMXCeb')
KEY_INFO = "[6738736c/84'/0'/0']" + XPUB
# Another seed's key, with its own fingerprint.
RECOVERY_KEY_INFO = "[0c1d2e3f/84'/0'/0']" + XPUB.replace(XPUB[-1], '1')
PUBKEY = bytes.fromhex(
    '031b84c5567b126440995d3ed5aaba0565d71e1834604819ff9c17f5e9d5dd078f')


class StubChain:
    ctype = 'BTC'

    @staticmethod
    def p2sh_address(addr_format, witness_script):
        return 'test-address-' + hashlib.sha256(witness_script).hexdigest()[:8]


class MockNode:
    def __init__(self, xpub, depth):
        self.xpub = xpub
        self._depth = depth
        self.path = []

    def depth(self):
        return self._depth

    def derive(self, value, public=False):
        assert public
        self.path.append(value)

    def public_key(self):
        digest = hashlib.sha256((self.xpub + repr(self.path)).encode()).digest()
        return bytes([2 + (digest[0] & 1)]) + digest


class DerivationChain(StubChain):
    @staticmethod
    def deserialize_node(xpub, address_format):
        assert address_format == 8
        return MockNode(xpub, 3)

    @staticmethod
    def serialize_public(node, address_format):
        assert address_format == 8
        return node.xpub


class OwnedNode:
    def __init__(self, xpub):
        self.xpub = xpub


class SettingsOutOfSpace(Exception):
    pass


class MockSettings:
    def __init__(self, maximum=8192 - 32):
        self.current = {'_revision': 1}
        self.max_json_len = maximum

    def check_room(self, key, value, spare):
        if len(json.dumps(dict(self.current, **{key: value}))) > self.max_json_len - spare:
            raise SettingsOutOfSpace

    def get(self, key, default=None):
        return self.current.get(key, default)

    def set(self, key, value):
        self.current[key] = value


def test_multisig_opcode_budget_is_checked_before_registration_and_derivation():
    with pytest.raises(PolicyResourceError, match='201 opcodes'):
        MiniscriptPolicy('Budget', 'BTC', 'wsh(' + 'j' * 50 + ':multi(1,@0/**))',
                         (KEY_INFO,), (0,))

    policy = MiniscriptPolicy('Budget', 'BTC', 'wsh(' + 'j' * 49 + ':multi(1,@0/**))',
                              (KEY_INFO,), (0,))
    result = policy.derive(0, 0, StubChain(), lambda *_: PUBKEY)
    assert result.address.startswith('test-address-')


def make_policy(name='Recovery'):
    return MiniscriptPolicy(
        name,
        'BTC',
        'wsh(or_d(pk(@0/**),and_v(v:pk(@1/**),older(65535))))',
        (KEY_INFO, RECOVERY_KEY_INFO),
        (0,),
    )


def convert_xpub_version(xpub, version):
    alphabet = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'
    number = 0
    for char in xpub:
        number = number * 58 + alphabet.index(char)
    raw = number.to_bytes((number.bit_length() + 7) // 8, 'big')
    raw = b'\0' * (len(xpub) - len(xpub.lstrip('1'))) + raw
    payload = version + raw[4:-4]
    checksum = hashlib.sha256(hashlib.sha256(payload).digest()).digest()[:4]
    number = int.from_bytes(payload + checksum, 'big')
    encoded = ''
    while number:
        number, remainder = divmod(number, 58)
        encoded = alphabet[remainder] + encoded
    return '1' * (len(payload + checksum) - len((payload + checksum).lstrip(b'\0'))) + encoded


def test_descriptor_checksum_is_required_and_verified():
    body = 'wsh(pk(@0/**))'
    checksummed = append_checksum(body)
    assert split_checksum(checksummed) == (body, checksummed[-8:])
    with pytest.raises(ValueError, match='required'):
        split_checksum(body)
    with pytest.raises(ValueError, match='does not match'):
        split_checksum(checksummed[:-1] + ('q' if checksummed[-1] != 'q' else 'p'))


def test_key_information_is_canonical_and_bounded():
    key = KeyInfo.parse(KEY_INFO)
    assert key.fingerprint == '6738736c'
    assert key.path == (0x80000054, 0x80000000, 0x80000000)
    assert key.canonical() == KEY_INFO
    assert KeyInfo.parse(KEY_INFO.replace("'", 'h')).canonical() == KEY_INFO
    with pytest.raises(PolicyParseError):
        KeyInfo.parse('[xyz/0]' + XPUB)
    with pytest.raises(PolicyParseError):
        KeyInfo.parse('[6738736c/00]' + XPUB)


@pytest.mark.parametrize('name', (' Recovery', 'Recovery ', 'Bad\nName', 'Bad\x00Name'))
def test_policy_name_rejects_ambiguous_display_text(name):
    with pytest.raises(PolicyParseError, match='printable ASCII'):
        MiniscriptPolicy(name, 'BTC', 'wsh(pk(@0/**))', (KEY_INFO,), (0,))


def test_full_multipath_descriptor_converts_to_canonical_policy():
    second = KEY_INFO.replace(XPUB[-1], '1')
    full = ('wsh(or_d(pk(' + KEY_INFO + '/<0;1>/*),and_v(v:pk(' +
            second.replace("'", 'H') + '/<0;1>/*),older(65535))))')
    template, keys = descriptor_to_policy_template(append_checksum(full))
    assert template == 'wsh(or_d(pk(@0/<0;1>/*),and_v(v:pk(@1/<0;1>/*),older(65535))))'
    assert keys == (KEY_INFO, second)
    policy = MiniscriptPolicy.from_multipath_descriptor(
        'Imported', 'BTC', append_checksum(full), (0,))
    assert policy.template == template
    assert [key.canonical() for key in policy.keys] == list(keys)


@pytest.mark.parametrize('descriptor', (
    'wsh(pk(' + KEY_INFO + '/0/*))',
    'wsh(pk(' + KEY_INFO + '/<0;0>/*))',
    'wsh(pk(' + KEY_INFO + '/<0;1;2>/*))',
    'sh(wsh(pk(' + KEY_INFO + '/<0;1>/*)))',
))
def test_full_descriptor_converter_rejects_non_bip388_derivation(descriptor):
    with pytest.raises(PolicyParseError):
        descriptor_to_policy_template(append_checksum(descriptor))


def test_policy_id_is_stable_across_rename_but_contents_are_validated():
    policy = make_policy()
    assert policy.policy_id == '570efdc3033926845d0019220f6cb4a8c121f1b51993abddb0d86859bab8721e'
    renamed = policy.rename('Inheritance')
    assert renamed.policy_id == policy.policy_id
    record = policy.serialize()
    assert MiniscriptPolicy.deserialize(record).policy_id == policy.policy_id
    record['t'] = 'wsh(pk(@0/**))'
    with pytest.raises(PolicyParseError):
        MiniscriptPolicy.deserialize(record)


def test_policy_identity_preserves_compact_size_for_long_templates():
    template = 'wsh(' + 'and_v(v:older(16),' * 14 + 'pk(@0/**)' + ')' * 14 + ')'
    assert 253 <= len(template) <= 512
    policy = MiniscriptPolicy('Long template', 'BTC', template, (KEY_INFO,), (0,))
    payload = (b'Passport Wallet Policy\x00\x01\x03BTC' +
               b'\xfd' + struct.pack('<H', len(template)) + template.encode('ascii') +
               b'\x01' + bytes([len(KEY_INFO)]) + KEY_INFO.encode('ascii'))
    assert policy.policy_id == hashlib.sha256(payload).hexdigest()


def test_registration_rejects_unsigned_policy():
    with pytest.raises(PolicyTypeError, match='require a signature'):
        MiniscriptPolicy('Unsigned', 'BTC', 'wsh(or_i(pk(@0/**),older(10)))',
                         (KEY_INFO,), (0,))


@pytest.mark.parametrize('template', (
    'wsh(and_v(v:0,pk(@0/**)))',
    'wsh(and_v(v:pk(@0/**),0))',
    'wsh(andor(0,pk(@0/**),0))',
    'wsh(thresh(2,0,s:pk(@0/**)))',
))
def test_registration_rejects_unsatisfiable_policy(template):
    with pytest.raises(PolicyTypeError, match='can ever be satisfied'):
        MiniscriptPolicy('Unspendable', 'BTC', template, (KEY_INFO,), (0,), registering=True)
    # One registered before the check still loads, and is restored from backups.
    record = MiniscriptPolicy('Unspendable', 'BTC', template, (KEY_INFO,), (0,)).serialize()
    assert MiniscriptPolicy.deserialize(record).template == template


def test_registration_rejects_wrappers_split_across_colons():
    with pytest.raises(PolicyParseError, match='single colon'):
        MiniscriptPolicy('Split', 'BTC', 'wsh(t:v:pk(@0/**))', (KEY_INFO,), (0,),
                         registering=True)
    MiniscriptPolicy('Joined', 'BTC', 'wsh(tv:pk(@0/**))', (KEY_INFO,), (0,), registering=True)
    record = MiniscriptPolicy('Split', 'BTC', 'wsh(t:v:pk(@0/**))', (KEY_INFO,), (0,)).serialize()
    assert MiniscriptPolicy.deserialize(record).name == 'Split'


def test_local_key_names_are_migration_safe_and_do_not_change_policy_identity():
    policy = make_policy()
    legacy_record = policy.serialize()
    assert 'kn' not in legacy_record
    migrated = MiniscriptPolicy.deserialize(legacy_record)
    assert migrated.key_names == ('', '')

    named = migrated.name_keys(('', 'Family Recovery'))
    assert named.policy_id == policy.policy_id
    assert named.serialize()['kn'] == ['', 'Family Recovery']
    assert MiniscriptPolicy.deserialize(named.serialize()).key_names == (
        '', 'Family Recovery')
    with pytest.raises(PolicyParseError, match='printable ASCII'):
        migrated.name_key(1, ' Bad label')


def test_policy_requires_complete_placeholder_vector_in_first_use_order():
    with pytest.raises(PolicyParseError, match='@0, @1 order'):
        MiniscriptPolicy('Bad', 'BTC', 'wsh(multi(1,@1/**,@0/**))',
                         (KEY_INFO, KEY_INFO.replace(XPUB[-1], '1')), (0,))
    with pytest.raises(PolicyParseError, match='every key'):
        MiniscriptPolicy('Bad', 'BTC', 'wsh(pk(@0/**))',
                         (KEY_INFO, KEY_INFO.replace(XPUB[-1], '1')), (0,))


def _policy_keys(template):
    # Passport's key as @0, then a distinct key for every other placeholder.
    count = len({part.split('/')[0] for part in template.split('@')[1:]})
    return (KEY_INFO,) + tuple(KEY_INFO.replace(XPUB[-1], str(n)) for n in range(1, count))


@pytest.mark.parametrize('template', [
    # One path signs with both of Passport's keys.
    'wsh(and_v(v:pk(@0/<0;1>/*),pk(@0/<2;3>/*)))',
    # andor(X, Y, Z) runs X and Y together.
    'wsh(andor(pk(@0/<0;1>/*),pk(@0/<2;3>/*),pk(@1/<0;1>/*)))',
    # The first side of or_d needs both keys by itself.
    'wsh(or_d(multi(2,@0/<0;1>/*,@0/<2;3>/*,@1/<0;1>/*),and_v(v:pk(@1/<2;3>/*),older(10))))',
    # A threshold, and both sides of or_b, can be satisfied together.
    'wsh(thresh(2,pk(@0/<0;1>/*),s:pk(@0/<2;3>/*),s:pk(@1/<0;1>/*)))',
    'wsh(or_b(pk(@0/<0;1>/*),s:pk(@0/<2;3>/*)))',
])
def test_policy_rejects_a_path_needing_two_passport_signatures(template):
    with pytest.raises(PolicyParseError, match='more than one Passport signature'):
        MiniscriptPolicy('Bad', 'BTC', template, _policy_keys(template), (0,))


@pytest.mark.parametrize('template', [
    # Shown as 2 of 3, but the holder of @1 alone could spend.
    'wsh(multi(2,@0/<0;1>/*,@1/<0;1>/*,@1/<2;3>/*))',
    'wsh(thresh(2,pk(@0/<0;1>/*),s:pk(@1/<0;1>/*),s:pk(@1/<2;3>/*)))',
    # In a recovery path only.
    'wsh(or_d(pk(@0/<0;1>/*),and_v(v:multi(2,@1/<0;1>/*,@1/<2;3>/*,@2/<0;1>/*),older(10))))',
    # Beside Passport, which must always sign.
    'wsh(and_v(v:pk(@0/<0;1>/*),multi(2,@1/<0;1>/*,@1/<2;3>/*)))',
])
def test_registration_rejects_a_path_needing_two_signatures_from_a_cosigner(template):
    keys = _policy_keys(template)
    with pytest.raises(PolicyParseError, match='more than one signature from the same key'):
        MiniscriptPolicy('Repeated', 'BTC', template, keys, (0,), registering=True)
    # One registered before the check still loads, and is restored from backups.
    record = MiniscriptPolicy('Repeated', 'BTC', template, keys, (0,)).serialize()
    assert MiniscriptPolicy.deserialize(record).template == template


@pytest.mark.parametrize('transport', ('json', 'descriptor'))
def test_repeated_cosigner_is_refused_at_import_but_restored_from_a_backup(transport):
    # As 2.4.0 registered it, and wrote it in its backups.
    policy = MiniscriptPolicy(
        'Repeated', 'BTC', 'wsh(multi(2,@0/<0;1>/*,@1/<0;1>/*,@1/<2;3>/*))',
        (KEY_INFO, RECOVERY_KEY_INFO), (0,))
    record = json.loads(json.dumps(policy.serialize()))

    data = encode_policy_transport(policy) if transport == 'json' else policy.full_descriptor()
    with pytest.raises(PolicyParseError, match='more than one signature from the same key'):
        decode_policy_transport(
            data, DerivationChain(),
            int.from_bytes(bytes.fromhex('6738736c'), 'little'),
            lambda path: OwnedNode(XPUB))

    assert validate_backup_policy_records(
        [record], '6738736c', lambda path: OwnedNode(XPUB), lambda network: DerivationChain()) == [record]


@pytest.mark.parametrize('template', [
    # Liana's recovery template: the second side of or_d runs only once the first
    # is dissatisfied, which takes no signature.
    'wsh(or_d(multi(2,@0/<0;1>/*,@1/<0;1>/*,@2/<0;1>/*),and_v(v:thresh(1,pkh(@0/<2;3>/*),'
    'a:pkh(@1/<2;3>/*),a:pkh(@2/<2;3>/*)),older(52596))))',
    'wsh(t:or_c(pk(@0/<0;1>/*),and_v(v:pkh(@0/<2;3>/*),v:older(144))))',
    # andor(X, Y, Z) runs Z without Y.
    'wsh(andor(pk(@0/<0;1>/*),older(144),pk(@0/<2;3>/*)))',
    'wsh(or_i(and_v(v:pkh(@0/<2;3>/*),older(52596)),pk(@0/<0;1>/*)))',
    # Another signer in two paths, beside Passport.
    'wsh(or_d(pk(@0/<0;1>/*),or_i(and_v(v:pkh(@1/<0;1>/*),older(144)),'
    'and_v(v:pkh(@1/<2;3>/*),after(840000)))))',
])
def test_policy_accepts_a_key_once_in_each_path(template):
    policy = MiniscriptPolicy('Recovery', 'BTC', template, _policy_keys(template), (0,),
                              registering=True)
    assert policy.owned_key_indexes == (0,)


@pytest.mark.parametrize('fixture_name', ['liana-multisig-policy.txt', 'liana-recovery-policy.txt'])
def test_liana_policies_allow_owned_xpub_in_exclusive_paths(fixture_name):
    fixture = os.path.join(os.path.dirname(__file__), 'fixtures', fixture_name)
    with open(fixture, 'r', encoding='ascii') as source:
        descriptor = source.read().strip()

    class LianaChain(DerivationChain):
        ctype = 'TBTC'

        @staticmethod
        def deserialize_node(xpub, address_format):
            assert address_format == 8
            return MockNode(xpub, 4)

    chain = LianaChain()
    my_xfp = int.from_bytes(bytes.fromhex('9f141cf0'), 'little')
    owned_xpub = descriptor.split(']', 1)[1].split('/', 1)[0]
    policy = decode_policy_transport(
        descriptor, chain, my_xfp, lambda path: OwnedNode(owned_xpub),
        default_name='Liana Multisig')
    assert policy.name == 'Liana Multisig'
    review_pages = policy.format_review_pages()
    assert review_pages
    assert any('Passport' in page for page in review_pages)

    derived, expected_paths, expected_indexes = policy._derive_with_paths(
        0, 12, chain)
    plan = policy.make_spend_plan(
        3, expected_paths, derived.script_pubkey, derived.witness_script,
        chain, my_xfp, 1)
    owned_pubkeys = tuple(
        pubkey for pubkey, key_index in expected_indexes.items()
        if key_index == policy.owned_key_indexes[0])
    assert set(plan.expected_pubkeys) == set(owned_pubkeys)
    assert len(plan.expected_pubkeys) == 2
    assert {path[-2] for path in plan.owned_key_paths} == {0, 2}
    assert plan.assert_p2wsh_scope(
        3, expected_paths, derived.script_pubkey, derived.witness_script, 1,
        set(owned_pubkeys))

    already_signed = {owned_pubkeys[0]}
    assert plan.assert_p2wsh_scope(
        3, expected_paths, derived.script_pubkey, derived.witness_script, 1,
        set(owned_pubkeys) - already_signed, already_signed)


def test_policy_derivation_and_exact_script_matching():
    policy = MiniscriptPolicy('Simple', 'BTC', 'wsh(pk(@0/**))', (KEY_INFO,), (0,))
    chain = StubChain()
    derived = policy.derive(0, 7, chain, lambda *_: PUBKEY)
    assert derived.witness_script == bytes.fromhex(
        '21031b84c5567b126440995d3ed5aaba0565d71e1834604819ff9c17f5e9d5dd078fac')
    assert derived.script_pubkey == b'\x00\x20' + hashlib.sha256(derived.witness_script).digest()
    assert policy.match_scripts(0, 7, chain, derived.script_pubkey,
                                derived.witness_script, lambda *_: PUBKEY) is not None
    with pytest.raises(PolicyMismatchError, match='UTXO'):
        policy.match_scripts(0, 7, chain, bytes(34), derived.witness_script,
                             lambda *_: PUBKEY)
    with pytest.raises(PolicyMismatchError, match='witness'):
        policy.match_scripts(0, 7, chain, derived.script_pubkey, b'wrong',
                             lambda *_: PUBKEY)


def test_derivation_refuses_a_key_and_its_negation():
    class NegatingChain(DerivationChain):
        @staticmethod
        def deserialize_node(xpub, address_format):
            node = MockNode(XPUB, 3)
            if xpub != XPUB:
                derived = node.public_key
                node.public_key = lambda: bytes([derived()[0] ^ 1]) + derived()[1:]
            return node

    policy = MiniscriptPolicy('Vault', 'BTC', 'wsh(multi(2,@0/**,@1/**))',
                              (KEY_INFO, RECOVERY_KEY_INFO), (0,))
    with pytest.raises(PolicyMismatchError, match='repeated public key'):
        policy._derive_with_paths(0, 7, NegatingChain())


def test_psbt_derivations_produce_immutable_spend_plan():
    policy = make_policy()
    chain = DerivationChain()
    derived, expected_paths, _ = policy._derive_with_paths(0, 12, chain)
    plan = policy.make_spend_plan(3, expected_paths, derived.script_pubkey,
                                  derived.witness_script, chain,
                                  int.from_bytes(bytes.fromhex('6738736c'), 'little'), 1)
    assert plan.policy_id == policy.policy_id
    assert plan.input_index == 3
    assert plan.branch == 0
    assert plan.address_index == 12
    assert plan.script_context == 'p2wsh'
    assert plan.timelocks == (('older', 65535),)
    assert plan.expected_pubkey in expected_paths

    # A registered policy can safely reconstruct a change output's witness
    # script when a coordinator omits PSBT_OUT_WITNESS_SCRIPT.  The complete
    # derivation map and scriptPubKey must still match exactly.
    matched, matched_paths, _ = policy.match_derivations(
        expected_paths, derived.script_pubkey, None, chain,
        int.from_bytes(bytes.fromhex('6738736c'), 'little'))
    assert matched.witness_script == derived.witness_script
    assert matched_paths == expected_paths

    with pytest.raises(PolicyMismatchError, match='do not match'):
        policy.match_derivations(
            expected_paths, bytes(34), None, chain,
            int.from_bytes(bytes.fromhex('6738736c'), 'little'))

    wrong_paths = dict(expected_paths)
    wrong_key = next(iter(wrong_paths))
    wrong_paths[wrong_key] = list(wrong_paths[wrong_key][:-1]) + [13]
    with pytest.raises(PolicyMismatchError, match='do not match'):
        policy.make_spend_plan(3, wrong_paths, derived.script_pubkey,
                               derived.witness_script, chain,
                               int.from_bytes(bytes.fromhex('6738736c'), 'little'), 1)
    with pytest.raises(PolicyMismatchError, match='do not match'):
        policy.match_derivations(
            wrong_paths, derived.script_pubkey, None, chain,
            int.from_bytes(bytes.fromhex('6738736c'), 'little'))


def test_spend_plan_rejects_non_all_sighash():
    policy = make_policy()
    with pytest.raises(PolicyMismatchError, match='SIGHASH_ALL'):
        policy.make_spend_plan(0, {}, bytes(34), b'', DerivationChain(),
                               int.from_bytes(bytes.fromhex('6738736c'), 'little'), 0)


def test_network_mismatch_fails_closed():
    policy = MiniscriptPolicy('Simple', 'TBTC', 'wsh(pk(@0/**))', (KEY_INFO,), (0,))
    with pytest.raises(PolicyMismatchError, match='network'):
        policy.derive(0, 0, StubChain(), lambda *_: PUBKEY)


def test_relative_timelock_rejects_values_that_consensus_would_mask():
    with pytest.raises(PolicyTypeError, match='BIP68 relative timelock limit'):
        MiniscriptPolicy(
            'Too Long', 'BTC',
            'wsh(or_d(pk(@0/**),and_v(v:pk(@1/**),older(78894))))',
            (KEY_INFO, KEY_INFO.replace(XPUB[-1], '1')), (0,))


@pytest.fixture
def seed(monkeypatch):
    # The registry adds each policy's MAC with a key from the seed.
    monkeypatch.setitem(sys.modules, 'common', types.SimpleNamespace(
        pa=types.SimpleNamespace(fetch=lambda: bytearray(range(1, 73)))))


def test_record_length_is_that_of_its_json():
    policy = make_policy()
    single = MiniscriptPolicy('A "quoted" \\ name', 'BTC', 'wsh(pk(@0/**))', (KEY_INFO,), (0,))
    for item in (policy, policy.name_keys(('', 'Family "Recovery"')), single):
        assert item._record_length() == len(json.dumps(item.serialize()))
        item.mac = '00' * 32
        assert item._record_length() == len(json.dumps(item.serialize()))


@pytest.mark.usefixtures('seed')
def test_registry_validates_records_and_quarantines_corruption():
    settings = MockSettings()
    registry = WalletPolicyRegistry(settings)
    policy = make_policy()
    registry.save(policy)
    assert registry.get(policy.registration_id).name == policy.name
    with pytest.raises(PolicyParseError, match='already'):
        registry.save(policy)

    settings.current['wallet_policies'].append({'v': 99})
    assert [item.policy_id for item in registry.iter_policies()] == [policy.policy_id]
    assert len(registry.invalid_records) == 1

    registry.rename(policy.registration_id, 'New Name')
    assert registry.get(policy.registration_id).name == 'New Name'
    registry.rename_keys(policy.registration_id, ('', 'Family Recovery'))
    assert registry.get(policy.registration_id).key_names == ('', 'Family Recovery')
    registry.delete(policy.registration_id)
    assert registry.get(policy.registration_id) is None


@pytest.mark.usefixtures('seed')
def test_policies_are_checked_one_at_a_time(monkeypatch):
    from registration_mac import VERIFIED
    settings = MockSettings()
    registry = WalletPolicyRegistry(settings)
    ids = []
    for number in range(1, 4):
        policy = MiniscriptPolicy('Vault {}'.format(number), 'BTC',
                                  'wsh(or_d(pk(@0/**),and_v(v:pk(@1/**),older({}))))'.format(number),
                                  (KEY_INFO, RECOVERY_KEY_INFO), (0,))
        registry.save(policy)
        ids.append(policy.registration_id)
    # Between the others, one of another seed.
    registry.save(MiniscriptPolicy('Other seed', 'BTC', policy.template, (RECOVERY_KEY_INFO, KEY_INFO), (0,)))
    settings.current['wallet_policies'].insert(1, settings.current['wallet_policies'].pop())
    del policy
    seen = []

    def in_memory():
        return sum(isinstance(item, MiniscriptPolicy) for item in gc.get_objects())

    gc.collect()
    others = in_memory()
    deserialize = MiniscriptPolicy.deserialize

    def load(record):
        assert in_memory() == others
        return deserialize(record)

    def use(policy, state):
        assert in_memory() == others + 1
        assert state == VERIFIED
        seen.append(policy.name)

    with monkeypatch.context() as patch:
        patch.setattr(MiniscriptPolicy, 'deserialize', load)
        registry.for_each(use)
        assert seen == ['Vault 1', 'Other seed', 'Vault 2', 'Vault 3']
        seen.clear()
        registry.for_each(use, '6738736c')
    assert seen == ['Vault 1', 'Vault 2', 'Vault 3']
    # Looking one up doesn't check the others.
    settings.current['wallet_policies'][0]['t'] = 'not a policy'
    assert registry.find(ids[1])[0].name == registry.get(ids[1]).name == 'Vault 2'
    assert registry.invalid_records == []
    assert registry.find(ids[0]) == (None, None)
    assert len(registry.invalid_records) == 1


@pytest.mark.usefixtures('seed')
def test_no_registration_id_finds_no_policy():
    registry = WalletPolicyRegistry(MockSettings())
    registry.save(make_policy())
    assert registry.get(None) is None
    assert registry.find(None) == (None, None)


@pytest.mark.usefixtures('seed')
def test_registry_preserves_settings_headroom():
    settings = MockSettings(maximum=900)
    registry = WalletPolicyRegistry(settings)
    with pytest.raises(SettingsOutOfSpace):
        registry.save(make_policy())
    assert settings.get('wallet_policies') is None


@pytest.mark.usefixtures('seed')
def test_saved_policies_can_use_the_settings_headroom():
    settings = MockSettings()
    registry = WalletPolicyRegistry(settings)
    policy = make_policy()
    registry.save(policy)
    registry.save(MiniscriptPolicy('Other', 'BTC', 'wsh(pk(@0/**))', (KEY_INFO,), (0,)))
    # Full, and still full with one policy less.
    settings.max_json_len = 0
    registry.rename(policy.registration_id, 'New Name')
    registry.rename_keys(policy.registration_id, ('', 'Family Recovery'))
    registry.approve(registry.get(policy.registration_id))
    saved = registry.get(policy.registration_id)
    assert (saved.name, saved.key_names) == ('New Name', ('', 'Family Recovery'))
    registry.delete(policy.registration_id)
    assert registry.get(policy.registration_id) is None


def test_backup_restore_validates_each_policy_on_its_declared_network():
    tpub = convert_xpub_version(XPUB, bytes.fromhex('043587cf'))
    mainnet = MiniscriptPolicy(
        'Mainnet', 'BTC', 'wsh(pk(@0/**))', (KEY_INFO,), (0,))
    testnet_key = "[6738736c/84'/1'/0']" + tpub
    testnet = MiniscriptPolicy(
        'Testnet', 'TBTC', 'wsh(pk(@0/**))', (testnet_key,), (0,))

    class TestnetChain(DerivationChain):
        ctype = 'TBTC'

    selected_networks = []

    def chain_lookup(network):
        selected_networks.append(network)
        return DerivationChain() if network == 'BTC' else TestnetChain()

    def derive_node(path):
        coin_type = path[1] & 0x7fffffff
        return OwnedNode(XPUB if coin_type == 0 else tpub)

    restored = validate_backup_policy_records(
        [mainnet.serialize(), testnet.serialize()], '6738736c', derive_node,
        chain_lookup)

    assert selected_networks == ['BTC', 'TBTC']
    assert [record['net'] for record in restored] == ['BTC', 'TBTC']


def test_policy_transport_round_trip_rediscovers_owned_key():
    policy = make_policy()
    encoded = encode_policy_transport(policy)
    decoded = decode_policy_transport(
        encoded, DerivationChain(),
        int.from_bytes(bytes.fromhex('6738736c'), 'little'),
        lambda path: OwnedNode(XPUB))
    assert decoded.policy_id == policy.policy_id
    assert decoded.name == policy.name
    assert decoded.owned_key_indexes == (0,)


@pytest.mark.parametrize('owned', (0, 1))
@pytest.mark.parametrize('transport', ('json', 'descriptor'))
def test_policy_import_rejects_another_key_claiming_passports_fingerprint(owned, transport):
    # Another seed's xpub under Passport's fingerprint: the review would show it
    # as a second Passport key.
    impostor = RECOVERY_KEY_INFO.replace('0c1d2e3f', '6738736c')
    keys = (KEY_INFO, impostor) if owned == 0 else (impostor, KEY_INFO)
    policy = MiniscriptPolicy(
        'Inheritance', 'BTC', 'wsh(or_d(pk(@0/**),and_v(v:pk(@1/**),older(65535))))',
        keys, (owned,))
    data = encode_policy_transport(policy) if transport == 'json' else policy.full_descriptor()
    with pytest.raises(PolicyMismatchError, match="claims this Passport's fingerprint"):
        decode_policy_transport(
            data, DerivationChain(),
            int.from_bytes(bytes.fromhex('6738736c'), 'little'),
            lambda path: OwnedNode(XPUB))


def test_policy_import_allows_other_keys_to_share_a_fingerprint():
    # Liana 1.x gave a signer used in two spending paths one xpub per path.
    second_account = "[0c1d2e3f/84'/0'/1']" + XPUB.replace(XPUB[-1], '2')
    policy = MiniscriptPolicy(
        'Inheritance', 'BTC',
        'wsh(or_d(pk(@0/**),or_i(and_v(v:pk(@1/**),older(52560)),'
        'and_v(v:pk(@2/**),older(65535)))))',
        (KEY_INFO, RECOVERY_KEY_INFO, second_account), (0,))
    decoded = decode_policy_transport(
        encode_policy_transport(policy), DerivationChain(),
        int.from_bytes(bytes.fromhex('6738736c'), 'little'),
        lambda path: OwnedNode(XPUB))
    assert decoded.owned_key_indexes == (0,)


def test_policy_import_applies_the_registration_checks():
    policy = MiniscriptPolicy('Unspendable', 'BTC', 'wsh(and_v(v:pk(@0/**),0))',
                              (KEY_INFO,), (0,))
    with pytest.raises(PolicyTypeError, match='can ever be satisfied'):
        decode_policy_transport(
            encode_policy_transport(policy), DerivationChain(),
            int.from_bytes(bytes.fromhex('6738736c'), 'little'),
            lambda path: OwnedNode(XPUB))


@pytest.mark.parametrize('transport', ('descriptor', 'missing-name', 'empty-name'))
def test_unnamed_policy_import_uses_descriptor_checksum(transport):
    policy = make_policy()
    if transport == 'descriptor':
        data = policy.full_descriptor()
    else:
        envelope = json.loads(encode_policy_transport(policy))
        if transport == 'missing-name':
            del envelope['name']
        else:
            envelope['name'] = ''
        data = json.dumps(envelope)
    decoded = decode_policy_transport(
        data, DerivationChain(),
        int.from_bytes(bytes.fromhex('6738736c'), 'little'),
        lambda path: OwnedNode(XPUB))
    assert decoded.name == decoded.descriptor_check() == policy.descriptor_check()
    assert decoded.policy_id == policy.policy_id


def test_policy_transport_accepts_ur_bytearray():
    policy = make_policy()
    encoded = bytearray(encode_policy_transport(policy), 'utf-8')
    decoded = decode_policy_transport(
        encoded, DerivationChain(),
        int.from_bytes(bytes.fromhex('6738736c'), 'little'),
        lambda path: OwnedNode(XPUB))
    assert decoded.policy_id == policy.policy_id


def test_policy_transport_rejects_tampered_identity():
    policy = make_policy()
    encoded = encode_policy_transport(policy).replace(policy.policy_id, '00' * 32)
    with pytest.raises(PolicyParseError, match='identity'):
        decode_policy_transport(
            encoded, DerivationChain(),
            int.from_bytes(bytes.fromhex('6738736c'), 'little'),
            lambda path: OwnedNode(XPUB))


def test_raw_descriptor_reports_testnet_mismatch_before_key_ownership():
    tpub = convert_xpub_version(XPUB, bytes.fromhex('043587cf'))
    descriptor = append_checksum('wsh(pk({}/**))'.format(
        KEY_INFO.replace(XPUB, tpub).replace("/84'/0'/0'", "/84'/1'/0'")))
    with pytest.raises(PolicyMismatchError, match='Bitcoin Testnet.*Switch Passport'):
        decode_policy_transport(
            descriptor, DerivationChain(),
            int.from_bytes(bytes.fromhex('6738736c'), 'little'),
            lambda path: (_ for _ in ()).throw(AssertionError('ownership ran first')))


def test_transport_does_not_treat_local_signer_names_as_coordinator_data():
    policy = make_policy().name_keys(('', 'Family Recovery'))
    encoded = encode_policy_transport(policy)
    assert 'Family Recovery' not in encoded


def test_address_request_derives_independently_and_response_is_bound():
    import json
    policy = make_policy()
    registry = types.SimpleNamespace(get=lambda registration_id:
                                     policy if registration_id == policy.registration_id else None)
    request = {
        'format': 'passport-address-verification',
        'version': 1,
        'network': 'BTC',
        'policy_id': policy.policy_id,
        'descriptor_checksum': policy.descriptor_check().lower(),
        'branch': 0,
        'index': 7,
    }
    decoded, selected, address = decode_address_request(
        bytearray(json.dumps(request), 'utf-8'), DerivationChain(), registry,
        policy.registration_id)
    assert selected is policy
    assert address.startswith('test-address-')
    response = json.loads(encode_address_response(decoded, address, '6738736c'))
    assert response['address'] == address
    assert response['branch'] == 0
    assert response['index'] == 7
    assert response['policy_id'] == policy.policy_id
    assert response['fingerprint'] == '6738736c'

    request['index'] = True
    with pytest.raises(PolicyParseError, match='index'):
        decode_address_request(json.dumps(request), DerivationChain(), registry, policy.registration_id)
    with pytest.raises(PolicyMismatchError, match='not registered'):
        decode_address_request(json.dumps(request), DerivationChain(), registry, 'other')
    request['policy_id'] = 'other'
    with pytest.raises(PolicyMismatchError, match='different wallet policy'):
        decode_address_request(json.dumps(request), DerivationChain(), registry, policy.registration_id)


@pytest.mark.parametrize('size', [0, 59, 4096, 4097, 8192])
def test_policy_microsd_read_is_bounded_before_json_decode(size):
    import io
    asked = []

    class File(io.BytesIO):
        def read(self, count=-1):
            asked.append(count)
            return super().read(count)

    assert bounded_transport_read(File(b'x' * size)) == b'x' * min(size, 4097)
    # MicroPython takes all it's asked for in one piece, so a small file must not ask for the limit.
    assert asked == [min(size, 4097)]


def test_key_origin_depth_bound():
    at_limit = KeyInfo.parse('[6738736c' + '/0' * MAX_ORIGIN_DEPTH + ']' + XPUB)
    assert len(at_limit.path) == MAX_ORIGIN_DEPTH
    with pytest.raises(PolicyResourceError) as raised:
        KeyInfo.parse('[6738736c' + '/0' * (MAX_ORIGIN_DEPTH + 1) + ']' + XPUB)
    assert str(MAX_ORIGIN_DEPTH) in str(raised.value)


@pytest.mark.parametrize('field', ['name', 'network', 'template'])
@pytest.mark.parametrize('value', [None, 0, [], {}])
def test_transport_field_types_rejected_before_derivation(field, value):
    envelope = dict(format='passport-wallet-policy', version=1, name='Test', network='BTC',
                    template='wsh(pk(@0/**))', keys=[KEY_INFO])
    envelope[field] = value

    def derive(path):
        pytest.fail('Malformed transport reached key derivation')

    with pytest.raises(PolicyParseError):
        decode_policy_transport(json.dumps(envelope), StubChain(), 0, derive)
