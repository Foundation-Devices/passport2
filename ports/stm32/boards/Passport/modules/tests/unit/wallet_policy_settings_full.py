# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A new wallet policy leaves room in the settings. A saved one can be renamed, have its
# signers named and be deleted in that room, and one that can't be saved is said to be
# for lack of room.

import chains
import common
import trezorcrypto
import uasyncio as asyncio

from errors import Error
from ext_settings import ExtSettings, _JSONWriter
from tasks.wallet_policy_task import (delete_wallet_policy_task, rename_wallet_policy_keys_task,
                                      rename_wallet_policy_task, save_wallet_policy_task)
from utils import xfp2str
from wallet_policy import POLICY_STORAGE_KEY, SETTINGS_HEADROOM, MiniscriptPolicy, WalletPolicyRegistry


class Seed:
    def fetch(self):
        return bytearray(range(1, 73))


class MockFlash:
    def __init__(self, size):
        self.data = bytearray(b'\xff' * size)

    def read(self, address, buf):
        buf[:] = self.data[address:address + len(buf)]

    def write(self, address, buf):
        for i in range(len(buf)):
            self.data[address + i] &= buf[i]

    def wait_done(self):
        pass

    def is_busy(self):
        return False

    def sector_erase(self, address):
        self.data[address:address + 4096] = b'\xff' * 4096


SLOT_SIZE = 4096
SLOTS = range(SLOT_SIZE, SLOT_SIZE * 5, SLOT_SIZE)
ROOT = trezorcrypto.bip32.from_seed(bytes(range(64)), 'secp256k1')
COSIGNER = trezorcrypto.bip32.from_seed(bytes(range(64, 128)), 'secp256k1')


def policy_key(root):
    node = root.clone()
    for element in (84, 0, 0):
        node.derive(0x80000000 | element)
    return "[%s/84'/0'/0']%s" % (xfp2str(root.my_fingerprint()).lower(), chains.get_chain('BTC').serialize_public(node))


KEYS = (policy_key(ROOT), policy_key(COSIGNER))


def policy(name, blocks):
    return MiniscriptPolicy(name, 'BTC', 'wsh(or_d(pk(@0/**),and_v(v:pk(@1/**),older(%d))))' % blocks, KEYS, (0,))


def room():
    out = _JSONWriter(bytearray(SLOT_SIZE), SLOT_SIZE)
    out.value(common.settings.current)
    return common.settings.max_json_len - out.pos


def leave_room(size):
    # Saved settings with this much room left.
    common.settings.set('filler', '')
    common.settings.set('filler', 'x' * (room() - size))
    common.settings.save()
    assert room() == size


def policies():
    # Those in memory, after checking that a restart finds the same.
    restarted = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
    restarted.load()
    found = [(item.name, item.key_names[1]) for item in WalletPolicyRegistry(common.settings).iter_policies()]
    assert found == [(item.name, item.key_names[1]) for item in WalletPolicyRegistry(restarted).iter_policies()]
    return found


async def run(task, *args):
    results = []

    async def on_done(error):
        results.append(error)

    await task(on_done, *args)
    return results


async def test_exact_room():
    # A new policy can leave exactly the room it should, counting the longer revision that the
    # second write of its save can have: from 8 to 10, then from 98 to 100.
    only = policy('Only', 144)
    common.settings.set(POLICY_STORAGE_KEY, [])
    before = room()
    assert await run(save_wallet_policy_task, only) == [None]
    size = before - room()
    assert await run(delete_wallet_policy_task, only.registration_id) == [None]

    for revision, spare, result in ((8, 0, Error.USER_SETTINGS_FULL), (98, 1, None)):
        common.settings.current['_revision'] = revision - 2
        leave_room(size + SETTINGS_HEADROOM + spare)
        assert common.settings.current['_revision'] == revision
        assert await run(save_wallet_policy_task, only) == [result]
    assert room() == SETTINGS_HEADROOM
    assert policies() == [('Only', '')]

    assert await run(delete_wallet_policy_task, only.registration_id) == [None]
    common.settings.remove('filler')


async def run_tests():
    await test_exact_room()

    first, second, third = policy('First', 144), policy('Second', 1008), policy('Third', 4320)
    before = room()
    assert await run(save_wallet_policy_task, first) == [None]
    size = before - room()
    assert await run(save_wallet_policy_task, second) == [None]

    # A third policy fits, but would leave less room than it should.
    leave_room(size + SETTINGS_HEADROOM - 50)
    assert await run(save_wallet_policy_task, third) == [Error.USER_SETTINGS_FULL]
    assert policies() == [('First', ''), ('Second', '')]

    # The saved ones can use that room.
    leave_room(100)
    assert await run(rename_wallet_policy_task, first.registration_id, 'Family vault') == [None]
    assert await run(rename_wallet_policy_keys_task, first.registration_id, ['', 'Ann']) == [None]
    assert policies() == [('Family vault', 'Ann'), ('Second', '')]

    # With no room at all, the old names stay.
    leave_room(5)
    second_id = second.registration_id
    assert await run(rename_wallet_policy_task, second_id, 'Second family vault') == [Error.USER_SETTINGS_FULL]
    assert await run(rename_wallet_policy_keys_task, second_id, ['', 'Bob']) == [Error.USER_SETTINGS_FULL]
    assert policies() == [('Family vault', 'Ann'), ('Second', '')]

    # Deleting one makes room, also when that's still less than a new policy leaves.
    assert await run(delete_wallet_policy_task, first.registration_id) == [None]
    assert room() < SETTINGS_HEADROOM
    assert policies() == [('Second', '')]


originals = common.settings, common.sf, common.pa
try:
    common.pa = Seed()
    common.sf = MockFlash(SLOT_SIZE * 5)
    common.settings = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
    asyncio.run(run_tests())
finally:
    common.settings, common.sf, common.pa = originals

return_value.write(b'OK')
