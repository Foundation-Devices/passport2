# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# update_firmware_flow.py - Flow to update firmware on Passport

import lvgl as lv
from files import CardSlot
from constants import FW_HEADER_SIZE, FW_MAX_SIZE
import machine
from pages import ErrorPage, ProgressPage, QuestionPage, SuccessPage, InsertMicroSDPage, InfoPage
from tasks import copy_firmware_to_spi_flash_task, verify_firmware_signature_task
from flows import Flow, FilePickerFlow
from utils import read_user_firmware_pubkey, is_all_zero, start_task
from errors import Error
import passport


def is_for_this_model(filename, path):
    # An update file starts with its model's magic number (fwheader.h), little-endian,
    # so the other model's update isn't listed.
    magic = b'PASS' if passport.IS_COLOR else b'SSAP'
    try:
        with open('{}/{}'.format(path, filename), 'rb') as fp:
            return fp.read(len(magic)) == magic
    except OSError:
        return False


class UpdateFirmwareFlow(Flow):
    def __init__(self, reset_after=True, statusbar=None):
        super().__init__(initial_state=self.choose_file, name='UpdateFirmwareFlow')
        self.update_file_path = None
        self.size = 0
        self.version = None
        self.error = None
        self.reset_after = reset_after
        self.statusbar = statusbar
        self.filename = None
        self.error_message = None
        self.update_header = None
        self.update_digest = None

    async def on_done(self, error=None, message=None, digest=None):
        self.error = error
        self.error_message = message
        if digest is not None:
            self.update_digest = bytes(digest)
        self.progress_page.set_result(error is None)

    async def choose_file(self):
        root_path = CardSlot.get_sd_root()

        result = await FilePickerFlow(initial_path=root_path,
                                      suffix='-passport.bin',
                                      filter_fn=is_for_this_model,
                                      show_folders=True).run()
        if result is None:
            self.set_result(False)
            return

        self.filename, full_path, is_folder = result
        if not is_folder:
            self.update_file_path = full_path
            self.goto(self.show_firmware_details)

    async def show_firmware_details(self):
        from files import CardMissingError

        try:
            await self.check_firmware_file()
        except CardMissingError:
            # Retry this step once a card is inserted, or go back to the picker.
            if not await InsertMicroSDPage().show():
                self.back()
        except OSError:
            await ErrorPage(text='Could not read firmware file').show()
            self.set_result(False)

    async def check_firmware_file(self):
        import common
        with CardSlot() as card:
            with open(self.update_file_path, 'rb') as fp:
                import os

                try:
                    s = os.stat(self.update_file_path)
                    self.size = s[6]
                except Exception as e:
                    await ErrorPage(text='Could not read firmware file').show()
                    self.set_result(False)
                    return

                if self.size < FW_HEADER_SIZE:
                    await ErrorPage(text='Firmware file is too small.').show()
                    self.set_result(False)
                    return

                if self.size > FW_MAX_SIZE:
                    await ErrorPage(text='Firmware file is too large.').show()
                    self.set_result(False)
                    return

                # Read the header into a static buffer. It's kept for the whole update, and
                # late in a session the heap may have no free block of its size.
                from passport import mem
                header = mem.fw_header
                if fp.readinto(header) != FW_HEADER_SIZE:
                    await ErrorPage(text='Firmware file is too small, and the system misreported its size.').show()
                    self.set_result(False)
                    return

                try:
                    version, is_user_signed = passport.verify_update_header(header)
                    self.version = version
                    self.update_header = header
                except passport.InvalidFirmwareUpdate as e:
                    await ErrorPage(text='Firmware update is invalid.\n\n{}'.format(str(e))).show()
                    self.set_result(False)
                    return
                except RuntimeError as e:
                    await ErrorPage(text='Firmware update cannot continue.\n\n{}'.format(str(e))).show()
                    self.set_result(False)
                    return

                if is_user_signed:
                    pubkey_result, pubkey = read_user_firmware_pubkey()
                    if not pubkey_result or is_all_zero(pubkey):
                        await ErrorPage(
                            text='You must install a Developer PubKey before loading custom firmware.').show()
                        self.set_result(False)
                        return

                    result = await ErrorPage(
                        text='This firmware is signed by a custom Developer PubKey.'.format(version)).show()

                result = await QuestionPage(text='Install this firmware update?\n\nVersion:\n{}'.format(version)).show()
                if result:
                    self.goto(self.verify_firmware_signature)
                else:
                    self.set_result(False)

    async def verify_firmware_signature(self):
        from common import ui

        self.progress_page = ProgressPage(text='Verifying signatures', left_micron=None, right_micron=None)

        self.verify_task = start_task(verify_firmware_signature_task(
            self.update_file_path, self.size, self.update_header, self.progress_page.set_progress, self.on_done))

        prev_top_level = ui.set_is_top_level(False)
        result = await self.progress_page.show()
        if result:
            ui.set_is_top_level(prev_top_level)
            self.goto(self.copy_to_flash)
        elif self.error is Error.MICROSD_CARD_MISSING:
            ui.set_is_top_level(prev_top_level)
            result = await InsertMicroSDPage().show()
            if not result:
                self.back()
        else:
            ui.set_is_top_level(prev_top_level)
            await ErrorPage("Failed to copy new firmware:\n\n{}".format(self.error_message)).show()
            await InfoPage("Passport will continue using the current firmware").show()
            self.set_result(False)

    async def copy_to_flash(self):
        from common import settings, system, ui

        self.progress_page = ProgressPage(text='Preparing Update', left_micron=None, right_micron=None)

        self.update_task = start_task(copy_firmware_to_spi_flash_task(
            self.update_file_path, self.size, self.update_header, self.update_digest,
            self.progress_page.set_progress, self.on_done))

        prev_top_level = ui.set_is_top_level(False)
        result = await self.progress_page.show()
        if result:
            # Update copied to flash, now we need to store a setting to indicate what from->to version
            # we are updating, then reboot
            (curr_version, _, _, _, _) = system.get_software_info()
            settings.set('update', '{}->{}'.format(curr_version, self.version))  # old_version->new_version
            settings.set('firmware_title', self.filename)
            settings.save()

            if self.reset_after:
                restart_page = SuccessPage(text='Restarting...', right_micron=None)

                def on_restart_timer(t):
                    machine.reset()

                lv.timer_create(on_restart_timer, 1000, None)

                await restart_page.show()
            else:
                ui.set_is_top_level(prev_top_level)
                self.set_result(True)

        elif self.error is Error.MICROSD_CARD_MISSING:
            ui.set_is_top_level(prev_top_level)
            result = await InsertMicroSDPage().show()
            if not result:
                self.back()
        else:
            ui.set_is_top_level(prev_top_level)
            await ErrorPage("Failed to copy new firmware:\n{}".format(self.error_message)).show()
            await InfoPage("Passport will continue using the current firmware").show()
            self.set_result(False)
            # else we loop around to top of copy_to_flash() again and retry
