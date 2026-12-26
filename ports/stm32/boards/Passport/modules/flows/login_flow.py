# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# login_flow.py - Login to Passport

import lvgl as lv
from flows import Flow
from pages import PINEntryPage, ShutdownPage, ErrorPage
from tasks import login_task
from utils import escape_text, spinner_task
from serializations import sha256
import microns
import common

_BRICK_WARNING_NUM_ATTEMPTS = const(5)


def is_bricked():
    # attempts_left stays 0 when the secure element refused PIN setup at boot.
    # The bootloader confirms whether that is because the device is disabled.
    import callgate
    return common.pa is not None and common.pa.attempts_left == 0 and callgate.get_is_bricked()


def wrong_pin_text(attempts_left):
    if attempts_left == 1:
        attempt_msg = 'This is your FINAL attempt'
    else:
        attempt_msg = 'You have {} attempts left'.format(attempts_left)

    if attempts_left <= _BRICK_WARNING_NUM_ATTEMPTS:
        brick_warning = ' before Passport is permanently disabled'
    else:
        brick_warning = ''

    return 'Wrong PIN!\n\n{}{}.'.format(attempt_msg, brick_warning)


async def show_bricked():
    msg = '''This Passport is now permanently disabled.

Restore a microSD backup or seed phrase onto a new Passport to recover your funds.'''

    result = await ErrorPage(text=msg,
                             left_micron=microns.Shutdown,
                             right_micron=microns.Retry).show()
    if result:
        import machine
        machine.reset()
    else:
        await ShutdownPage().show()


class LoginFlow(Flow):
    def __init__(self):
        self.pin = ''

        device_name = common.settings.get('device_name', None)
        if device_name is not None:
            device_name = escape_text(device_name.upper())
        statusbar = {'title': (device_name or 'PASSPORT')}

        # A disabled device can no longer check a PIN, so say so straight away.
        initial_state = self.show_bricked_message if is_bricked() else self.enter_pin
        super().__init__(initial_state=initial_state, name='LoginFlow', statusbar=statusbar)

    async def enter_pin(self):

        try:
            (self.pin, is_done) = await PINEntryPage(
                card_header={'title': 'Enter PIN'},
                security_words_message='Recognize these Security Words?',
                left_micron=microns.Shutdown,
                right_micron=microns.Checkmark,
                pin=self.pin).show()
            if is_done:
                self.goto(self.check_pin)
            else:
                await ShutdownPage().show()
        except BaseException:
            pass

    async def check_pin(self):
        (result, _error) = await spinner_task('Validating PIN', login_task, args=[self.pin])
        if result:
            common.settings.set_volatile('pin_prefix_hash', sha256(self.pin[:4]))
            self.set_result(True)
        else:
            # print('goto error!!!!')
            self.goto(self.show_error)

    async def show_error(self):
        from common import pa

        # Switch to bricked view if no more attempts
        if pa.attempts_left == 0:
            self.goto(self.show_bricked_message)
            return

        result = await ErrorPage(text=wrong_pin_text(pa.attempts_left),
                                 left_micron=microns.Shutdown,
                                 right_micron=microns.Retry).show()
        if result:
            self.pin = ''
            self.goto(self.enter_pin)
        else:
            await ShutdownPage().show()

    async def show_bricked_message(self):
        await show_bricked()
