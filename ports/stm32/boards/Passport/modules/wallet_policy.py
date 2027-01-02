# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Registered wallet-policy model shared by address and PSBT workflows."""

try:
    import ujson as json
except ImportError:  # pragma: no cover - CPython host tests
    import json

try:
    from ubinascii import hexlify, unhexlify
except ImportError:  # pragma: no cover - CPython host tests
    from binascii import hexlify, unhexlify

import progress
from descriptor import split_checksum
from miniscript import (MAX_KEYS, MAX_TEMPLATE_LENGTH, Parser, check_key_expressions,
                        compile_miniscript, iter_policy_keys, satisfiable, validate)
from policy_errors import (PolicyMismatchError, PolicyParseError,
                           PolicyResourceError, PolicyTypeError, UnsupportedPolicyError,
                           WalletPolicyError)


POLICY_FORMAT_VERSION = 1
POLICY_STORAGE_KEY = 'wallet_policies'
MAX_POLICY_NAME_LENGTH = 20
MAX_KEY_NAME_LENGTH = 20
MAX_POLICY_RECORD_LENGTH = 3072
SETTINGS_HEADROOM = 768
# Levels allowed in a key origin path. Each one costs a BIP32 derivation during
# ownership discovery, and nothing real goes beyond six. Distinct from
# miniscript's MAX_PARSE_DEPTH, which bounds AST recursion and shares the value
# only by coincidence.
MAX_ORIGIN_DEPTH = 16
BASE58_CHARS = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'

# A Taproot policy's script tree: at most this deep, with at most this many leaves.
# Liana's templates need a handful.
MAX_TAPROOT_TREE_DEPTH = 4
MAX_TAPROOT_LEAVES = 8
TAPSCRIPT_LEAF_VERSION = 0xc0

# BIP341's point H, whose private key nobody knows. Liana puts an xpub of it in the
# key path of a Taproot wallet that has no single primary key, with no origin.
NUMS_PUBLIC_KEY = unhexlify('0250929b74c1a04954b78b4b6035e97a5e078a5a0f28ec96d547bfee9ace803ac0')


def validate_backup_policy_records(records, expected_fingerprint, derive_node,
                                   chain_lookup):
    """Validate and canonicalize wallet policies restored from a backup.

    A backup may contain policies for both Bitcoin mainnet and testnet,
    regardless of the device's currently selected network.  Validate each
    policy using the network declared by that policy instead of applying the
    backup's active chain to every record.
    """
    if not isinstance(records, list):
        raise PolicyParseError('Wallet-policy backup records must be a list')

    expected_fingerprint = expected_fingerprint.lower()
    validated = []
    policy_ids = set()
    for record in records:
        policy = MiniscriptPolicy.deserialize(record)
        policy_chain = chain_lookup(policy.network)
        policy.validate_extended_keys(policy_chain)
        owned_key = policy.keys[policy.owned_key_indexes[0]]
        if owned_key.fingerprint != expected_fingerprint:
            raise PolicyMismatchError('Wallet policy belongs to another seed')
        policy.verify_owned_key(policy_chain, derive_node)
        if policy.policy_id in policy_ids:
            raise PolicyParseError('Duplicate wallet policy in backup')
        policy_ids.add(policy.policy_id)
        # Older firmware could register one wallet twice, and nothing can be signed while
        # both are in use: keep the first.
        if not any(kept.same_wallet(policy) for kept in validated):
            validated.append(policy)
    return [policy.serialize() for policy in validated]


def _max_key_uses_per_path(node, key_index):
    """Count the most signatures one spending path of a Miniscript needs from a key.

    ``or_i`` runs one side. So do ``or_c`` and ``or_d``: their second side
    runs only once the first is dissatisfied, and the first must be
    dissatisfiable (type d), which takes no signature. ``andor(X, Y, Z)``
    runs X and Y, or Z the same way. Every other fragment adds up its
    children, which is conservative: a policy is rejected unless Passport
    can prove that no spending path needs more than one signature from the
    key.
    """
    if node.kind in ('pk_k', 'pk_h'):
        return 1 if node.value.index == key_index else 0
    if node.kind in ('multi', 'multi_a'):
        return sum(1 for key in node.args if key.index == key_index)
    counts = [_max_key_uses_per_path(child, key_index)
              for child in node.args if hasattr(child, 'kind')]
    if node.kind in ('or_i', 'or_c', 'or_d'):
        return max(counts)
    if node.kind == 'andor':
        return max(counts[0] + counts[1], counts[2])
    return sum(counts)


def _is_decimal(text):
    return bool(text) and all('0' <= ch <= '9' for ch in text)


def _sha256(data):
    try:
        import trezorcrypto
        return trezorcrypto.sha256(data).digest()
    except ImportError:  # pragma: no cover - CPython host tests
        import hashlib
        return hashlib.sha256(data).digest()


def _compact_size(value):
    if value < 253:
        return bytes([value])
    if value < 0x10000:
        return b'\xfd' + bytes([value & 0xff, value >> 8])
    if value < 0x100000000:
        return b'\xfe' + bytes([
            value & 0xff, (value >> 8) & 0xff,
            (value >> 16) & 0xff, (value >> 24) & 0xff,
        ])
    raise PolicyResourceError('Canonical policy field is too large')


def _encode_field(value):
    encoded = value.encode('ascii')
    return _compact_size(len(encoded)) + encoded


def _fingerprint_int(fingerprint):
    return int.from_bytes(unhexlify(fingerprint), 'little')


def _split_taproot_pair(text):
    # tr(KEY,TREE) or {LEFT,RIGHT} split at the one comma outside any brackets, or
    # None. Each part is parsed on its own, which refuses mismatched brackets.
    depth = 0
    split_at = -1
    for position, char in enumerate(text):
        if char in '({':
            depth += 1
        elif char in ')}':
            depth -= 1
            if depth < 0:
                return None
        elif char == ',' and not depth:
            if split_at >= 0:
                return None
            split_at = position
    if depth or split_at < 0:
        return None
    return text[:split_at], text[split_at + 1:]


def _parse_taproot_tree(text, depth=0, counter=None):
    """A leaf's Miniscript node, or a [left, right] pair, checked as Tapscript."""
    if counter is None:
        counter = [0]
    if depth > MAX_TAPROOT_TREE_DEPTH:
        raise PolicyResourceError('Taproot tree depth exceeds {}'.format(MAX_TAPROOT_TREE_DEPTH))
    pair = _split_taproot_pair(text[1:-1]) if text[:1] == '{' and text[-1:] == '}' else None
    if pair:
        return [_parse_taproot_tree(pair[0], depth + 1, counter),
                _parse_taproot_tree(pair[1], depth + 1, counter)]
    if not text or '{' in text or '}' in text:
        raise PolicyParseError('Taproot tree is malformed')
    # Counted before the leaf is parsed, so a long tree costs no more than the cap.
    counter[0] += 1
    if counter[0] > MAX_TAPROOT_LEAVES:
        raise PolicyResourceError('Taproot tree contains more than {} leaves'.format(MAX_TAPROOT_LEAVES))
    # Wrappers go before a single colon, as Bitcoin Core requires. Taproot policies
    # are new in 2.5.0, so unlike P2WSH ones, no release registered one without it.
    node = Parser(text, single_colon=True).parse()
    validate(node, 'tr')
    return node


def _taproot_leaves(tree):
    """The leaves of a parsed tree, left to right: the order of the descriptor."""
    pending = [tree]
    while pending:
        item = pending.pop()
        if isinstance(item, list):
            pending.append(item[1])
            pending.append(item[0])
        else:
            yield item


def _tap_tree_merkle_root(tree, max_leaves):
    """The merkle root of a PSBT_OUT_TAP_TREE: its leaves in depth first order, each
    a depth, a leaf version and a script (BIP 371). None unless it is one whole tree
    of at most max_leaves leaves.
    """
    from taproot import tagged_hash
    tree = bytes(tree)
    # Subtrees still waiting for their right sibling, as (depth, hash)
    pending = []
    pos = leaves = 0
    while pos < len(tree):
        leaves += 1
        if leaves > max_leaves or pos + 3 > len(tree):
            return None
        depth, version, size = tree[pos], tree[pos + 1], tree[pos + 2]
        pos += 3
        if size == 253 and pos + 2 <= len(tree):
            size = tree[pos] | tree[pos + 1] << 8
            pos += 2
            # Only in its shortest form: the leaf hash takes the length that way
            if size < 253:
                return None
        elif size >= 253:
            return None
        script = tree[pos:pos + size]
        pos += size
        if len(script) != size or depth > 128:
            return None
        node = (depth, tagged_hash('TapLeaf', bytes([version]) + _compact_size(size) + script))
        while pending and pending[-1][0] == node[0]:
            if node[0] == 0:
                return None
            left, right = sorted((pending.pop()[1], node[1]))
            node = (node[0] - 1, tagged_hash('TapBranch', left + right))
        if pending and pending[-1][0] > node[0]:
            return None
        pending.append(node)
    if len(pending) != 1 or pending[0][0] != 0:
        return None
    return pending[0][1]


class TapLeafInfo:
    __slots__ = ('script', 'leaf_hash', 'control_block')

    def __init__(self, script, leaf_hash, control_block):
        self.script = script
        self.leaf_hash = leaf_hash
        self.control_block = control_block


class KeyInfo:
    __slots__ = ('fingerprint', 'path', 'xpub')

    def __init__(self, fingerprint, path, xpub):
        self.fingerprint = fingerprint
        self.path = tuple(path)
        self.xpub = xpub

    @classmethod
    def parse(cls, text):
        if not isinstance(text, str):
            raise PolicyParseError('Key information must be text')
        try:
            text.encode('ascii')
        except UnicodeError:
            raise PolicyParseError('Key information must contain ASCII only')
        if not text.startswith('['):
            # Only Liana's unspendable Taproot internal key comes without its origin.
            # MiniscriptPolicy refuses one anywhere else, and validate_extended_keys()
            # checks it is BIP341's NUMS point.
            if not 100 <= len(text) <= 120 or any(ch not in BASE58_CHARS for ch in text):
                raise PolicyParseError('Extended public key encoding is invalid')
            return cls(None, (), text)
        close = text.find(']')
        if close < 0:
            raise PolicyParseError('Key origin is missing closing bracket')
        origin = text[1:close]
        if origin.count('/') > MAX_ORIGIN_DEPTH:
            raise PolicyResourceError(
                'Key origin path exceeds {} levels'.format(MAX_ORIGIN_DEPTH))
        xpub = text[close + 1:]
        parts = origin.split('/')
        fingerprint = parts[0]
        if len(fingerprint) != 8 or any(ch not in '0123456789abcdefABCDEF' for ch in fingerprint):
            raise PolicyParseError('Key fingerprint must be exactly 8 hexadecimal characters')
        if not 100 <= len(xpub) <= 120 or any(ch not in BASE58_CHARS for ch in xpub):
            raise PolicyParseError('Extended public key encoding is invalid')

        path = []
        for element in parts[1:]:
            if not element:
                raise PolicyParseError('Key origin contains an empty path element')
            hardened = element[-1:] in ("'", 'h', 'H')
            number = element[:-1] if hardened else element
            if not _is_decimal(number) or (len(number) > 1 and number[0] == '0'):
                raise PolicyParseError('Key origin contains an invalid path element')
            if len(number) > 10 or int(number) >= 0x80000000:
                raise PolicyResourceError('Key origin path element is too large')
            value = int(number)
            if hardened:
                value |= 0x80000000
            path.append(value)
        return cls(fingerprint.lower(), path, xpub)

    def canonical(self):
        if self.fingerprint is None:
            return self.xpub
        result = '[' + self.fingerprint
        for value in self.path:
            hardened = bool(value & 0x80000000)
            result += '/' + str(value & 0x7fffffff) + ("'" if hardened else '')
        return result + ']' + self.xpub


def descriptor_to_policy_template(descriptor, require_checksum=True):
    """Convert a checksummed full multipath descriptor to BIP388 form.

    Only the deliberately narrow registered-policy key grammar is accepted.  The
    resulting template is reparsed by ``MiniscriptPolicy`` before it can be
    stored or used.
    """
    body, _ = split_checksum(descriptor, require=require_checksum)
    if not ((body.startswith('wsh(') or body.startswith('tr(')) and body.endswith(')')):
        raise PolicyParseError('Imports require a top-level wsh or tr descriptor')
    try:
        body.encode('ascii')
    except UnicodeError:
        raise PolicyParseError('Descriptor must contain ASCII only')

    output = []
    key_values = []
    position = 0
    length = len(body)
    while position < length:
        # Liana's unspendable Taproot internal key comes without an origin, right
        # after tr(. MiniscriptPolicy refuses an origin-less key anywhere else.
        bare = position == 3 and body.startswith('tr(') and body[3:7] in ('xpub', 'tpub')
        if body[position] != '[' and not bare:
            output.append(body[position])
            position += 1
            continue

        if bare:
            xpub_start = position
        else:
            close = body.find(']', position + 1)
            if close < 0:
                raise PolicyParseError('Descriptor key origin is missing closing bracket')
            xpub_start = close + 1
        xpub_end = xpub_start
        while xpub_end < length and body[xpub_end] in BASE58_CHARS:
            xpub_end += 1
        if xpub_end == xpub_start:
            raise PolicyParseError('Descriptor key origin is not followed by an extended key')
        key_info = KeyInfo.parse(body[position:xpub_end]).canonical()

        if body[xpub_end:xpub_end + 3] == '/**':
            suffix = '/**'
            next_position = xpub_end + 3
        elif body[xpub_end:xpub_end + 2] == '/<':
            suffix_end = body.find('>/*', xpub_end + 2)
            if suffix_end < 0:
                raise PolicyParseError('Multipath key suffix is incomplete')
            branch_text = body[xpub_end + 2:suffix_end]
            branch_parts = branch_text.split(';')
            if len(branch_parts) != 2:
                raise PolicyParseError('Exactly two multipath branches are required')
            branch_values = []
            for part in branch_parts:
                if not _is_decimal(part) or (len(part) > 1 and part[0] == '0'):
                    raise PolicyParseError('Multipath branch is not canonical')
                if len(part) > 10 or int(part) >= 0x80000000:
                    raise PolicyResourceError('Multipath branch is too large')
                branch_values.append(int(part))
            if branch_values[0] == branch_values[1]:
                raise PolicyParseError('Receive and change branches must be different')
            suffix = '/<{};{}>/*'.format(branch_values[0], branch_values[1])
            next_position = suffix_end + 3
        else:
            raise PolicyParseError('Extended keys must end in /** or /<M;N>/*')

        if key_info not in key_values:
            if len(key_values) >= MAX_KEYS:
                raise PolicyResourceError('Descriptor contains too many extended keys')
            key_values.append(key_info)
        key_index = key_values.index(key_info)
        output.append('@{}{}'.format(key_index, suffix))
        position = next_position

    template = ''.join(output)
    return template, tuple(key_values)


def format_policy_descriptor(template, keys):
    """Expand a policy template into a full descriptor without its checksum."""
    # Replace higher indexes first so @1 cannot match the start of @10.
    for index in range(len(keys) - 1, -1, -1):
        template = template.replace('@{}'.format(index), keys[index].canonical())
    return template


class DerivedPolicyOutput:
    __slots__ = ('policy_id', 'branch', 'index', 'witness_script',
                 'redeem_script', 'script_pubkey', 'address',
                 'internal_key', 'merkle_root', 'leaves')

    def __init__(self, policy_id, branch, index, witness_script,
                 script_pubkey, address, redeem_script=None,
                 internal_key=None, merkle_root=None, leaves=()):
        self.policy_id = policy_id
        self.branch = branch
        self.index = index
        self.witness_script = witness_script
        self.redeem_script = redeem_script
        self.script_pubkey = script_pubkey
        self.address = address
        # Taproot only: the x-only internal key, the tree's merkle root, and a
        # TapLeafInfo for each leaf in descriptor order.
        self.internal_key = internal_key
        self.merkle_root = merkle_root
        self.leaves = leaves


class MiniscriptPolicy:
    __slots__ = ('name', 'network', 'template', 'keys', 'owned_key_indexes',
                 'miniscript', 'context', 'internal_key', 'script_tree', 'leaves',
                 'policy_id', 'key_names', 'mac')

    def __init__(self, name, network, template, keys, owned_key_indexes,
                 key_names=None, registering=False):
        if not isinstance(name, str) or not name or len(name) > MAX_POLICY_NAME_LENGTH:
            raise PolicyParseError('Policy name must contain 1 to {} characters'.format(MAX_POLICY_NAME_LENGTH))
        try:
            name.encode('ascii')
        except UnicodeError:
            raise PolicyParseError('Policy name must contain ASCII only')
        if name != name.strip() or any(ord(ch) < 32 or ord(ch) > 126 for ch in name):
            raise PolicyParseError('Policy name must use printable ASCII without outer whitespace')
        if network not in ('BTC', 'TBTC'):
            raise PolicyParseError('Unsupported policy network')
        if not isinstance(template, str) or len(template) > MAX_TEMPLATE_LENGTH:
            raise PolicyParseError('Policy must use a bounded descriptor template')
        try:
            template.encode('ascii')
        except UnicodeError:
            raise PolicyParseError('Policy template must contain ASCII only')

        internal_key = None
        script_tree = None
        leaves = ()
        if template.startswith('wsh(') and template.endswith(')'):
            context = 'wsh'
            # Checks added after 2.4.0 apply to new registrations only, so a policy
            # registered before them still loads and is restored from backups.
            miniscript = Parser(template[4:-1], single_colon=registering).parse()
            if registering and not satisfiable(miniscript):
                raise PolicyTypeError('No spending path of this policy can ever be satisfied')
            # Script size and opcode costs do not depend on derived key bytes.
            # Reject unsafe policies before registration, not just at derivation.
            compile_miniscript(miniscript, lambda *_: b'\x02' + bytes(32), 0, 0,
                               hash160_fn=lambda _: bytes(20))
            key_expressions = list(iter_policy_keys(miniscript))
        elif template.startswith('tr(') and template.endswith(')'):
            context = 'tr'
            # Each leaf is its own Miniscript; there is no single one.
            miniscript = None
            pair = _split_taproot_pair(template[3:-1])
            if pair is None:
                raise PolicyParseError('Taproot policies must be tr(KEY,TREE)')
            internal_text, tree_text = pair
            internal_key = Parser('pk_k(' + internal_text + ')').parse().value
            script_tree = _parse_taproot_tree(tree_text)
            leaves = tuple(_taproot_leaves(script_tree))
            key_expressions = [internal_key]
            for leaf in leaves:
                # Size limits, before registration, as for P2WSH.
                compile_miniscript(leaf, lambda *_: bytes(32), 0, 0, 'tr')
                key_expressions.extend(iter_policy_keys(leaf))
            # Across the whole tree, as for one P2WSH Miniscript.
            check_key_expressions(key_expressions)
        else:
            raise UnsupportedPolicyError('Wallet policies must use a top-level wsh or tr descriptor')

        if not 1 <= len(keys) <= MAX_KEYS:
            raise PolicyResourceError('Policy must contain between 1 and {} keys'.format(MAX_KEYS))
        parsed_keys = tuple(key if isinstance(key, KeyInfo) else KeyInfo.parse(key) for key in keys)
        canonical_keys = [key.canonical() for key in parsed_keys]
        if len(set(canonical_keys)) != len(canonical_keys):
            raise PolicyParseError('Policy key information entries must be distinct')

        indexes = [key.index for key in key_expressions]
        expected = list(range(len(parsed_keys)))
        first_seen = []
        for index in indexes:
            if index not in first_seen:
                first_seen.append(index)
        if first_seen != expected or set(indexes) != set(expected):
            raise PolicyParseError('Key placeholders must reference every key in @0, @1 order')

        owned = tuple(owned_key_indexes)
        if len(owned) != 1 or owned[0] not in expected:
            raise PolicyParseError('Policies require exactly one Passport-owned policy key')
        if parsed_keys[owned[0]].fingerprint is None:
            raise PolicyParseError("Passport's key needs its origin")
        for index, key in enumerate(parsed_keys):
            # validate_extended_keys() checks it's BIP341's unspendable point.
            if key.fingerprint is None and not (
                    context == 'tr' and internal_key.index == index and
                    indexes.count(index) == 1):
                raise PolicyParseError(
                    'Only an unspendable Taproot internal key may come without its origin')
        if context == 'tr' and parsed_keys[internal_key.index].fingerprint is None and \
                not any(satisfiable(leaf) for leaf in leaves):
            # With no key path, a leaf must be able to spend, as one path of a P2WSH
            # policy must. No release registered a Taproot policy without this check.
            raise PolicyTypeError('No spending path of this policy can ever be satisfied')
        # A Taproot policy's leaves are separate ways to spend, and so is its key path, which
        # takes one signature.
        scripts = (miniscript,) if context == 'wsh' else leaves
        for index in expected:
            if max(_max_key_uses_per_path(script, index) for script in scripts) <= 1:
                continue
            if index == owned[0]:
                raise PolicyParseError(
                    'A spending path cannot require more than one Passport signature')
            # A key that signs twice in one path counts as two signers in the review, so
            # fewer people could spend than it says. No release registered a Taproot policy
            # without this check.
            if registering or context == 'tr':
                raise PolicyParseError(
                    'A spending path cannot require more than one signature from the same key')
        if key_names is None:
            names = ('',) * len(parsed_keys)
        else:
            names = tuple(key_names)
            if len(names) != len(parsed_keys):
                raise PolicyParseError('Policy key names do not match its key vector')
            for key_name in names:
                if not isinstance(key_name, str) or len(key_name) > MAX_KEY_NAME_LENGTH:
                    raise PolicyParseError(
                        'Key names may contain up to {} characters'.format(
                            MAX_KEY_NAME_LENGTH))
                try:
                    key_name.encode('ascii')
                except UnicodeError:
                    raise PolicyParseError('Key names must contain ASCII only')
                if key_name != key_name.strip() or any(
                        ord(char) < 32 or ord(char) > 126 for char in key_name):
                    raise PolicyParseError(
                        'Key names must use printable ASCII without outer whitespace')

        self.name = name
        self.network = network
        self.template = template
        self.keys = parsed_keys
        self.owned_key_indexes = owned
        self.miniscript = miniscript
        self.context = context
        self.internal_key = internal_key
        self.script_tree = script_tree
        self.leaves = leaves
        self.key_names = names
        self.policy_id = self.calculate_id()
        # See registration_mac.py.
        self.mac = None

        if self._record_length() > MAX_POLICY_RECORD_LENGTH:
            raise PolicyResourceError('Serialized policy exceeds {} bytes'.format(MAX_POLICY_RECORD_LENGTH))

    @classmethod
    def from_descriptor(cls, name, network, descriptor, keys, owned_key_indexes,
                        require_checksum=True):
        body, _ = split_checksum(descriptor, require=require_checksum)
        return cls(name, network, body, keys, owned_key_indexes)

    @classmethod
    def from_multipath_descriptor(cls, name, network, descriptor,
                                  owned_key_indexes, require_checksum=True):
        template, keys = descriptor_to_policy_template(descriptor, require_checksum)
        return cls(name, network, template, keys, owned_key_indexes)

    def validate_extended_keys(self, chain):
        """Decode all xpubs and verify network, depth, and public-key uniqueness."""
        if getattr(chain, 'ctype', None) != self.network:
            raise PolicyMismatchError('Policy network does not match the active network')
        from public_constants import AF_P2SH
        x_coordinates = set()
        for key in self.keys:
            try:
                node = chain.deserialize_node(key.xpub, AF_P2SH)
            except BaseException:
                raise PolicyParseError('Extended public key could not be decoded for this network')
            public_key = bytes(node.public_key())
            if key.fingerprint is None:
                # The only key allowed without an origin: an unspendable internal key.
                if public_key != NUMS_PUBLIC_KEY:
                    raise PolicyParseError('A key without its origin must be the unspendable NUMS key')
            elif node.depth() != len(key.path):
                raise PolicyParseError('Extended key depth does not match its origin path')
            # A key and its negation share one private key: compare x-coordinates.
            if public_key[1:] in x_coordinates:
                raise PolicyParseError('Extended public keys resolve to duplicate public keys')
            x_coordinates.add(public_key[1:])
        return True

    def verify_owned_key(self, chain, derive_node):
        """Prove the declared owned xpub against the current seed.

        ``derive_node`` receives the numeric origin path and must return the
        current seed's HD node at that path.  The complete serialized xpub is
        compared; a fingerprint match alone is never sufficient.
        """
        from public_constants import AF_P2SH
        owned_index = self.owned_key_indexes[0]
        key = self.keys[owned_index]
        node = derive_node(key.path)
        try:
            derived_xpub = chain.serialize_public(node, AF_P2SH)
        finally:
            try:
                from stash import blank_object
                blank_object(node)
            except ImportError:  # pragma: no cover - CPython host tests
                pass
        if derived_xpub != key.xpub:
            raise PolicyMismatchError('Passport-owned extended key does not match the current seed')
        return True

    @classmethod
    def deserialize(cls, record):
        if not isinstance(record, dict) or record.get('v') != POLICY_FORMAT_VERSION:
            raise PolicyParseError('Unsupported wallet-policy record version')
        policy = cls(record.get('n'), record.get('net'), record.get('t'),
                     record.get('k', ()), record.get('o', ()),
                     record.get('kn'))
        stored_id = record.get('id')
        if stored_id != policy.policy_id:
            raise PolicyParseError('Stored policy identity does not match its contents')
        policy.mac = record.get('mac')
        return policy

    def mac_fields(self):
        # What decides the policy's addresses and signing. Not the names, so renaming
        # keeps the MAC.
        fields = ['policy', self.network, self.template, len(self.keys)]
        fields.extend(key.canonical() for key in self.keys)
        fields.extend(self.owned_key_indexes)
        return fields

    def calculate_id(self):
        try:
            from trezorcrypto import sha256
        except ImportError:  # pragma: no cover - CPython host tests
            from hashlib import sha256

        digest = sha256(b'Passport Wallet Policy\x00')
        digest.update(bytes([POLICY_FORMAT_VERSION]))
        digest.update(_encode_field(self.network))
        digest.update(_encode_field(self.template))
        digest.update(_compact_size(len(self.keys)))
        for key in self.keys:
            digest.update(_encode_field(key.canonical()))
        return hexlify(digest.digest()).decode('ascii')

    def owned_key(self):
        return self.keys[self.owned_key_indexes[0]]

    @property
    def registration_id(self):
        # The policy ID is the same for every signer. A seed and its passphrase wallet can
        # be two of them, and each registers the policy with its own key.
        return '{}:{}'.format(self.policy_id, self.owned_key_indexes[0])

    def _script_ids(self):
        # The receive and change scripts' identities, with a hash that names each derived
        # key in its place.
        def resolve(key_index, branch, _):
            name = _sha256('{}/{}'.format(self.keys[key_index].canonical(), branch).encode())
            return name if self.context == 'tr' else b'\x02' + name

        ids = set()
        for branch in (0, 1):
            if self.context == 'tr':
                from taproot import taproot_tree_helper
                _, merkle_root = taproot_tree_helper(self._compile_tree(self.script_tree, resolve, branch, 0))
                ids.add(resolve(self.internal_key.index, self.internal_key.branches[branch], 0) + merkle_root)
            else:
                ids.add(_sha256(compile_miniscript(self.miniscript, resolve, branch, 0, 'wsh')))
        return ids

    def same_wallet(self, other):
        """Whether both give the same addresses to the same keys, however each template is
        written: pk() is c:pk_k(), and /** is /<0;1>/*. The policy ID hashes the text."""
        if self.policy_id == other.policy_id:
            return True
        if self.network != other.network or self.context != other.context or \
                {key.canonical() for key in self.keys} != {key.canonical() for key in other.keys}:
            return False
        return self._script_ids() == other._script_ids()

    def serialize(self):
        record = {
            'v': POLICY_FORMAT_VERSION,
            'id': self.policy_id,
            'n': self.name,
            'net': self.network,
            't': self.template,
            'k': [key.canonical() for key in self.keys],
            'o': list(self.owned_key_indexes),
        }
        if any(self.key_names):
            record['kn'] = list(self.key_names)
        if self.mac:
            record['mac'] = self.mac
        return record

    def _record_length(self):
        # len(json.dumps(self.serialize())), without a free block as long as the record.
        length = 0
        for name, value in self.serialize().items():
            # The braces, colons and commas come to four characters for each entry, and the
            # brackets and commas of a list to two for each item.
            length += len(json.dumps(name)) + 4
            if isinstance(value, list):
                length += sum(len(json.dumps(item)) + 2 for item in value)
            else:
                length += len(json.dumps(value))
        return length

    def format_overview(self):
        # Kept as a compact compatibility entry point for callers that only
        # support one page. Import and view flows use all semantic review pages.
        return self.format_review_pages()[0]

    @staticmethod
    def _format_origin_path(path):
        result = 'm'
        for value in path:
            result += '/{}{}'.format(value & 0x7fffffff,
                                     "'" if value & 0x80000000 else '')
        return result

    def format_details(self):
        from policy_display import _escape
        lines = ['Technical details',
                 'Full descriptor\n' + _escape(self.full_descriptor())]
        for index, key in enumerate(self.keys):
            if key.fingerprint is None:
                lines.append('Key {} - Unspendable\nNo one can sign with this key\n{}'.format(
                    index + 1, key.xpub))
                continue
            if index in self.owned_key_indexes:
                role = 'This Passport'
            elif self.key_names[index]:
                role = _escape(self.key_names[index])
            else:
                role = 'External key'
            lines.append('Key {} - {}\nFingerprint {}\nPath {}\n{}'.format(
                index + 1, role, key.fingerprint.upper(),
                self._format_origin_path(key.path), key.xpub))
        from miniscript import policy_timelocks
        timelocks = []
        for node in (self.leaves if self.context == 'tr' else (self.miniscript,)):
            timelocks.extend(policy_timelocks(node))
        for kind, value in timelocks:
            if kind == 'older' and value & (1 << 22):
                units = value & 0xffff
                lines.append('older({}): {} x 512 = {} seconds'.format(value, units, units * 512))
        lines.append('Internal policy ID\n' + self.policy_id)
        # Each part is shown as its own label, so no free block has to hold the whole text.
        # Each but the last ends with the blank line that separates it from the next.
        return [line + '\n' for line in lines[:-1]] + lines[-1:]

    def full_descriptor(self, with_checksum=True):
        descriptor = format_policy_descriptor(self.template, self.keys)
        if with_checksum:
            from descriptor import append_checksum
            return append_checksum(descriptor)
        return descriptor

    def descriptor_check(self):
        return self.full_descriptor().rsplit('#', 1)[1].upper()

    def format_review_pages(self):
        from policy_display import format_review_pages
        return format_review_pages(self)

    def format_confirmation(self):
        from policy_display import format_confirmation
        return format_confirmation(self)

    def format_signing_pages(self, compatible_indexes=None, unusable_indexes=()):
        from policy_display import format_signing_pages
        return format_signing_pages(self, compatible_indexes, unusable_indexes)

    def _renamed(self, name, key_names):
        policy = MiniscriptPolicy(name, self.network, self.template, self.keys,
                                  self.owned_key_indexes, key_names)
        policy.mac = self.mac
        return policy

    def rename(self, name):
        return self._renamed(name, self.key_names)

    def name_key(self, key_index, name):
        if key_index < 0 or key_index >= len(self.keys):
            raise PolicyParseError('Policy key index is outside the key vector')
        names = list(self.key_names)
        names[key_index] = name
        return self._renamed(self.name, names)

    def name_keys(self, names):
        return self._renamed(self.name, names)

    def _key_expressions(self):
        if self.context != 'tr':
            return list(iter_policy_keys(self.miniscript))
        expressions = [self.internal_key]
        for leaf in self.leaves:
            expressions.extend(iter_policy_keys(leaf))
        return expressions

    def _resolver(self, chain, derived=None):
        # With a dict, also records each key by (key index, branch): each is derived
        # once, and a key that two expressions derive is refused.
        def resolve(key_index, branch, address_index):
            if derived is not None and (key_index, branch) in derived:
                return derived[(key_index, branch)]
            from public_constants import AF_P2SH
            key = self.keys[key_index]
            # AF_P2SH selects the standard xpub/tpub version rather than a
            # script-specific SLIP132 serialization.
            node = chain.deserialize_node(key.xpub, AF_P2SH)
            if key.fingerprint is not None and node.depth() != len(key.path):
                raise PolicyMismatchError('Extended key depth does not match its origin path')
            node.derive(branch, True)
            node.derive(address_index, True)
            progress.refresh()
            public_key = bytes(node.public_key())
            if self.context != 'wsh':
                public_key = public_key[1:]
            if derived is not None:
                if public_key[-32:] in (known[-32:] for known in derived.values()):
                    raise PolicyMismatchError('Policy derives a repeated public key')
                derived[(key_index, branch)] = public_key
            return public_key
        return resolve

    def _derive_with_paths(self, branch, index, chain, derived=None):
        """Derive the output and the exact PSBT derivation map it requires: each key
        with an origin mapped to its path, and to its key index."""
        if derived is None:
            derived = {}
        output = self.derive(branch, index, chain, self._resolver(chain, derived))
        expected_paths = {}
        expected_key_indexes = {}
        for (key_index, child_branch), public_key in derived.items():
            key = self.keys[key_index]
            if key.fingerprint is not None:
                expected_paths[public_key] = [_fingerprint_int(key.fingerprint)] + \
                    list(key.path) + [child_branch, index]
                expected_key_indexes[public_key] = key_index
        return output, expected_paths, expected_key_indexes

    def _address_candidates(self, context, paths, my_xfp):
        # Each (branch, address index) that a PSBT path for Passport's key names.
        if self.context != context:
            raise PolicyMismatchError('Policy is for another script type')
        owned_index = self.owned_key_indexes[0]
        owned_key = self.keys[owned_index]
        owned_fingerprint = _fingerprint_int(owned_key.fingerprint)
        if owned_fingerprint != my_xfp:
            raise PolicyMismatchError('Registered policy belongs to another seed')
        owned_expressions = [key for key in self._key_expressions() if key.index == owned_index]
        prefix = [owned_fingerprint] + list(owned_key.path)
        candidates = set()
        for path in paths:
            if len(path) != len(prefix) + 2 or list(path[:len(prefix)]) != prefix:
                continue
            child_branch, address_index = path[-2:]
            if child_branch >= 0x80000000 or address_index >= 0x80000000:
                continue
            for expression in owned_expressions:
                for branch in (0, 1):
                    if expression.branches[branch] == child_branch:
                        candidates.add((branch, address_index))
        return candidates

    def match_derivations(self, subpaths, utxo_script_pubkey, witness_script,
                          chain, my_xfp):
        """Resolve branch/index and exactly match a P2WSH PSBT scope."""
        candidates = self._address_candidates('wsh', subpaths.values(), my_xfp)
        matches = []
        for branch, address_index in candidates:
            try:
                derived, expected_paths, expected_key_indexes = self._derive_with_paths(
                    branch, address_index, chain)
                if derived.script_pubkey != bytes(utxo_script_pubkey):
                    continue
                if witness_script is not None and \
                        derived.witness_script != bytes(witness_script):
                    continue
                if set(expected_paths) != set(subpaths):
                    continue
                if any(expected_paths[key] != list(subpaths[key]) for key in expected_paths):
                    continue
                matches.append((derived, expected_paths, expected_key_indexes))
            except (WalletPolicyError, ValueError, TypeError):
                continue

        if not matches:
            raise PolicyMismatchError('PSBT scripts and derivations do not match the registered policy')
        if len(matches) != 1:
            raise PolicyMismatchError('PSBT derivation matches the policy ambiguously')
        return matches[0]

    def make_spend_plan(self, input_index, subpaths, utxo_script_pubkey,
                        witness_script, chain, my_xfp, sighash_type):
        if self.context != 'wsh':
            raise PolicyMismatchError('P2WSH spend matching requires a wsh policy')
        if sighash_type != 1:
            raise PolicyMismatchError('P2WSH wallet policies require SIGHASH_ALL')
        derived, expected_paths, expected_key_indexes = self.match_derivations(
            subpaths, utxo_script_pubkey, witness_script, chain, my_xfp)
        owned_index = self.owned_key_indexes[0]
        owned_pubkeys = [public_key for public_key, key_index in expected_key_indexes.items()
                         if key_index == owned_index]
        if not owned_pubkeys:
            raise PolicyMismatchError('Policy did not derive a Passport signing key')
        owned_signing_keys = tuple(
            (expected_paths[public_key], public_key) for public_key in owned_pubkeys)
        owned_path, owned_pubkey = owned_signing_keys[0]
        from miniscript import policy_timelocks
        from spend_plan import SpendPlan
        return SpendPlan(
            self.policy_id, input_index, derived.branch, derived.index, 'p2wsh',
            owned_path, owned_pubkey, sighash_type,
            script_pubkey=derived.script_pubkey,
            witness_script=derived.witness_script,
            timelocks=policy_timelocks(self.miniscript),
            owned_signing_keys=owned_signing_keys)

    def _compile_tree(self, tree, resolver, branch, index):
        if isinstance(tree, list):
            return [self._compile_tree(side, resolver, branch, index) for side in tree]
        return (TAPSCRIPT_LEAF_VERSION, compile_miniscript(tree, resolver, branch, index, 'tr'))

    def _derive_taproot(self, branch, index, chain, resolver):
        from taproot import tagged_hash, taproot_tree_helper, tweak_internal_key
        # x-only: tweak_internal_key() refuses any other size.
        internal_key = bytes(resolver(self.internal_key.index,
                                      self.internal_key.branches[branch], index))

        paths, merkle_root = taproot_tree_helper(
            self._compile_tree(self.script_tree, resolver, branch, index))
        try:
            parity, output_key = tweak_internal_key(internal_key, merkle_root)
        except ValueError:
            raise PolicyMismatchError('Taproot internal key cannot be tweaked')
        leaves = tuple(
            TapLeafInfo(script,
                        tagged_hash('TapLeaf', bytes([version]) + _compact_size(len(script)) + script),
                        bytes([version | parity]) + internal_key + path)
            for (version, script), path in paths)
        script_pubkey = b'\x51\x20' + output_key
        try:
            address = chain.render_address(script_pubkey)
        except AttributeError:  # Host tests may use a minimal chain stub.
            address = None
        return DerivedPolicyOutput(self.policy_id, branch, index, None, script_pubkey,
                                   address, internal_key=internal_key,
                                   merkle_root=merkle_root, leaves=leaves)

    def _derive_taproot_with_paths(self, branch, index, chain):
        """Derive a Taproot output and the exact TAP_BIP32 entries a PSBT needs for it.

        Returns the output; each key with an origin, x-only, mapped to its path and
        the set of leaf hashes it appears in; and each leaf's keys, as (x-only key,
        key index) pairs.
        """
        derived_keys = {}
        derived, paths, _ = self._derive_with_paths(branch, index, chain, derived_keys)
        expected = {xonly: (path, set()) for xonly, path in paths.items()}
        leaf_keys = []
        for node, leaf in zip(self.leaves, derived.leaves):
            keys = tuple((derived_keys[(expression.index, expression.branches[branch])],
                          expression.index) for expression in iter_policy_keys(node))
            for xonly, _ in keys:
                if xonly in expected:
                    expected[xonly][1].add(leaf.leaf_hash)
            leaf_keys.append(keys)
        return derived, expected, tuple(leaf_keys)

    def match_taproot_derivations(self, tap_subpaths, leaf_scripts, internal_key,
                                  merkle_root, utxo_script_pubkey, chain, my_xfp):
        """Resolve branch/index and exactly match a Taproot PSBT input's BIP371 fields.

        tap_subpaths maps each x-only key to (path, leaf hashes); leaf_scripts maps
        each control block to its script followed by the leaf version. The internal
        key and merkle root are None when the PSBT leaves them out.
        """
        candidates = self._address_candidates(
            'tr', [path for path, _ in tap_subpaths.values()], my_xfp)
        if len(candidates) > 1:
            # An exact match lists Passport's keys at one address only. More candidates
            # can't match, and each would cost deriving the whole policy.
            raise PolicyMismatchError('PSBT Taproot fields do not match the registered policy')

        provided = {bytes(xonly): (list(path), set(bytes(leaf_hash) for leaf_hash in hashes))
                    for xonly, (path, hashes) in tap_subpaths.items()}
        matches = []
        for branch, address_index in candidates:
            try:
                derived, expected, leaf_keys = self._derive_taproot_with_paths(
                    branch, address_index, chain)
            except (WalletPolicyError, ValueError, TypeError):
                continue
            if derived.script_pubkey != bytes(utxo_script_pubkey):
                continue
            if internal_key is not None and bytes(internal_key) != derived.internal_key:
                continue
            if merkle_root is not None and bytes(merkle_root) != derived.merkle_root:
                continue
            # Every leaf script given is one of the policy's, under its own control block.
            leaves = {leaf.control_block: leaf for leaf in derived.leaves}
            if any(bytes(control_block) not in leaves or
                   bytes(script) != leaves[bytes(control_block)].script + bytes([TAPSCRIPT_LEAF_VERSION])
                   for control_block, script in leaf_scripts.items()):
                continue
            # The derivations are exactly the policy's keys with an origin, each at its
            # path and with every leaf it's in. An entry for the unspendable internal
            # key, which has no origin, adds nothing and is ignored.
            listed = dict(provided)
            if derived.internal_key not in expected:
                listed.pop(derived.internal_key, None)
            if set(listed) != set(expected) or any(
                    listed[xonly][0] != path or listed[xonly][1] != hashes
                    for xonly, (path, hashes) in expected.items()):
                continue
            matches.append((derived, expected, leaf_keys))

        if not matches:
            raise PolicyMismatchError('PSBT Taproot fields do not match the registered policy')
        return matches[0]

    def match_taproot_change(self, tap_subpaths, script_pubkey, internal_key, tap_tree,
                             chain, my_xfp):
        """Match a Taproot output to an address of this policy, as for an input.

        Its derivations must be exactly the policy's. The internal key and the
        PSBT_OUT_TAP_TREE are optional. A tree given must be the policy's, with its
        branches' children in either order, as the merkle root doesn't depend on it:
        Liana puts the child with the smaller hash first.
        """
        derived, _, _ = self.match_taproot_derivations(
            tap_subpaths, {}, internal_key, None, script_pubkey, chain, my_xfp)
        if tap_tree is not None and \
                _tap_tree_merkle_root(tap_tree, len(derived.leaves)) != derived.merkle_root:
            raise PolicyMismatchError('PSBT Taproot tree does not match the registered policy')
        return derived

    def make_taproot_spend_plan(self, input_index, tap_subpaths, leaf_scripts, internal_key,
                                merkle_root, utxo_script_pubkey, chain, my_xfp, sighash_type,
                                signed=()):
        """What Passport signs for one Taproot input: the key path if its key is the
        internal key, and each leaf the PSBT includes that has one of its keys, unless
        signed already holds that key and leaf hash. The review and the signer both
        read the plan, so they can't differ.

        None if there is nothing: the input is the policy's, for other signers.
        """
        if sighash_type not in (0, 1):
            raise PolicyMismatchError('Taproot wallet policies require SIGHASH_DEFAULT or SIGHASH_ALL')
        derived, expected, leaf_keys = self.match_taproot_derivations(
            tap_subpaths, leaf_scripts, internal_key, merkle_root, utxo_script_pubkey,
            chain, my_xfp)
        owned_index = self.owned_key_indexes[0]
        targets = []
        # Where each target is in the policy: None for the key path, else the leaf's
        # position in self.leaves.
        leaves = []
        if self.internal_key.index == owned_index:
            targets.append((expected[derived.internal_key][0], derived.internal_key, None))
            leaves.append(None)
        given = set(bytes(control_block) for control_block in leaf_scripts)
        for position, (leaf, keys) in enumerate(zip(derived.leaves, leaf_keys)):
            if leaf.control_block not in given:
                continue
            for xonly, key_index in keys:
                if key_index == owned_index and xonly + leaf.leaf_hash not in signed:
                    targets.append((expected[xonly][0], xonly, leaf.leaf_hash))
                    leaves.append(position)
        if not targets:
            return None
        from spend_plan import TaprootSpendPlan
        return TaprootSpendPlan(self.policy_id, input_index, derived.branch, derived.index,
                                sighash_type, derived.script_pubkey, derived.internal_key,
                                derived.merkle_root, targets, leaves)

    def derive(self, branch, index, chain, key_resolver=None):
        if getattr(chain, 'ctype', None) != self.network:
            raise PolicyMismatchError('Policy network does not match the active network')
        resolver = key_resolver or self._resolver(chain)
        if self.context == 'tr':
            return self._derive_taproot(branch, index, chain, resolver)
        witness_script = compile_miniscript(
            self.miniscript, resolver, branch, index, 'wsh')
        digest = _sha256(witness_script)
        script_pubkey = b'\x00\x20' + digest
        try:
            from public_constants import AF_P2WSH
            address = chain.p2sh_address(AF_P2WSH, witness_script)
        except ImportError:  # Host tests may use a minimal chain stub.
            address = None
        return DerivedPolicyOutput(self.policy_id, branch, index, witness_script,
                                   script_pubkey, address)

    def match_scripts(self, branch, index, chain, utxo_script_pubkey,
                      witness_script=None, key_resolver=None):
        derived = self.derive(branch, index, chain, key_resolver)
        if bytes(utxo_script_pubkey) != derived.script_pubkey:
            raise PolicyMismatchError('UTXO script does not match the registered policy')
        if self.context == 'wsh' and witness_script is not None and \
                bytes(witness_script) != derived.witness_script:
            raise PolicyMismatchError('PSBT witness script does not match the registered policy')
        return derived


def _registration_id(record):
    try:
        return '{}:{}'.format(record['id'], record['o'][0])
    except (IndexError, KeyError, TypeError):
        return None


class WalletPolicyRegistry:
    """Validated storage facade; corrupt records are quarantined, never used."""

    def __init__(self, settings=None):
        if settings is None:
            from common import settings as global_settings
            settings = global_settings
        self.settings = settings
        self.invalid_records = []

    def _records(self):
        records = self.settings.get(POLICY_STORAGE_KEY, [])
        return records if isinstance(records, list) else []

    def for_each(self, use, fingerprint=None, registration_id=None):
        # Calls use() with each policy and its registration_mac state, used or not. One at a
        # time: a parsed policy takes much more memory than its record.
        from registration_mac import RegistrationKey
        self.invalid_records = []
        with RegistrationKey(settings=self.settings) as key:
            for record in self._records():
                policy = None  # Before the next one is parsed, also when this one was skipped.
                if registration_id is not None and _registration_id(record) != registration_id:
                    continue
                try:
                    policy = MiniscriptPolicy.deserialize(record)
                    if fingerprint is not None:
                        owned = policy.keys[policy.owned_key_indexes[0]].fingerprint
                        if owned.lower() != fingerprint.lower():
                            continue
                except (WalletPolicyError, TypeError, KeyError, ValueError) as exc:
                    self.invalid_records.append((record, str(exc)))
                    continue
                # Outside the try: a failure to read the seed isn't a corrupt record.
                use(policy, key.state(policy))

    def list_states(self, fingerprint=None, registration_id=None):
        found = []
        self.for_each(lambda policy, state: found.append((policy, state)), fingerprint, registration_id)
        return found

    def iter_policies(self, fingerprint=None):
        # Only those whose MAC matches.
        from registration_mac import VERIFIED
        for policy, state in self.list_states(fingerprint):
            if state == VERIFIED:
                yield policy

    def iter_all(self, fingerprint=None, include_legacy=True):
        for policy in self.iter_policies(fingerprint):
            yield policy
        if include_legacy:
            from multisig_wallet import MultisigWallet
            from policy_multisig import StandardMultisigPolicy
            if fingerprint is None:
                wallets = MultisigWallet.iter_wallets()
            else:
                from utils import str2xfp
                wallets = MultisigWallet.get_by_xfp(str2xfp(fingerprint))
            for wallet in wallets:
                yield StandardMultisigPolicy(wallet)

    def _states_of(self, registration_id):
        # No policy has None as its ID, but list_states() takes it as all of them.
        if registration_id is None:
            return []
        return self.list_states(registration_id=registration_id)

    def get(self, registration_id):
        from registration_mac import VERIFIED
        for policy, state in self._states_of(registration_id):
            if state == VERIFIED:
                return policy
        return None

    def in_backups(self, policy):
        # Backups leave out the policies of a passphrase wallet (see render_backup_contents()).
        from utils import xfp2str
        return policy.owned_key().fingerprint == xfp2str(self.settings.get('root_xfp')).lower()

    def find(self, registration_id):
        # The policy and its state, also one held back or refused by its MAC.
        found = self._states_of(registration_id)
        return found[0] if found else (None, None)

    def find_same(self, policy):
        # As find(), for this wallet and signer under any policy ID. One in use comes before
        # a copy held back or refused.
        found = [None, None]
        owned = policy.owned_key().canonical()

        def compare(saved, state):
            if (found[0] is None or state < found[1]) and saved.owned_key().canonical() == owned and \
                    saved.same_wallet(policy):
                found[:] = saved, state

        self.for_each(compare)
        return found[0], found[1]

    def save(self, policy):
        from registration_mac import RegistrationKey
        records = list(self._records())
        if any(_registration_id(record) == policy.registration_id for record in records) or \
                self.find_same(policy)[0] is not None:
            raise PolicyParseError('This wallet policy is already registered')
        with RegistrationKey(settings=self.settings) as key:
            records.append(key.sign(policy))
        # Only a new policy leaves this much room. A change to a saved one just has to fit, so
        # that one can always be deleted to make room.
        self.settings.check_room(POLICY_STORAGE_KEY, records, SETTINGS_HEADROOM)
        self.settings.set(POLICY_STORAGE_KEY, records)

    def approve(self, policy):
        # Keeps a policy saved without a MAC, as the user checked it.
        from registration_mac import RegistrationKey
        with RegistrationKey(settings=self.settings) as key:
            key.sign(policy)
        self._update(policy.registration_id, lambda _: policy)

    def delete(self, registration_id):
        records = [record for record in self._records() if _registration_id(record) != registration_id]
        self.settings.set(POLICY_STORAGE_KEY, records)

    def _update(self, registration_id, change):
        records = list(self._records())
        for position, record in enumerate(records):
            if _registration_id(record) == registration_id:
                records[position] = change(MiniscriptPolicy.deserialize(record)).serialize()
                self.settings.set(POLICY_STORAGE_KEY, records)
                return
        raise PolicyParseError('Wallet policy was not found')

    def rename(self, registration_id, name):
        self._update(registration_id, lambda policy: policy.rename(name))

    def rename_key(self, registration_id, key_index, name):
        self._update(registration_id, lambda policy: policy.name_key(key_index, name))

    def rename_keys(self, registration_id, names):
        self._update(registration_id, lambda policy: policy.name_keys(names))
