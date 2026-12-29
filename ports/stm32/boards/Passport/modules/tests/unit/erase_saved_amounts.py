# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Erase Passport clears the input amounts saved by past signings, from memory and from
# flash, before it erases the seed. Uses the real cache and settings storage.

import common
import history
import uasyncio as asyncio
from ext_settings import ExtSettings
from history import OutptValueCache
from serializations import COutPoint
from tasks import erase_passport_task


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
SETTINGS_SLOTS = range(SLOT_SIZE, 9 * SLOT_SIZE, SLOT_SIZE)
CACHE_SLOTS = range(9 * SLOT_SIZE, 17 * SLOT_SIZE, SLOT_SIZE)
PREVOUTS = [COutPoint(0x1234567890abcdef + i, i) for i in range(3)]


def used(slots):
    return [pos for pos in slots if common.sf.data[pos:pos + SLOT_SIZE] != b'\xff' * SLOT_SIZE]


def restart():
    # As main.py loads both, with nothing left in memory.
    common.settings = ExtSettings(slots=SETTINGS_SLOTS, slot_size=SLOT_SIZE, name='user_settings')
    common.settings.load()
    common.flash_cache = history.flash_cache = ExtSettings(slots=CACHE_SLOTS, slot_size=SLOT_SIZE,
                                                           name='flash_cache')
    common.flash_cache.load()
    OutptValueCache.entries = None


def amounts():
    return [OutptValueCache.fetch_amount(prevout) for prevout in PREVOUTS]


class PowerCut(Exception):
    pass


class MockPinAttempt:
    # Power is lost as soon as the seed is erased, if power_cut.
    def __init__(self, power_cut):
        self.power_cut = power_cut
        self.changes = 0

    def change(self, new_secret):
        assert not any(new_secret)
        self.changes += 1
        if self.power_cut:
            raise PowerCut()


class MockSystem:
    # Custom firmware needs its Developer PubKey to start, so an erase leaves the key alone.
    def is_user_firmware_installed(self):
        return True


async def on_done(error):
    assert error is None


def check_erase(full_reset, power_cut):
    common.sf = MockFlash(17 * SLOT_SIZE)
    common.pa = MockPinAttempt(power_cut)
    common.system = MockSystem()
    restart()

    # Several saves, so that older copies are left in flash.
    for i, prevout in enumerate(PREVOUTS):
        OutptValueCache.add(prevout, 1000 + i, True)
        common.flash_cache.save()
        common.settings.set('accounts', [{'name': 'Account %d' % i}])
        common.settings.set('units', i)
        common.settings.save()

    restart()
    assert amounts() == [1000, 1001, 1002]
    assert common.settings.get('accounts') == [{'name': 'Account 2'}]
    assert len(used(CACHE_SLOTS)) > 2 and len(used(SETTINGS_SLOTS)) > 2

    try:
        asyncio.run(erase_passport_task(on_done, full_reset))
        assert not power_cut
    except PowerCut:
        assert power_cut
    assert common.pa.changes == 1

    # Gone from memory, and after a restart. Only the last save's two copies are left.
    assert amounts() == [None, None, None]
    assert len(used(CACHE_SLOTS)) == 2 and len(used(SETTINGS_SLOTS)) == 2
    for _ in range(2):
        restart()
        assert common.flash_cache.my_pos and common.settings.my_pos
        assert common.flash_cache.get(OutptValueCache.KEY) is None
        assert amounts() == [None, None, None]
        assert common.settings.get('accounts') is None
        assert common.settings.get('units') == (None if full_reset else 2)


saved = (common.sf, common.pa, common.system, common.settings, common.flash_cache, history.flash_cache,
         OutptValueCache.entries)
try:
    for full_reset in (False, True):
        for power_cut in (False, True):
            check_erase(full_reset, power_cut)
finally:
    (common.sf, common.pa, common.system, common.settings, common.flash_cache, history.flash_cache,
     OutptValueCache.entries) = saved

return_value.write(b'OK')
