# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Validated, immutable instructions passed from policy matching to signing."""


class _Plan:
    __slots__ = ()

    def __setattr__(self, name, value):
        if getattr(self, '_locked', False):
            raise AttributeError('SpendPlan is immutable')
        object.__setattr__(self, name, value)

    def _assert_scope(self, script_context, input_index, script_pubkey, sighash_type):
        if self.script_context != script_context or input_index != self.input_index:
            raise ValueError('Wallet policy spend plan is for another input')
        if sighash_type != self.sighash_type:
            raise ValueError('Wallet policy sighash changed after validation')
        if bytes(script_pubkey) != self.script_pubkey:
            raise ValueError('Wallet policy UTXO changed after validation')


class SpendPlan(_Plan):
    __slots__ = ('policy_id', 'input_index', 'branch', 'address_index',
                 'script_context', 'owned_key_path', 'expected_pubkey',
                 'owned_key_paths', 'expected_pubkeys',
                 'sighash_type', 'script_pubkey', 'witness_script',
                 'timelocks', '_locked')
    # As TaprootSpendPlan's: a P2WSH signature isn't for any leaf.
    leaves = ()

    def __init__(self, policy_id, input_index, branch, address_index,
                 script_context, owned_key_path, expected_pubkey,
                 sighash_type, script_pubkey=None, witness_script=None,
                 timelocks=(), owned_signing_keys=None):
        object.__setattr__(self, '_locked', False)
        self.policy_id = policy_id
        self.input_index = input_index
        self.branch = branch
        self.address_index = address_index
        self.script_context = script_context
        self.owned_key_path = tuple(owned_key_path)
        self.expected_pubkey = bytes(expected_pubkey)
        if owned_signing_keys is None:
            signing_keys = ((self.owned_key_path, self.expected_pubkey),)
        else:
            signing_keys = tuple((tuple(path), bytes(pubkey))
                                 for path, pubkey in owned_signing_keys)
            if not signing_keys or signing_keys[0] != (
                    self.owned_key_path, self.expected_pubkey):
                raise ValueError('Primary signing key must match the spend plan')
        self.owned_key_paths = tuple(path for path, _ in signing_keys)
        self.expected_pubkeys = tuple(pubkey for _, pubkey in signing_keys)
        if len(set(self.expected_pubkeys)) != len(self.expected_pubkeys):
            raise ValueError('Spend plan signing keys must be distinct')
        self.sighash_type = sighash_type
        self.script_pubkey = bytes(script_pubkey) if script_pubkey is not None else None
        self.witness_script = bytes(witness_script) if witness_script is not None else None
        self.timelocks = tuple(timelocks)
        object.__setattr__(self, '_locked', True)

    def assert_p2wsh_scope(self, input_index, subpaths, script_pubkey,
                           witness_script, sighash_type, required_keys,
                           existing_signatures=()):
        """Revalidate the security boundary immediately before signing."""
        self._assert_scope('p2wsh', input_index, script_pubkey, sighash_type)
        if bytes(witness_script) != self.witness_script:
            raise ValueError('Wallet policy witness script changed after validation')
        expected_required = set(self.expected_pubkeys) - set(existing_signatures)
        if set(required_keys) != expected_required:
            raise ValueError('Wallet policy signing key changed after validation')
        for path, pubkey in zip(self.owned_key_paths, self.expected_pubkeys):
            if pubkey not in subpaths:
                raise ValueError('Wallet policy signing derivation is missing')
            if tuple(subpaths[pubkey]) != path:
                raise ValueError('Wallet policy signing derivation changed after validation')
        return True


class TaprootSpendPlan(_Plan):
    """What to sign for one Taproot input of a registered policy.

    Each target is (path, x-only key, leaf hash): the leaf hash is None for the key
    path, which is signed with the tweak of merkle_root. leaves says where each one
    is in the policy, for the review: None for the key path, else the leaf's position.
    """
    __slots__ = ('policy_id', 'input_index', 'branch', 'address_index',
                 'script_context', 'sighash_type', 'script_pubkey',
                 'internal_key', 'merkle_root', 'targets', 'leaves', '_locked')

    def __init__(self, policy_id, input_index, branch, address_index, sighash_type,
                 script_pubkey, internal_key, merkle_root, targets, leaves):
        object.__setattr__(self, '_locked', False)
        self.policy_id = policy_id
        self.input_index = input_index
        self.branch = branch
        self.address_index = address_index
        self.script_context = 'p2tr'
        self.sighash_type = sighash_type
        self.script_pubkey = bytes(script_pubkey)
        self.internal_key = bytes(internal_key)
        self.merkle_root = bytes(merkle_root)
        self.targets = tuple((tuple(path), bytes(xonly), None if leaf is None else bytes(leaf))
                             for path, xonly, leaf in targets)
        self.leaves = tuple(leaves)
        if not self.targets:
            raise ValueError('A Taproot spend plan needs something to sign')
        if len(set((xonly, leaf) for _, xonly, leaf in self.targets)) != len(self.targets):
            raise ValueError('Taproot spend plan targets must be distinct')
        object.__setattr__(self, '_locked', True)

    @property
    def expected_pubkeys(self):
        keys = []
        for _, xonly, _ in self.targets:
            if xonly not in keys:
                keys.append(xonly)
        return tuple(keys)

    def assert_taproot_scope(self, input_index, tap_subpaths, script_pubkey, sighash_type):
        """Revalidate the security boundary immediately before signing."""
        self._assert_scope('p2tr', input_index, script_pubkey, sighash_type)
        for path, xonly, leaf in self.targets:
            if xonly not in tap_subpaths:
                raise ValueError('Wallet policy signing derivation is missing')
            given_path, hashes = tap_subpaths[xonly]
            if tuple(given_path) != path:
                raise ValueError('Wallet policy signing derivation changed after validation')
            if leaf is not None and leaf not in [bytes(leaf_hash) for leaf_hash in hashes]:
                raise ValueError('Wallet policy leaf changed after validation')
        return True
