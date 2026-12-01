# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Taproot wallet policies as Liana writes them: registration rules, and addresses
# checked against embit, an independent descriptor implementation.

import builtins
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

from embit import bip32  # noqa: E402
from embit.descriptor import Descriptor  # noqa: E402
from embit.networks import NETWORKS  # noqa: E402
from embit.script import Script  # noqa: E402

import host_taproot  # noqa: E402
from policy_errors import (PolicyParseError, PolicyResourceError,  # noqa: E402
                           PolicyTypeError)
from wallet_policy import (MiniscriptPolicy, NUMS_PUBLIC_KEY,  # noqa: E402
                           format_policy_descriptor)

NET = NETWORKS['test']


def account(seed_byte):
    root = bip32.HDKey.from_seed(bytes([seed_byte]) * 32, version=NET['xprv'])
    xpub = root.derive("m/48h/1h/0h/2h").to_public().to_base58(version=NET['xpub'])
    return "[{}/48'/1'/0'/2']{}".format(root.my_fingerprint.hex(), xpub)


A, B, C, D = (account(seed) for seed in (0x11, 0x22, 0x33, 0x44))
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
