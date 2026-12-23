# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# change_pin_flow.py - Change the user's PIN

from flows.verify_pin_flow import VerifyPINFlow
from pages import PINEntryPage, ErrorPage, SuccessPage
from tasks import change_pin_task
from utils import spinner_task
import microns
from common import settings
from serializations import sha256


# A wrong current PIN uses up an attempt, as it does when Passport asks for the PIN again,
# so the attempts left are read, shown and warned about in the same way.
class ChangePINFlow(VerifyPINFlow):
    def __init__(self):
        super().__init__(name='ChangePINFlow')

    async def enter_pin(self):
        (self.pin, is_done) = await PINEntryPage(
            card_header={'title': 'Enter Current PIN'},
            security_words_message='Recognize these Security Words?',

            left_micron=microns.Back,
            right_micron=microns.Forward,
            attempts_left=self.attempts_left).show()
        if not is_done:
            self.set_result(None)
            return
        else:
            self.goto(self.enter_new_pin)

    async def enter_new_pin(self):
        (self.new_pin, is_done) = await PINEntryPage(
            card_header={'title': 'Enter New PIN'},
            security_words_message='Remember these Security Words',

            left_micron=microns.Back,
            right_micron=microns.Forward).show()
        if not is_done:
            self.back()
        else:
            self.goto(self.confirm_new_pin)

    async def confirm_new_pin(self):
        (confirmed_pin, is_done) = await PINEntryPage(
            card_header={'title': 'Confirm New PIN'},
            security_words_message='Remember these Security Words',
            left_micron=microns.Back,
            right_micron=microns.Forward).show()
        if not is_done:
            self.back()
        else:
            if self.new_pin == confirmed_pin:
                self.goto(self.change_pin)
            else:
                self.goto(self.new_pin_mismatch)

    async def change_pin(self):
        (result, self.attempts_left, _error) = await spinner_task('Changing PIN', change_pin_task,
                                                                  args=[self.pin, self.new_pin])
        if result:
            settings.set_volatile('pin_prefix_hash', sha256(self.new_pin[:4]))
            self.goto(self.show_success)
        elif self.attempts_left is None:
            self.goto(self.show_change_error)
        elif self.attempts_left == 0:
            self.goto(self.show_bricked_message)
        else:
            self.goto(self.show_error)

    async def new_pin_mismatch(self):
        await ErrorPage(text='Unable to change PIN.\n\nThe new PINs don\'t match.').show()
        self.reset(self.enter_pin)

    async def show_change_error(self):
        # Not a wrong PIN, or the attempts left after one can't be read: read them before asking again.
        await ErrorPage(text='Unable to change PIN.').show()
        self.reset(self.read_attempts)

    async def show_success(self):
        await SuccessPage(text='PIN changed successfully!').show()
        self.set_result(True)
