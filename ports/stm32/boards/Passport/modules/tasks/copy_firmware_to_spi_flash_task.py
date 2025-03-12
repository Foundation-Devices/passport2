# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# SPDX-FileCopyrightText: 2018 Coinkite, Inc. <coldcardwallet.com>
# SPDX-License-Identifier: GPL-3.0-only
#
# (c) Copyright 2018 by Coinkite Inc. This file is part of Coldcard <coldcardwallet.com>
# and is covered by GPLv3 license found in COPYING.
#
# copy_firmware_to_spi_flash_task.py - Task to perform the copy to SPI flash and update the UI progress

from constants import FW_HEADER_SIZE, FW_ACTUAL_HEADER_SIZE, FW_HEADER_INFORMATION_SIZE
import trezorcrypto
import foundation
import passport
from uasyncio import sleep_ms
from files import CardSlot, CardMissingError
from foundation import flash
from errors import Error
from firmware_header import header_unchanged


TIMEOUT_MS = 1000


async def sleep_and_timeout(sleep_time_ms, timeout_ms):
    while flash.is_busy():
        await sleep_ms(sleep_time_ms)
        timeout_ms -= sleep_time_ms
        assert timeout_ms > 0, 'Firmware update timed out'


async def copy_firmware_to_spi_flash_task(file_path, size, expected_header, expected_digest, on_progress, on_done):
    from common import system

    try:
        with CardSlot() as card:
            with open(file_path, 'rb') as fp:
                try:
                    buf = bytearray(256)        # must be flash page size
                    if not header_unchanged(fp, expected_header, buf):
                        await on_done(Error.FIRMWARE_UPDATE_FAILED, "Firmware header changed. Select the file again.")
                        return
                    header = memoryview(expected_header)

                    # Stage the checked header from memory, then read the body
                    # from the file's current position. Hash what is staged the
                    # same way the signature check did.
                    staged = trezorcrypto.sha256()
                    staged.update(header[:FW_HEADER_INFORMATION_SIZE])

                    # Calculate the update request hash so that the booloader knows this was requested by the user, not
                    # injected into SPI flash by some external attacker.
                    # Hash the firmware header
                    header_hash = bytearray(32)

                    # Only hash the bytes that contain the passport_firmware_header_t to match what's hashed in
                    # the bootloader
                    firmware_header = header[0:FW_ACTUAL_HEADER_SIZE]
                    foundation.sha256(firmware_header, header_hash)
                    foundation.sha256(header_hash, header_hash)  # Double sha

                    # Get the device hash
                    device_hash = bytearray(32)
                    system.get_device_hash(device_hash)
                except CardMissingError:
                    await on_done(Error.MICROSD_CARD_MISSING, None)
                    return
                except Exception as e:
                    error_message = "Seek error: {}, Info: {}".format(e.__class__.__name__,
                                                                      e.args[0] if len(e.args) == 1 else e.args)
                    await on_done(Error.FIRMWARE_UPDATE_FAILED, error_message)
                    return

                try:
                    # Combine them
                    s = trezorcrypto.sha256()
                    s.update(header_hash)
                    s.update(device_hash)

                    # Result
                    update_hash = s.digest()

                    # Erase first page
                    flash.sector_erase(0)
                    await sleep_and_timeout(10, TIMEOUT_MS)

                    # Start one page in so that we can use the first page for storing a hash.
                    # The hash combines the firmware hash with the device hash.
                    pos = 256
                    update_display = 0

                except CardMissingError:
                    await on_done(Error.MICROSD_CARD_MISSING, None)
                    return
                except Exception as e:
                    error_message = "Erase error: {}, Info: {}".format(e.__class__.__name__,
                                                                       e.args[0] if len(e.args) == 1 else e.args)
                    await on_done(Error.FIRMWARE_UPDATE_FAILED, error_message)
                    return

                while pos < size + 256:
                    try:
                        # Update progress bar every 50 flash pages
                        if update_display % 50 == 0:
                            percent = int(((pos - 256) / size) * 100)
                            # print('pos = {} percent={}%'.format(pos, percent))
                            on_progress(percent)

                        offset = pos - 256
                        remaining = min(len(buf), size - offset)
                        if offset < FW_HEADER_SIZE:
                            buf[:] = header[offset:offset + len(buf)]
                            here = len(buf)
                        else:
                            buf[:] = bytes(len(buf))
                            here = fp.readinto(memoryview(buf)[:remaining])
                            staged.update(buf[:remaining])
                        if here != remaining:
                            raise ValueError("Firmware file is truncated")
                        update_display += 1
                    except CardMissingError:
                        await on_done(Error.MICROSD_CARD_MISSING, None)
                        return
                    except Exception as e:
                        error_message = "Read error: {}, Info: {}".format(e.__class__.__name__,
                                                                          e.args[0] if len(e.args) == 1 else e.args)
                        await on_done(Error.FIRMWARE_UPDATE_FAILED, error_message)
                        return

                    try:
                        if pos % 4096 == 0:
                            # erase here
                            flash.sector_erase(pos)
                            await sleep_and_timeout(10, TIMEOUT_MS)

                        flash.write(pos, buf)

                        # full page write: 0.6 to 3ms
                        await sleep_and_timeout(1, TIMEOUT_MS)

                        pos += here
                        if passport.IS_SIMULATOR:
                            await sleep_ms(1)
                    except CardMissingError:
                        await on_done(Error.MICROSD_CARD_MISSING, None)
                        return
                    except Exception as e:
                        error_message = "Write error: {}, Info: {}".format(e.__class__.__name__,
                                                                           e.args[0] if len(e.args) == 1 else e.args)
                        await on_done(Error.FIRMWARE_UPDATE_FAILED, error_message)
                        return

                staged_digest = bytearray(32)
                foundation.sha256(staged.digest(), staged_digest)
                if expected_digest is None or bytes(staged_digest) != bytes(expected_digest):
                    await on_done(Error.FIRMWARE_UPDATE_FAILED, "Firmware file changed. Select the file again.")
                    return

                try:
                    # Do this at the end so we know the rest worked - prevent bootloader from installing bad firmware
                    buf[0:32] = update_hash  # Copy into the buf we'll use to write to SPI flash

                    flash.write(0, buf)  # Need to write the entire page of 256 bytes

                    # Success
                except CardMissingError:
                    await on_done(Error.MICROSD_CARD_MISSING, None)
                    return
                except Exception as e:
                    error_message = "Hash error: {}, Info: {}".format(e.__class__.__name__,
                                                                      e.args[0] if len(e.args) == 1 else e.args)
                    await on_done(Error.FIRMWARE_UPDATE_FAILED, error_message)
                    return

    except CardMissingError:
        await on_done(Error.MICROSD_CARD_MISSING, None)
        return
    except Exception as e:
        error_message = "Firmware update error: {}, Info: {}".format(e.__class__.__name__,
                                                                     e.args[0] if len(e.args) == 1 else e.args)
        await on_done(Error.FIRMWARE_UPDATE_FAILED, error_message)
        return

    await on_done(None, None)

    # print('>>>>>>>>>>>>>>>>>>>>>>>>>>>>> copy_firmware_to_spi_flash_task() is DONE!')
