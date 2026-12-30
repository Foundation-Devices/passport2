# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Taproot wallet policies as Liana writes them: registration rules, and addresses
# checked against embit, an independent descriptor implementation.

import builtins
import hashlib
import os
import sys
import types

import pytest

MODULES = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
if MODULES not in sys.path:
    sys.path.insert(0, MODULES)

if not hasattr(builtins, 'const'):
    builtins.const = lambda value: value
sys.modules.setdefault('public_constants', types.SimpleNamespace(
    AF_P2SH=8, AF_P2WSH=14, AF_P2WSH_P2SH=26))

from embit import bip32, ec  # noqa: E402
from embit.descriptor import Descriptor  # noqa: E402
from embit.networks import NETWORKS  # noqa: E402
from embit.script import Script  # noqa: E402

import host_taproot  # noqa: E402
from policy_errors import (PolicyMismatchError, PolicyParseError, PolicyResourceError,  # noqa: E402
                           PolicyTypeError)
from wallet_policy import (MiniscriptPolicy, NUMS_PUBLIC_KEY, _tap_tree_merkle_root,  # noqa: E402
                           format_policy_descriptor)
from test_wallet_policy_flows import authorization_pages  # noqa: E402

NET = NETWORKS['test']


def account(seed_byte):
    root = bip32.HDKey.from_seed(bytes([seed_byte]) * 32, version=NET['xprv'])
    xpub = root.derive("m/48h/1h/0h/2h").to_public().to_base58(version=NET['xpub'])
    return "[{}/48'/1'/0'/2']{}".format(root.my_fingerprint.hex(), xpub)


A, B, C, D = (account(seed) for seed in (0x11, 0x22, 0x33, 0x44))
ABANDON = ("[73c5da0a/48'/1'/0'/2']tpubDFH9dgzveyD8zTbPUFuLrGmCydNvxehyNdUXKJAQN8x4aZ4j6UZqG"
           'fnqFrD4NqyaTVGKbvEW54tsvPTK2UoSbCC1PJY8iCNiwTL3RWZEheQ')
# Liana's unspendable internal key, from its tests: an xpub of BIP341's point H,
# without an origin.
NUMS = ('tpubD6NzVbkrYhZ4YdBUPkUhDYj6Sd1QK8vgiCf5RwHnAnSNK5ozemAZzPTYZbgQq4diod7oxFJJY'
        'Ga8FNRHzRo7URkixzQTuudh38xRRdSc4Hu')

# Liana's Taproot templates: (template, keys, Passport's key index).
SHAPES = {
    'inheritance, Passport the owner': (
        'tr(@0/<0;1>/*,and_v(v:pk(@1/<0;1>/*),older(52596)))', (A, B), 0),
    'inheritance, Passport the heir': (
        'tr(@0/<0;1>/*,and_v(v:pk(@1/<0;1>/*),older(52596)))', (A, B), 1),
    'multisig with a recovery key': (
        'tr(@0/<0;1>/*,{multi_a(2,@1/<0;1>/*,@2/<0;1>/*),'
        'and_v(v:pk(@1/<2;3>/*),older(52596))})', (NUMS, A, B), 1),
    'decaying multisig': (
        'tr(@0/<0;1>/*,{multi_a(2,@1/<0;1>/*,@2/<0;1>/*,@3/<0;1>/*),'
        'and_v(v:multi_a(1,@1/<2;3>/*,@2/<2;3>/*,@3/<2;3>/*),older(52596))})',
        (NUMS, A, B, C), 1),
    'expanding multisig': (
        'tr(@0/<0;1>/*,{multi_a(2,@1/<0;1>/*,@2/<0;1>/*),'
        'and_v(v:multi_a(2,@1/<2;3>/*,@2/<2;3>/*,@3/<0;1>/*),older(52596))})',
        (NUMS, A, B, D), 1),
    'Passport in the key path and a recovery leaf': (
        'tr(@0/<0;1>/*,{and_v(v:pk(@1/<0;1>/*),older(52596)),'
        'and_v(v:pk(@0/<2;3>/*),older(65535))})', (A, B), 0),
}


class Node:
    def __init__(self, key):
        self.key = key

    def depth(self):
        return self.key.depth

    def derive(self, index, public=False):
        self.key = self.key.derive([index])

    def public_key(self):
        return self.key.key.sec()


class Chain:
    ctype = 'TBTC'

    @staticmethod
    def deserialize_node(xpub, address_format):
        return Node(bip32.HDKey.from_string(xpub))

    @staticmethod
    def render_address(script):
        return Script(script).address(NET)


@pytest.fixture(autouse=True)
def host_taproot_module(monkeypatch):
    monkeypatch.setitem(sys.modules, 'taproot', host_taproot)


def policy(name):
    template, keys, owned = SHAPES[name]
    return MiniscriptPolicy('Liana', 'TBTC', template, keys, (owned,))


@pytest.mark.parametrize('name', sorted(SHAPES))
def test_liana_taproot_shapes_register(name):
    registered = policy(name)
    assert registered.context == 'tr'
    assert registered.validate_extended_keys(Chain())


@pytest.mark.parametrize('name', sorted(SHAPES))
@pytest.mark.parametrize('branch, index', [(0, 0), (1, 0), (0, 7), (1, 21)])
def test_taproot_address_matches_embit(name, branch, index):
    registered = policy(name)
    derived = registered.derive(branch, index, Chain())
    descriptor = format_policy_descriptor(registered.template, registered.keys)
    expected = Descriptor.from_string(descriptor).derive(index, branch_index=branch)
    assert derived.script_pubkey == expected.script_pubkey().data
    assert derived.address == expected.script_pubkey().address(NET)

    # Each control block leads from its leaf to the merkle root, and its parity bit
    # is the output key's.
    parity, output_key = host_taproot.tweak_internal_key(derived.internal_key, derived.merkle_root)
    assert derived.script_pubkey == b'\x51\x20' + output_key
    for leaf in derived.leaves:
        assert leaf.control_block[0] == 0xc0 | parity
        assert leaf.control_block[1:33] == derived.internal_key
        node = leaf.leaf_hash
        path = leaf.control_block[33:]
        for at in range(0, len(path), 32):
            sibling = path[at:at + 32]
            node = host_taproot.tagged_hash('TapBranch', min(node, sibling) + max(node, sibling))
        assert node == derived.merkle_root


def test_nums_key_is_bip341_h():
    node = Chain.deserialize_node(NUMS, 8)
    assert node.public_key() == NUMS_PUBLIC_KEY


@pytest.mark.parametrize('template, keys, owned, error, message', [
    # A tree is required: tr(KEY) alone is BIP86 single-sig.
    ('tr(@0/<0;1>/*)', (A,), 0, PolicyParseError, r'tr\(KEY,TREE\)'),
    # Passport twice in one leaf.
    ('tr(@0/<0;1>/*,multi_a(2,@1/<0;1>/*,@1/<2;3>/*))', (NUMS, A), 1, PolicyParseError,
     'more than one Passport signature'),
    # Another signer twice in one leaf.
    ('tr(@0/<0;1>/*,multi_a(2,@1/<0;1>/*,@2/<0;1>/*,@2/<2;3>/*))', (NUMS, A, B), 1, PolicyParseError,
     'more than one signature from the same key'),
    # One key's <M;N> steps overlap across leaves.
    ('tr(@0/<0;1>/*,{pk(@1/<0;1>/*),pk(@1/<1;2>/*)})', (NUMS, A), 1, PolicyTypeError,
     'overlap'),
    # The same key expression in two leaves.
    ('tr(@0/<0;1>/*,{pk(@1/<0;1>/*),and_v(v:pk(@1/<0;1>/*),older(10))})', (NUMS, A), 1,
     PolicyTypeError, 'repeated'),
    # A key without its origin anywhere but the internal key.
    ('tr(@0/<0;1>/*,pk(@1/<0;1>/*))', (A, NUMS), 0, PolicyParseError, 'without its origin'),
    # Passport's own key without its origin.
    ('tr(@0/<0;1>/*,pk(@1/<0;1>/*))', (NUMS, A), 0, PolicyParseError, 'needs its origin'),
    # P2WSH's multi has no place in Tapscript.
    ('tr(@0/<0;1>/*,multi(2,@1/<0;1>/*,@2/<0;1>/*))', (NUMS, A, B), 1, PolicyTypeError,
     'only valid in P2WSH'),
    ('tr(@0/<0;1>/*,{pk(@1/<0;1>/*),pk(@2/<0;1>/*)', (NUMS, A, B), 1, PolicyParseError,
     r'tr\(KEY,TREE\)'),
    # Wrappers split across colons, which Bitcoin Core refuses.
    ('tr(@0/<0;1>/*,t:v:pk(@1/<0;1>/*))', (NUMS, A), 1, PolicyParseError, 'single colon'),
    # A branch of the tree needs two children.
    ('tr(@0/<0;1>/*,{pk(@1/<0;1>/*)})', (NUMS, A), 1, PolicyParseError, 'malformed'),
    ('tr(@0/<0;1>/*,{pk(@1/<0;1>/*),})', (NUMS, A), 1, PolicyParseError, 'malformed'),
])
def test_taproot_policies_refused(template, keys, owned, error, message):
    with pytest.raises(error, match=message):
        MiniscriptPolicy('Liana', 'TBTC', template, keys, (owned,))


def test_taproot_policy_needs_a_path_that_can_be_satisfied():
    dead = 'and_v(v:pk(@1/<0;1>/*),0)'
    # The unspendable key leaves only the leaves, and this one can never be satisfied.
    with pytest.raises(PolicyTypeError, match='can ever be satisfied'):
        MiniscriptPolicy('Liana', 'TBTC', 'tr(@0/<0;1>/*,' + dead + ')', (NUMS, A), (1,))
    # A dead leaf beside one that spends is accepted, as a dead P2WSH branch is, and so
    # is one under an internal key that spends through the key path.
    MiniscriptPolicy('Liana', 'TBTC', 'tr(@0/<0;1>/*,{' + dead + ',pk(@2/<0;1>/*)})',
                     (NUMS, A, B), (1,))
    MiniscriptPolicy('Liana', 'TBTC', 'tr(@0/<0;1>/*,' + dead + ')', (A, B), (0,))


def test_taproot_tree_is_bounded():
    leaves = ['pk(@{}/<0;1>/*)'.format(index) for index in range(1, 10)]
    tree = leaves[-1]
    for leaf in reversed(leaves[:-1]):
        tree = '{' + leaf + ',' + tree + '}'
    keys = (NUMS,) + tuple(account(0x50 + index) for index in range(1, 10))
    with pytest.raises(PolicyResourceError, match='depth|leaves'):
        MiniscriptPolicy('Liana', 'TBTC', 'tr(@0/<0;1>/*,' + tree + ')', keys, (1,))

    balanced = '{{{pk(@1/<0;1>/*),pk(@2/<0;1>/*)},{pk(@3/<0;1>/*),pk(@4/<0;1>/*)}},' \
               '{{pk(@5/<0;1>/*),pk(@6/<0;1>/*)},{pk(@7/<0;1>/*),{pk(@8/<0;1>/*),pk(@9/<0;1>/*)}}}}'
    with pytest.raises(PolicyResourceError, match='more than 8 leaves'):
        MiniscriptPolicy('Liana', 'TBTC', 'tr(@0/<0;1>/*,' + balanced + ')', keys, (1,))


def test_internal_key_without_origin_must_be_nums():
    # Structurally fine, but the origin-less key isn't BIP341's H.
    bare_b = B.split(']', 1)[1]
    registered = MiniscriptPolicy('Liana', 'TBTC', 'tr(@0/<0;1>/*,pk(@1/<0;1>/*))',
                                  (bare_b, A), (1,))
    with pytest.raises(PolicyParseError, match='unspendable NUMS key'):
        registered.validate_extended_keys(Chain())


def negation(key_info, fingerprint):
    # The key's point negated, under another fingerprint and chain code. The holder
    # of the key's private key holds this one's too.
    origin, xpub = key_info[1:].split(']')
    key = bip32.HDKey.from_string(xpub)
    sec = key.key.sec()
    negated = bip32.HDKey(ec.PublicKey.parse(bytes([sec[0] ^ 1]) + sec[1:]),
                          hashlib.sha256(sec).digest(), version=key.version, depth=key.depth,
                          fingerprint=key.fingerprint, child_number=key.child_number)
    return '[{}{}]{}'.format(fingerprint, origin[8:], negated.to_base58())


@pytest.mark.parametrize('template', [
    'wsh(multi(2,@0/<0;1>/*,@1/<0;1>/*,@2/<0;1>/*))',
    'tr(@0/<0;1>/*,multi_a(2,@1/<0;1>/*,@2/<0;1>/*))',
])
def test_a_cosigner_and_its_negation_are_one_key(template):
    assert MiniscriptPolicy('Vault', 'TBTC', template, (ABANDON, A, B), (0,)) \
        .validate_extended_keys(Chain())
    registered = MiniscriptPolicy('Vault', 'TBTC', template,
                                  (ABANDON, A, negation(A, 'deadbeef')), (0,))
    with pytest.raises(PolicyParseError, match='duplicate public keys'):
        registered.validate_extended_keys(Chain())


@pytest.mark.parametrize('name', sorted(SHAPES))
def test_liana_taproot_descriptor_converts_to_its_template(name):
    from descriptor import append_checksum
    from wallet_policy import descriptor_to_policy_template
    registered = policy(name)
    descriptor = append_checksum(format_policy_descriptor(registered.template, registered.keys))
    converted, converted_keys = descriptor_to_policy_template(descriptor)
    assert converted == registered.template
    assert converted_keys == tuple(key.canonical() for key in registered.keys)


def test_key_without_origin_in_a_leaf_is_not_converted():
    from descriptor import append_checksum
    from wallet_policy import descriptor_to_policy_template
    descriptor = append_checksum('tr({}/<0;1>/*,pk({}/<0;1>/*))'.format(A, NUMS))
    template, keys = descriptor_to_policy_template(descriptor)
    with pytest.raises(PolicyParseError):
        MiniscriptPolicy('Liana', 'TBTC', template, keys, (0,))


def xfp(key_info):
    return int.from_bytes(bytes.fromhex(key_info[1:9]), 'little')


def psbt_fields(registered, branch, index, given=None):
    # A PSBT input's BIP371 fields as a coordinator fills them for this address: every
    # key with an origin, at its path and with its leaves, and the leaf scripts given.
    derived, expected, _ = registered._derive_taproot_with_paths(branch, index, Chain())
    tap_subpaths = {xonly: (list(path), sorted(hashes)) for xonly, (path, hashes) in expected.items()}
    leaves = derived.leaves if given is None else [derived.leaves[at] for at in given]
    leaf_scripts = {leaf.control_block: leaf.script + b'\xc0' for leaf in leaves}
    return derived, tap_subpaths, leaf_scripts


def plan_for(registered, owner, derived, tap_subpaths, leaf_scripts, sighash=0,
             internal_key=None, merkle_root=None, signed=()):
    return registered.make_taproot_spend_plan(
        3, tap_subpaths, leaf_scripts, internal_key, merkle_root, derived.script_pubkey,
        Chain(), xfp(owner), sighash, signed)


def test_plan_signs_each_given_leaf_with_passports_key():
    registered = policy('multisig with a recovery key')
    derived, tap_subpaths, leaf_scripts = psbt_fields(registered, 0, 5)
    plan = plan_for(registered, A, derived, tap_subpaths, leaf_scripts,
                    internal_key=derived.internal_key, merkle_root=derived.merkle_root)
    assert plan.script_context == 'p2tr' and plan.branch == 0 and plan.address_index == 5
    # Passport's key in the primary leaf at <0;1>, and in the recovery leaf at <2;3>.
    assert [(list(path[-2:]), leaf) for path, _, leaf in plan.targets] == [
        ([0, 5], derived.leaves[0].leaf_hash), ([2, 5], derived.leaves[1].leaf_hash)]
    assert plan.leaves == (0, 1)
    assert plan.assert_taproot_scope(3, tap_subpaths, derived.script_pubkey, 0)

    # Only the leaves the PSBT gives are signed.
    derived, tap_subpaths, leaf_scripts = psbt_fields(registered, 0, 5, given=[1])
    plan = plan_for(registered, A, derived, tap_subpaths, leaf_scripts, sighash=1)
    assert [leaf for _, _, leaf in plan.targets] == [derived.leaves[1].leaf_hash]
    assert plan.leaves == (1,)


def test_plan_leaves_out_the_signatures_the_psbt_has():
    registered = policy('multisig with a recovery key')
    derived, tap_subpaths, leaf_scripts = psbt_fields(registered, 0, 5)
    full = plan_for(registered, A, derived, tap_subpaths, leaf_scripts)
    # The PSBT_IN_TAP_SCRIPT_SIG keys: x-only key, then leaf hash.
    signed = {xonly + leaf: b'\x01' * 64 for _, xonly, leaf in full.targets[:1]}
    plan = plan_for(registered, A, derived, tap_subpaths, leaf_scripts, signed=signed)
    assert plan.targets == full.targets[1:] and plan.leaves == (1,)
    # Another key's signature in a leaf doesn't count.
    other = next(xonly for xonly, (path, _) in tap_subpaths.items() if path[0] == xfp(B))
    plan = plan_for(registered, A, derived, tap_subpaths, leaf_scripts,
                    signed={other + derived.leaves[0].leaf_hash: b'\x01' * 64})
    assert plan.targets == full.targets
    # Nothing left to sign: the input is left to the other signers.
    signed = {xonly + leaf: b'\x01' * 64 for _, xonly, leaf in full.targets}
    assert plan_for(registered, A, derived, tap_subpaths, leaf_scripts, signed=signed) is None


def test_plan_signs_the_key_path_when_passport_owns_the_internal_key():
    registered = policy('Passport in the key path and a recovery leaf')
    derived, tap_subpaths, leaf_scripts = psbt_fields(registered, 1, 2)
    plan = plan_for(registered, A, derived, tap_subpaths, leaf_scripts)
    assert [(list(path[-2:]), leaf) for path, _, leaf in plan.targets] == [
        ([1, 2], None), ([3, 2], derived.leaves[1].leaf_hash)]
    assert plan.leaves == (None, 1)
    assert plan.merkle_root == derived.merkle_root and plan.internal_key == derived.internal_key

    # The heir signs only its leaf, never the key path.
    heir = policy('inheritance, Passport the heir')
    derived, tap_subpaths, leaf_scripts = psbt_fields(heir, 0, 0)
    plan = plan_for(heir, B, derived, tap_subpaths, leaf_scripts)
    assert [leaf for _, _, leaf in plan.targets] == [derived.leaves[0].leaf_hash]
    # No leaf given: the input is still the policy's, but there's nothing to sign.
    derived, tap_subpaths, _ = psbt_fields(heir, 0, 0)
    assert plan_for(heir, B, derived, tap_subpaths, {}) is None


def test_passports_keys_at_two_addresses_are_refused_before_deriving(monkeypatch):
    registered = policy('multisig with a recovery key')
    derived, tap_subpaths, leaf_scripts = psbt_fields(registered, 0, 5)
    _, other, _ = psbt_fields(registered, 0, 6)
    tap_subpaths.update((key, entry) for key, entry in other.items() if entry[0][0] == xfp(A))
    derivations = []
    original = MiniscriptPolicy._derive_taproot_with_paths

    def counted(self, *args):
        derivations.append(args)
        return original(self, *args)

    monkeypatch.setattr(MiniscriptPolicy, '_derive_taproot_with_paths', counted)
    with pytest.raises(PolicyMismatchError):
        plan_for(registered, A, derived, tap_subpaths, leaf_scripts)
    assert derivations == []


def mutate(name, change):
    registered = policy(name)
    derived, tap_subpaths, leaf_scripts = psbt_fields(registered, 0, 5)
    fields = {'tap_subpaths': tap_subpaths, 'leaf_scripts': leaf_scripts,
              'internal_key': None, 'merkle_root': None, 'sighash': 0,
              'script_pubkey': derived.script_pubkey}
    change(fields, derived)
    return registered.make_taproot_spend_plan(
        3, fields['tap_subpaths'], fields['leaf_scripts'], fields['internal_key'],
        fields['merkle_root'], fields['script_pubkey'], Chain(), xfp(A), fields['sighash'])


def flip_parity(fields, derived):
    block, script = next(iter(fields['leaf_scripts'].items()))
    del fields['leaf_scripts'][block]
    fields['leaf_scripts'][bytes([block[0] ^ 1]) + block[1:]] = script


def other_leaf(fields, derived):
    block = derived.leaves[0].control_block
    fields['leaf_scripts'][block] = b'\x51' + b'\xc0'


def leaf_version(fields, derived):
    block = derived.leaves[0].control_block
    fields['leaf_scripts'][block] = derived.leaves[0].script + b'\xc2'


def extra_derivation(fields, derived):
    fields['tap_subpaths'][bytes(32)] = ([xfp(C), 0x80000030, 0, 0], [])


def missing_derivation(fields, derived):
    for xonly, (path, _) in list(fields['tap_subpaths'].items()):
        if path[0] == xfp(B):
            del fields['tap_subpaths'][xonly]
            return


def missing_leaf_hash(fields, derived):
    for xonly, (path, hashes) in fields['tap_subpaths'].items():
        if hashes:
            fields['tap_subpaths'][xonly] = (path, hashes[1:])
            return


def set_field(name, value):
    def change(fields, derived):
        fields[name] = value(derived) if callable(value) else value
    return change


@pytest.mark.parametrize('change', [
    set_field('script_pubkey', lambda derived: b'\x51\x20' + bytes(32)),
    set_field('internal_key', bytes(32)),
    set_field('merkle_root', bytes(32)),
    flip_parity, other_leaf, leaf_version, extra_derivation, missing_derivation,
    missing_leaf_hash,
], ids=['output', 'internal key', 'merkle root', 'parity', 'unknown leaf', 'leaf version',
        'extra derivation', 'missing derivation', 'leaf hashes'])
def test_taproot_input_must_match_exactly(change):
    with pytest.raises(PolicyMismatchError):
        mutate('multisig with a recovery key', change)


@pytest.mark.parametrize('sighash', [2, 3, 0x81])
def test_taproot_policy_signs_only_default_or_all(sighash):
    with pytest.raises(PolicyMismatchError, match='SIGHASH'):
        mutate('multisig with a recovery key', set_field('sighash', sighash))


def test_scope_is_checked_again_before_signing():
    registered = policy('multisig with a recovery key')
    derived, tap_subpaths, leaf_scripts = psbt_fields(registered, 0, 5)
    plan = plan_for(registered, A, derived, tap_subpaths, leaf_scripts)
    path, xonly, leaf = plan.targets[0]
    changed = dict(tap_subpaths)
    changed[xonly] = (list(path[:-1]) + [6], tap_subpaths[xonly][1])
    with pytest.raises(ValueError, match='derivation changed'):
        plan.assert_taproot_scope(3, changed, derived.script_pubkey, 0)
    changed[xonly] = (list(path), [])
    with pytest.raises(ValueError, match='leaf changed'):
        plan.assert_taproot_scope(3, changed, derived.script_pubkey, 0)
    with pytest.raises(ValueError, match='sighash'):
        plan.assert_taproot_scope(3, tap_subpaths, derived.script_pubkey, 1)


def test_taproot_inheritance_reviews_as_simple_inheritance():
    pages = policy('inheritance, Passport the owner').format_review_pages()
    assert 'Simple inheritance' in pages[0]
    assert 'Taproot (P2TR)' in pages[0]
    assert '2' in pages[0] and 'ways to spend' in pages[0]


def test_taproot_review_shows_the_key_path_as_a_path_of_its_own():
    heir = policy('inheritance, Passport the heir')
    pages = heir.format_review_pages()
    assert 'Custom wallet policy' in pages[0]
    # The owner's key path spends at any time, without this Passport.
    assert any('Spend now' in page and 'This Passport is not used.' in page for page in pages)
    assert any('Delayed spending' in page and 'This Passport' in page for page in pages)
    assert heir.format_signing_pages()
    assert heir.format_confirmation()


def test_unspendable_key_leaves_no_key_path():
    registered = policy('multisig with a recovery key')
    pages = registered.format_review_pages()
    # The two leaves only: the unspendable key can't spend.
    assert '2' in pages[0] and 'ways to spend' in pages[0]
    details = '\n'.join(registered.format_details())
    assert 'Key 1 - Unspendable' in details
    assert registered.format_signing_pages()


def signing_review(monkeypatch, registered, plans, sequence=52596):
    # By default each input's sequence meets the recovery leaves' older(52596), so the
    # transaction allows every leaf.
    return authorization_pages(monkeypatch, registered, [plan.leaves for plan in plans], [sequence] * len(plans))


def test_signing_review_shows_only_the_leaves_passport_signs(monkeypatch):
    registered = policy('multisig with a recovery key')
    derived, tap_subpaths, leaf_scripts = psbt_fields(registered, 0, 5)
    pages = signing_review(monkeypatch, registered, [plan_for(registered, A, derived, tap_subpaths, leaf_scripts)])
    text = '\n'.join(pages)
    assert 'Spend now (2-of-2)' in text and 'After' in text

    # The PSBT gives only the 2-of-2 leaf, so Passport signs only that one.
    derived, tap_subpaths, leaf_scripts = psbt_fields(registered, 0, 5, given=[0])
    pages = signing_review(monkeypatch, registered, [plan_for(registered, A, derived, tap_subpaths, leaf_scripts)])
    text = '\n'.join(pages)
    assert 'Spend now (2-of-2)' in text and 'After' not in text

    # The recovery leaf only, signed already: the 2-of-2 one is what's left.
    derived, tap_subpaths, leaf_scripts = psbt_fields(registered, 0, 5)
    full = plan_for(registered, A, derived, tap_subpaths, leaf_scripts)
    _, xonly, leaf = full.targets[1]
    plan = plan_for(registered, A, derived, tap_subpaths, leaf_scripts, signed={xonly + leaf: b'\x01' * 64})
    text = '\n'.join(signing_review(monkeypatch, registered, [plan]))
    assert 'Spend now (2-of-2)' in text and 'After' not in text


def test_signing_review_shows_inputs_with_different_leaves_apart(monkeypatch):
    registered = policy('multisig with a recovery key')
    derived, tap_subpaths, leaf_scripts = psbt_fields(registered, 0, 5, given=[0])
    primary = plan_for(registered, A, derived, tap_subpaths, leaf_scripts)
    derived, tap_subpaths, leaf_scripts = psbt_fields(registered, 0, 6, given=[1])
    recovery = plan_for(registered, A, derived, tap_subpaths, leaf_scripts)
    pages = signing_review(monkeypatch, registered, [primary, recovery, primary])
    first = [page for page in pages if page.startswith('Inputs 1, 3\n')]
    second = [page for page in pages if page.startswith('Input 2\n')]
    assert first and second and len(first) + len(second) == len(pages)
    assert all('After' not in page for page in first)
    assert all('Spend now' not in page for page in second)


def test_signing_review_shows_the_key_path_passport_signs(monkeypatch):
    registered = policy('Passport in the key path and a recovery leaf')
    derived, tap_subpaths, leaf_scripts = psbt_fields(registered, 1, 2, given=[])
    plan = plan_for(registered, A, derived, tap_subpaths, leaf_scripts)
    assert plan.leaves == (None,)
    page, = signing_review(monkeypatch, registered, [plan], sequence=0xfffffffd)
    # The other key's leaf is named too, but only as a way to spend without Passport.
    signed, others = page.split('This wallet can also be spent without this Passport:\n')
    assert 'Spend now' in signed and 'After' not in signed
    assert others == 'After about 1 year (1-of-1)'


def test_signing_review_names_every_path_passport_signs(monkeypatch):
    # Passport signs every leaf the PSBT gives with its key, whatever its timelocks.
    # Here it signs the key path and its own recovery leaf.
    from policy_display import _path_name, policy_paths
    registered = policy('Passport in the key path and a recovery leaf')
    derived, tap_subpaths, leaf_scripts = psbt_fields(registered, 1, 2)
    plan = plan_for(registered, A, derived, tap_subpaths, leaf_scripts)
    positions = {leaf.leaf_hash: at for at, leaf in enumerate(derived.leaves)}
    signed = [path for path in policy_paths(registered)
              if path['leaf'] in [positions.get(leaf) for _, _, leaf in plan.targets] and
              registered.owned_key_indexes[0] in path['keys']]
    assert [path['leaf'] for path in signed] == [None, 1]
    key_path, recovery = (_path_name(path) for path in signed)

    # Every signature is on the review, and none is called unusable while the
    # transaction meets the leaf's older(65535).
    text = '\n'.join(signing_review(monkeypatch, registered, [plan], sequence=65535))
    assert key_path in text and recovery in text and "can't use" not in text

    # With relative timelocks off, only the key path signature can be used, and the
    # review says so for the leaf's.
    pages = signing_review(monkeypatch, registered, [plan], sequence=0xfffffffd)
    assert len(pages) == 2
    assert key_path in pages[0] and recovery not in pages[0]
    assert "Passport also signs these paths, which this transaction can't use:\n" + recovery in pages[1]
    assert key_path not in pages[1]


def test_signing_review_of_an_unusable_leaf_leaves_the_other_paths_open(monkeypatch):
    # The heir's leaf is all Passport signs. With relative timelocks off its signature
    # can't be used, but the owner can still spend through the key path, so the review
    # mustn't say the network rejects the transaction.
    from policy_display import _path_name, policy_paths
    heir = policy('inheritance, Passport the heir')
    derived, tap_subpaths, leaf_scripts = psbt_fields(heir, 0, 0)
    plan = plan_for(heir, B, derived, tap_subpaths, leaf_scripts)
    leaf, = (_path_name(path) for path in policy_paths(heir) if path['leaf'] is not None)
    pages = signing_review(monkeypatch, heir, [plan], sequence=0xfffffffd)
    assert len(pages) == 1
    assert "Passport signs these paths, which this transaction can't use:\n" + leaf in pages[0]
    assert 'reject' not in pages[0] and 'Rebuild' not in pages[0]


def tree_leaves(derived):
    # (depth, script) of each leaf, in the descriptor's order
    return [((len(leaf.control_block) - 33) // 32, leaf.script) for leaf in derived.leaves]


def serialize_tree(leaves, version=0xc0):
    # PSBT_OUT_TAP_TREE of (depth, script) pairs in depth first order
    return b''.join(bytes([depth, version, len(script)]) + script for depth, script in leaves)


def output_fields(registered, branch, index):
    # A coordinator's BIP371 fields for one of the policy's own outputs.
    derived, expected, _ = registered._derive_taproot_with_paths(branch, index, Chain())
    tap_subpaths = {xonly: (list(path), sorted(hashes)) for xonly, (path, hashes) in expected.items()}
    return derived, tap_subpaths, serialize_tree(tree_leaves(derived))


@pytest.mark.parametrize('name', sorted(SHAPES))
def test_taproot_change_matches_its_own_address(name):
    registered = policy(name)
    _, _, owner = SHAPES[name]
    owner_key = registered.keys[owner].canonical()
    derived, tap_subpaths, tree = output_fields(registered, 1, 9)
    matched = registered.match_taproot_change(
        tap_subpaths, derived.script_pubkey, derived.internal_key, tree, Chain(), xfp(owner_key))
    assert (matched.branch, matched.index) == (1, 9)

    # The receive branch matches too, but isn't change.
    derived, tap_subpaths, _ = output_fields(registered, 0, 9)
    matched = registered.match_taproot_change(
        tap_subpaths, derived.script_pubkey, None, None, Chain(), xfp(owner_key))
    assert matched.branch == 0


def test_taproot_change_must_match_exactly():
    registered = policy('multisig with a recovery key')
    derived, tap_subpaths, tree = output_fields(registered, 1, 9)
    with pytest.raises(PolicyMismatchError, match='tree'):
        registered.match_taproot_change(tap_subpaths, derived.script_pubkey, None,
                                        tree[:-1] + b'\x00', Chain(), xfp(A))
    with pytest.raises(PolicyMismatchError):
        registered.match_taproot_change(tap_subpaths, derived.script_pubkey, bytes(32),
                                        None, Chain(), xfp(A))
    other = dict(tap_subpaths)
    other[bytes(32)] = ([xfp(C), 0x80000030, 1, 9], [])
    with pytest.raises(PolicyMismatchError):
        registered.match_taproot_change(other, derived.script_pubkey, None, None, Chain(), xfp(A))


@pytest.mark.parametrize('name', [name for name in sorted(SHAPES) if '{' in SHAPES[name][0]])
def test_taproot_change_tree_in_liana_order(name):
    # Liana writes each branch's child with the smaller hash first, so for about
    # half of the addresses not in the descriptor's order.
    registered = policy(name)
    owner_key = registered.keys[SHAPES[name][2]].canonical()
    swapped = 0
    for index in range(8):
        derived, tap_subpaths, tree = output_fields(registered, 1, index)
        hashes = [leaf.leaf_hash for leaf in derived.leaves]
        liana = [leaf for _, leaf in sorted(zip(hashes, tree_leaves(derived)))]
        swapped += hashes != sorted(hashes)
        matched = registered.match_taproot_change(
            tap_subpaths, derived.script_pubkey, derived.internal_key, serialize_tree(liana),
            Chain(), xfp(owner_key))
        assert (matched.branch, matched.index) == (1, index)
    assert swapped


def test_taproot_change_tree_must_be_the_policys():
    # {X,{Y,Z}}: any branch's children may be swapped, but the same leaves paired
    # another way are another tree.
    registered = MiniscriptPolicy(
        'Liana', 'TBTC',
        'tr(@0/<0;1>/*,{multi_a(2,@1/<0;1>/*,@2/<0;1>/*),{and_v(v:pk(@1/<2;3>/*),older(52596)),'
        'and_v(v:pk(@2/<2;3>/*),older(65535))}})', (NUMS, A, B), (1,))
    derived, tap_subpaths, _ = output_fields(registered, 1, 9)
    leaves = tree_leaves(derived)
    (_, x), (_, y), (_, z) = leaves
    assert [depth for depth, _ in leaves] == [1, 2, 2]

    def match(tree):
        return registered.match_taproot_change(
            tap_subpaths, derived.script_pubkey, None, tree, Chain(), xfp(A))

    for order in ([(1, x), (2, y), (2, z)], [(1, x), (2, z), (2, y)],
                  [(2, y), (2, z), (1, x)], [(2, z), (2, y), (1, x)]):
        assert match(serialize_tree(order)).index == 9
    tree = serialize_tree(leaves)
    # X's length in three bytes, where one would do
    long_length = bytes([1, 0xc0, 0xfd, len(x), 0]) + x + serialize_tree(leaves[1:])
    for wrong in (serialize_tree([(2, x), (2, y), (1, z)]),  # {{X,Y},Z}
                  serialize_tree([(1, x), (1, y), (1, z)]),
                  serialize_tree(leaves[:2]),
                  serialize_tree(leaves + leaves[:1]),
                  serialize_tree(leaves, version=0xc2),
                  long_length, tree + b'\x00', tree[:-1], b''):
        with pytest.raises(PolicyMismatchError, match='tree'):
            match(wrong)


def test_tap_tree_script_lengths():
    # A script's length is a CompactSize in its shortest form, as Bitcoin Core reads
    # it: one byte up to 252, then 0xfd and two bytes. Written longer, it is refused.
    def leaf_hash(length, script):
        tag = hashlib.sha256(b'TapLeaf').digest()
        return hashlib.sha256(tag + tag + b'\xc0' + length + script).digest()

    for size, length in ((1, b'\x01'), (252, b'\xfc'), (253, b'\xfd\xfd\x00'), (300, b'\xfd\x2c\x01')):
        script = b'\x51' * size
        assert _tap_tree_merkle_root(b'\x00\xc0' + length + script, 1) == leaf_hash(length, script)
    for length, script in ((b'\xfd\x01\x00', b'\x51'), (b'\xfd\xfc\x00', b'\x51' * 252),
                           (b'\xfe\xfd\x00\x00\x00', b'\x51' * 253)):
        assert _tap_tree_merkle_root(b'\x00\xc0' + length + script, 1) is None


@pytest.mark.parametrize('name', ['multisig with a recovery key', 'decaying multisig',
                                  'expanding multisig'])
def test_taproot_multisig_leaves_show_their_threshold_and_signers(name):
    registered = policy(name)
    pages = registered.format_review_pages()
    text = '\n'.join(pages)
    assert 'multi_a' not in text
    assert 'Advanced condition' not in text
    assert 'Review details' not in text
    # The primary leaf: its threshold, and each key's fingerprint.
    for key in registered.keys:
        if key.fingerprint is not None:
            assert ' '.join((key.fingerprint[:4].upper(), key.fingerprint[4:].upper())) in text
    assert 'may be required' not in '\n'.join(registered.format_signing_pages())


def test_taproot_multisig_shows_a_key_that_spends_alone():
    # One of two keys may spend alone: the review must say Passport isn't needed.
    registered = MiniscriptPolicy('Liana', 'TBTC',
                                  'tr(@0/<0;1>/*,multi_a(1,@1/<0;1>/*,@2/<0;1>/*))',
                                  (NUMS, A, B), (1,))
    text = '\n'.join(registered.format_review_pages())
    assert 'multi_a' not in text
    assert 'This Passport is optional.' in text
