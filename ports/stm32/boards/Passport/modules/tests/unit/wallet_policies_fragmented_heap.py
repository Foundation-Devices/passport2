# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The Wallet Policies menu opens, and a policy is found, on a heap with no free block as long
# as a policy's record. After a long session there may be none.

import gc

import chains
import common
import trezorcrypto
import ujson

from menus import wallet_policy_menu
from registration_mac import VERIFIED
from utils import xfp2str
from wallet_policy import MiniscriptPolicy, WalletPolicyRegistry

HOLE_SIZE = 512
BTC = chains.get_chain('BTC')
ROOTS = [trezorcrypto.bip32.from_seed(bytes(range(start, start + 64)), 'secp256k1') for start in (0, 64, 128)]
MY_XFP = ROOTS[0].my_fingerprint()


class Seed:
    def fetch(self):
        return bytearray(range(1, 73))


class Settings:
    temporary_mode = False

    def __init__(self):
        self.values = {'xfp': MY_XFP, 'chain': 'BTC'}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value

    def check_room(self, *_args):
        pass


def policy_key(root):
    node = root.clone()
    for element in (84, 0, 0):
        node.derive(0x80000000 | element)
    return "[%s/84'/0'/0']%s" % (xfp2str(root.my_fingerprint()).lower(), BTC.serialize_public(node))


def fragment_heap(holes, hole_size):
    # Fill the heap, leaving its free memory only in holes of hole_size bytes that can't
    # merge: every other block of a run is freed.
    gc.collect()
    blocks = [None] * (2 * holes)
    for i in range(len(blocks)):
        blocks[i] = bytearray(hole_size)
    ballast = [None] * 100000
    n = 0
    size = 1 << 20
    while size >= 16:
        while n < len(ballast):
            try:
                ballast[n] = bytearray(size)
            except MemoryError:
                break
            n += 1
        size //= 2
    for i in range(0, len(blocks), 2):
        blocks[i] = None
    gc.collect()
    return ballast, blocks


def take_blocks(size):
    taken = []
    while True:
        try:
            taken.append(bytearray(size))
        except MemoryError:
            return taken


def fits(size):
    try:
        bytearray(size)
        return True
    except MemoryError:
        return False


originals = common.settings, common.pa
held = taken = None
try:
    common.settings, common.pa = Settings(), Seed()
    keys = [policy_key(root) for root in ROOTS]
    registry = WalletPolicyRegistry(common.settings)
    names = ['Vault {}'.format(number) for number in range(1, 6)]
    for number, name in enumerate(names):
        registry.save(MiniscriptPolicy(
            name, 'BTC', 'wsh(or_d(multi(2,@0/**,@1/**),and_v(v:pk(@2/**),older(%d))))' % (1000 + number), keys, (0,)))
    record_size = 1 << 20
    for policy in registry.iter_policies():
        record = ujson.dumps(policy.serialize())
        assert policy._record_length() == len(record), (policy._record_length(), len(record))
        record_size = min(record_size, len(record))
    last = policy.registration_id
    # The first time also imports what the menu needs.
    expected = [item['label'] for item in wallet_policy_menu()]
    assert expected[:5] == names, expected
    policy = record = None
    # Named before the fill: a new name can make the table of this file's names grow, which
    # takes a long block.
    labels = found = state = used = None

    held = fragment_heap(128, HOLE_SIZE)
    # Garbage freed after the fill can leave a block a record fits in: hold those too.
    taken = take_blocks(record_size)
    assert not fits(record_size), record_size
    labels = [item['label'] for item in wallet_policy_menu()]
    found, state = registry.find(last)
    used = registry.get(last)
    held = taken = None
    gc.collect()
    assert labels == expected, labels
    assert (found.name, state, used.name) == (names[-1], VERIFIED, names[-1])
finally:
    held = taken = None
    common.settings, common.pa = originals

return_value.write(b'OK')
