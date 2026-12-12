# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# view_backup_code_flow.py - Confirm the user wants to see this sensitive info, then show it.

from pages import QuestionPage, ErrorPage, BackupCodePage
from flows import Flow
from tasks import get_backup_code_task
from utils import spinner_task


class ViewBackupCodeFlow(Flow):
    def __init__(self):
        super().__init__(initial_state=self.confirm_show, name='ViewBackupCodeFlow')

    async def confirm_show(self):
        result = await QuestionPage(
            'Enter your PIN to view your backup code.\n\n' +
            'Display this sensitive information?').show()

        if result:
            self.goto(self.enter_pin)
        else:
            self.set_result(False)

    async def enter_pin(self):
        from flows import VerifyPINFlow

        if await VerifyPINFlow().run():
            self.goto(self.show_backup_code, save_curr=False)
        else:
            self.back()

    async def show_backup_code(self):
        (backup_code, error) = await spinner_task('Retrieving\nbackup code', get_backup_code_task)
        if error is None:
            await BackupCodePage(digits=backup_code, editable=False, card_header={'title': 'Backup Code'}).show()
            self.set_result(True)
        else:
            await ErrorPage(text='Unable to retrieve Backup Code: {}'.format(error)).show()
            self.set_result(False)
