# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The flash cache isn't keyed to the seed. What the session that creates or restores a
# seed saves to it must read back at the next boot, which loads the cache before anyone
# logs in.

import common
import stash
import uasyncio as asyncio
from ext_settings import ExtSettings
from pincodes import PinAttempt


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


class SensitiveValues:
    # new_main_secret() only needs this to capture the xpub, which isn't under test.
    def __init__(self, secret):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def capture_xpub(self):
        pass


# Whole sectors, as on the device: a slot is erased a sector at a time, and loading a
# blank cache fills three slots with random bytes.
SLOT_SIZE = 4096
SLOT_START = 4096
FLASH_SIZE = SLOT_START + (SLOT_SIZE * 4)
SLOTS = range(SLOT_START, FLASH_SIZE, SLOT_SIZE)


def boot_cache():
    # As main.py creates and loads it, before login.
    cache = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE, name='flash_cache')
    cache.load()
    return cache


saved = (common.sf, common.flash_cache, stash.SensitiveValues)
common.sf = MockFlash(FLASH_SIZE)
stash.SensitiveValues = SensitiveValues
try:
    common.flash_cache = boot_cache()
    common.flash_cache.set('ovc', ['amount seen while setting up the seed'])
    asyncio.run(PinAttempt().new_main_secret(bytes(range(72))))
    common.flash_cache.save()

    assert boot_cache().get('ovc') == ['amount seen while setting up the seed']
finally:
    common.sf, common.flash_cache, stash.SensitiveValues = saved

return_value.write(b'OK')
