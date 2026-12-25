# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# verify_pin_flow.py - Ask for the PIN again before a secret is shown

from flows import Flow
import microns


class VerifyPINFlow(Flow):
    def __init__(self, name='VerifyPINFlow'):
        self.pin = ''
        self.pin_prefix = None  # Of the right PIN, for its security words
        self.attempts_left = None
        super().__init__(initial_state=self.read_attempts, name=name)

    async def read_attempts(self):
        from tasks.verify_pin_task import read_attempts_left

        self.attempts_left = read_attempts_left()
        if self.attempts_left is None:
            self.goto(self.show_read_error)
        else:
            self.goto(self.enter_pin)

    async def enter_pin(self):
        from pages import PINEntryPage

        (pin, is_done) = await PINEntryPage(
            card_header={'title': 'Enter PIN'},
            security_words_message='Recognize these Security Words?',
            left_micron=microns.Back,
            right_micron=microns.Checkmark,
            attempts_left=self.attempts_left).show()
        if not is_done:
            self.set_result(False)
            return

        self.pin = pin
        self.goto(self.check_pin)

    async def check_pin(self):
        from public_constants import NUM_DIGITS_FOR_SECURITY_WORDS
        from tasks import verify_pin_task
        from utils import spinner_task

        (ok, self.attempts_left, _error) = await spinner_task('Validating PIN', verify_pin_task, args=[self.pin])
        prefix = self.pin[:NUM_DIGITS_FOR_SECURITY_WORDS]
        self.pin = ''
        if ok:
            self.pin_prefix = prefix
            self.set_result(True)
        elif self.attempts_left is None:
            self.goto(self.show_read_error)
        elif self.attempts_left == 0:
            self.goto(self.show_bricked_message)
        else:
            self.goto(self.show_error)

    async def show_error(self):
        from flows.login_flow import wrong_pin_text
        from pages import ErrorPage

        result = await ErrorPage(text=wrong_pin_text(self.attempts_left),
                                 left_micron=microns.Back,
                                 right_micron=microns.Retry).show()
        if result:
            self.goto(self.enter_pin)
        else:
            self.set_result(False)

    async def show_read_error(self):
        from pages import ErrorPage

        result = await ErrorPage(text="Couldn't check how many PIN attempts are left.",
                                 left_micron=microns.Back,
                                 right_micron=microns.Retry).show()
        if result:
            self.goto(self.read_attempts)
        else:
            self.set_result(False)

    async def show_bricked_message(self):
        from flows.login_flow import show_bricked

        await show_bricked()
