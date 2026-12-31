# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# restore_backup_flow.py -Restore a selected backup file to Passport.

import lvgl as lv
from constants import TOTAL_BACKUP_CODE_DIGITS, NUM_BACKUP_PASSWORD_WORDS
from flows import Flow, FilePickerFlow, ErasePassportFlow
import microns
from pages import (
    BackupCodePage,
    ErrorPage,
    InsertMicroSDPage,
    PredictiveTextInputPage,
    QuestionPage,
    RecoveryModeChooserPage,
    SuccessPage,
    YesNoChooserPage
)
from utils import spinner_task, get_backup_code_as_password, bind, show_card_missing, InputMode
from tasks import get_backup_code_task
from errors import Error
import common
from files import CardMissingError


class RestoreBackupFlow(Flow):
    def __init__(self, refresh_cards_when_done=False, autobackup=True, full_backup=False, temporary=False):
        super().__init__(initial_state=self.choose_file if temporary else self.check_if_erased,
                         name='RestoreBackupFlow')
        self.refresh_cards_when_done = refresh_cards_when_done
        self.backup_code = [None] * TOTAL_BACKUP_CODE_DIGITS
        self.backup_password_words = []
        self.backup_password_prefixes = []
        self.input_mode = InputMode.NUMERIC
        self.full_backup = full_backup
        self.autobackup = autobackup
        if not temporary:
            self.statusbar = {'title': 'RESTORE BACKUP', 'icon': 'ICON_SEED'}
        self.return_bool = True
        self.temporary = temporary

        bind(self, show_card_missing)

    async def check_if_erased(self):
        from common import pa
        if not pa.is_secret_blank():
            result = await YesNoChooserPage(
                icon=lv.LARGE_ICON_QUESTION,
                text='You must erase Passport before you can restore',
                yes_text='Erase now',
                no_text='Back',
                initial_value=False).show()
            if result:
                # If user proceeds all the way through, Passport will be erased and then restarted,
                # so if we get back here, they did NOT erase.
                await ErasePassportFlow().run()

            self.set_result(False)
        else:
            self.goto(self.choose_file)

    async def choose_file(self):
        from utils import get_backup_picker_path

        try:
            initial_path = get_backup_picker_path()
        except CardMissingError:
            self.goto(self.show_card_missing)
            return

        result = await FilePickerFlow(initial_path=initial_path,
                                      suffix='.7z',
                                      show_folders=True).run()
        if result is None:
            # No file chosen, so go back to menu
            self.set_result(False)
            return

        _filename, full_path, is_folder = result
        if not is_folder:
            self.backup_file_path = full_path
            self.goto(self.select_recovery_mode)

    async def select_recovery_mode(self):
        from pages.recovery_mode_chooser_page import RecoveryMode

        result = await RecoveryModeChooserPage().show()
        if result is None:
            self.back()
        else:
            if result == RecoveryMode.BACKUP_CODE_20_DIGITS:
                self.goto(self.explain_backup_code)
            else:
                self.goto(self.enter_backup_password)

    async def explain_backup_code(self):
        from pages import InfoPage

        # The code page has no room for this line.
        if await InfoPage('Enter the backup code from the Passport that created this backup.',
                          left_micron=microns.Back).show():
            self.goto(self.enter_backup_code)
        else:
            self.back()

    async def enter_backup_password(self):
        result = await PredictiveTextInputPage(
            word_list='bytewords',
            total_words=NUM_BACKUP_PASSWORD_WORDS,
            initial_words=self.backup_password_words,
            initial_prefixes=self.backup_password_prefixes,
            initial_mode=self.input_mode).show()

        (backup_password_words, self.backup_password_prefixes, _, self.input_mode) = result
        if backup_password_words is None:
            cancel = await QuestionPage(text='Cancel password entry? ' +
                                        'All progress will be lost.').show()
            if cancel:
                self.backup_password_prefixes = []
                self.back()
        else:
            self.backup_password_words = backup_password_words
            self.decryption_password = (' ').join(self.backup_password_words)
            # print('6 words: decryption_password={}'.format(self.decryption_password))
            self.goto(self.do_restore)

    async def enter_backup_code(self):
        result = await BackupCodePage(digits=self.backup_code, card_header={'title': 'Enter Backup Code'}).show()
        if result is not None:
            self.backup_code = result
            self.decryption_password = get_backup_code_as_password(self.backup_code)
            # print('20-digits: decryption_password={}'.format(self.decryption_password))
            self.goto(self.do_restore)
        else:
            self.back()

    async def warn_of_repeated_keys(self):
        from common import settings
        from pages import LongTextPage
        from policy_display import format_repeated_key_warning
        from wallet_policy import WalletPolicyRegistry

        for policy in WalletPolicyRegistry(settings).iter_policies():
            warning = format_repeated_key_warning(policy)
            if warning is not None:
                await LongTextPage(card_header={'title': 'Wallet policy'}, text=warning, centered=True,
                                   left_micron=None, right_micron=microns.Checkmark).show()

    async def show_out_of_memory(self):
        await ErrorPage(text='Not enough memory to restore this backup. Restart Passport and try again.').show()
        self.set_result(False)

    async def do_restore(self):
        from utils import start_task
        from flows import AutoBackupFlow, BackupFlow
        from pages import InfoPage, Page
        from common import settings

        # Free the memory of the page the code or password was entered on for this import. The
        # spinner shows before the next redraw, so this empty page never does.
        import qalog
        qalog.log_heap('backup code page')
        common.ui.set_page(Page())
        qalog.log_heap('before the restore import')
        try:
            from tasks.restore_backup_task import restore_backup_task, apply_temporary_seed_from_backup_task
        except MemoryError:
            await self.show_out_of_memory()
            return

        text, task = 'Restoring Backup', restore_backup_task
        if self.temporary:
            text, task = 'Applying seed', apply_temporary_seed_from_backup_task

        # TODO: Change from spinner to ProgressPage and pass on_progress instead of None below.
        (error,) = await spinner_task(
            text,
            task,
            args=[self.decryption_password,
                  self.backup_file_path])

        if error is None:
            if self.temporary:
                await self.warn_of_repeated_keys()
                self.set_result(True)
                return

            (new_backup_code, error_2) = await spinner_task('Restoring Backup', get_backup_code_task)
            await SuccessPage(text='Restore Complete!').show()
            await self.warn_of_repeated_keys()
            self.set_result(True)

            if self.full_backup:
                if error_2 is not None or self.backup_code != new_backup_code:
                    await InfoPage("You will receive a new backup code to use with your new Passport").show()
                    await BackupFlow(initial_backup=True).run()
                else:  # No error and self.backup_code == new_backup_code
                    settings.set('backup_quiz', True)
            elif self.autobackup:
                await AutoBackupFlow(offer=True).run()

            if self.refresh_cards_when_done:
                common.ui.update_cards(is_init=True)

                async def start_main_task():
                    common.ui.start_card_task(card_idx=common.ui.active_card_idx)

                start_task(start_main_task())

                await self.wait_to_die()
            else:
                self.set_result(True)

        elif error is Error.MICROSD_CARD_MISSING:
            result = await InsertMicroSDPage().show()
            if not result:
                self.set_result(False)
        elif error is Error.INVALID_BACKUP_CODE:
            result = await ErrorPage(
                'Invalid backup code',
                left_micron=microns.Back,
                right_micron=microns.Retry).show()
            if result:
                # Retry
                self.back()
            else:
                # Exit
                self.set_result(False)
        elif error is Error.FILE_READ_ERROR:
            await ErrorPage(text='Unable to read backup file.').show()
            self.set_result(False)
        elif error is Error.INVALID_BACKUP_FILE_HEADER:
            await ErrorPage(text='Unable to read backup file header. The backup may have been modified.').show()
            self.set_result(False)
        elif error is Error.CORRUPT_BACKUP_FILE:
            await ErrorPage(text='Corrupt data in backup file. The backup may have been modified.').show()
            self.set_result(False)
        elif error is Error.OUT_OF_MEMORY_ERROR:
            await self.show_out_of_memory()
        else:
            await ErrorPage(text='Unable to restore backup.').show()
            self.set_result(False)
