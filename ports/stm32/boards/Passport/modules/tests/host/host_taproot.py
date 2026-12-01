# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""CPython stand-in for the firmware's taproot module, which needs trezorcrypto.

The same tagged hashes, script tree and key tweak (BIP341), with the curve
arithmetic in plain Python. Tests install it as sys.modules['taproot'].
"""

import hashlib

_P = 0xfffffffffffffffffffffffffffffffffffffffffffffffffffffffefffffc2f
_N = 0xfffffffffffffffffffffffffffffffebaaedce6af48a03bbfd25e8cd0364141
_G = (0x79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798,
      0x483ada7726a3c4655da4fbfc0e1108a8fd17b448a68554199c47d08ffb10d4b8)


def tagged_hash(tag, msg):
    tag_hash = hashlib.sha256(tag.encode()).digest()
    return hashlib.sha256(tag_hash + tag_hash + msg).digest()


def _compact_size(value):
    if value < 253:
        return bytes([value])
    return b'\xfd' + value.to_bytes(2, 'little')


def _add(left, right):
    if left is None:
        return right
    if right is None:
        return left
    if left[0] == right[0]:
        if (left[1] + right[1]) % _P == 0:
            return None
        slope = 3 * left[0] * left[0] * pow(2 * left[1], _P - 2, _P)
    else:
        slope = (right[1] - left[1]) * pow(right[0] - left[0], _P - 2, _P)
    slope %= _P
    x_value = (slope * slope - left[0] - right[0]) % _P
    return x_value, (slope * (left[0] - x_value) - left[1]) % _P


def _multiply(scalar, point):
    result = None
    while scalar:
        if scalar & 1:
            result = _add(result, point)
        point = _add(point, point)
        scalar >>= 1
    return result


def _lift_x(x_value):
    if x_value >= _P:
        return None
    square = (pow(x_value, 3, _P) + 7) % _P
    y_value = pow(square, (_P + 1) // 4, _P)
    if pow(y_value, 2, _P) != square:
        return None
    return x_value, y_value if y_value % 2 == 0 else _P - y_value


def tweak_internal_key(internal_key, merkle_root):
    tweak = int.from_bytes(tagged_hash('TapTweak', internal_key + merkle_root), 'big')
    if tweak >= _N:
        raise ValueError
    point = _lift_x(int.from_bytes(internal_key, 'big'))
    if point is None:
        raise ValueError
    output = _add(point, _multiply(tweak, _G))
    return output[1] % 2, output[0].to_bytes(32, 'big')


def taproot_tree_helper(script_tree):
    if isinstance(script_tree, tuple):
        leaf_version, script = script_tree
        leaf_hash = tagged_hash('TapLeaf', bytes([leaf_version]) + _compact_size(len(script)) + script)
        return [((leaf_version, script), b'')], leaf_hash
    left, left_hash = taproot_tree_helper(script_tree[0])
    right, right_hash = taproot_tree_helper(script_tree[1])
    leaves = [(leaf, path + right_hash) for leaf, path in left]
    leaves += [(leaf, path + left_hash) for leaf, path in right]
    if right_hash < left_hash:
        left_hash, right_hash = right_hash, left_hash
    return leaves, tagged_hash('TapBranch', left_hash + right_hash)
