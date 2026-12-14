# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The SPI flash driver through the calls common.sf makes. It behaves like NOR flash,
# refuses what the chip can't do, and unit tests get a flash file of their own.

import uos
from foundation import flash

PAGE = 256
SECTOR = 4096
START = 0x700000


def file_state(name):
    try:
        stat = uos.stat(name)
        return stat[6], stat[8]
    except OSError:
        return None


def raises_flash_error(call):
    try:
        call()
    except Exception as e:
        return type(e).__name__ == 'FlashError'
    return False


session_flash = file_state('spi_flash.bin')

flash.sector_erase(START)
flash.wait_done()
buf = bytearray(SECTOR)
flash.read(START, buf)
assert buf == b'\xff' * SECTOR

# Programming only clears bits.
flash.write(START, b'\x0f' * PAGE)
flash.write(START, b'\xf3' * PAGE)
assert not flash.is_busy()
buf = bytearray(PAGE)
flash.read(START, buf)
assert buf == b'\x03' * PAGE, buf

assert raises_flash_error(lambda: flash.write(START + PAGE - 1, b'\0\0'))
assert raises_flash_error(lambda: flash.write(START, b''))
assert raises_flash_error(lambda: flash.write(START, bytes(PAGE + 1)))
assert raises_flash_error(lambda: flash.sector_erase(START + 1))
assert raises_flash_error(lambda: flash.block_erase(START + SECTOR))
assert raises_flash_error(lambda: flash.read(8 * 1024 * 1024 - 1, bytearray(2)))

assert file_state('test_spi_flash.bin') is not None
assert file_state('spi_flash.bin') == session_flash

return_value.write(b'OK')
