# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The PIN re-ask shows the attempts left from the secure element, never the count from login, which
# misses the wrong PINs entered at earlier re-asks. When the count can't be read, it says so, and Retry
# reads it again.

import common
import pages
import pincodes
import uasyncio as asyncio
from display import Display
from flows import VerifyPINFlow

READ_ERROR = "Couldn't check how many PIN attempts are left."
FINAL = 'This is your FINAL attempt before Passport is permanently disabled.'
shown = []
failed_reads = []


class Settings:
    # The simulator's secure element keeps its count here: one attempt left.
    current = {'__attempts_left__': 1}

    def get(self, key, default=None):
        return default


class Session:
    attempts_left = 21


class ErrorPage:
    answers = []

    def __init__(self, text=None, **kwargs):
        self.text = text

    async def show(self):
        shown.append(self.text)
        return ErrorPage.answers.pop(0)


class PINEntryPage(pages.PINEntryPage):
    async def show(self):
        shown.append(self.words_container.children[0].text if self.brick_warning_shown else None)
        return ('', False)


real_setup = pincodes.PinAttempt.setup


def setup(attempt, pin):
    if failed_reads:
        failed_reads.pop()
        raise RuntimeError()
    return real_setup(attempt, pin)


def run(error_answers):
    shown.clear()
    failed_reads.append(True)
    ErrorPage.answers = error_answers
    return asyncio.run(VerifyPINFlow().run())


Display()
saved = (common.settings, common.pa, pages.ErrorPage, pages.PINEntryPage)
try:
    common.settings = Settings()
    common.pa = Session()
    pages.ErrorPage = ErrorPage
    pages.PINEntryPage = PINEntryPage
    pincodes.PinAttempt.setup = setup

    # Retry once the count can be read: the last attempt, though login counted 21.
    assert run([True]) is False
    assert shown == [READ_ERROR, FINAL], shown

    # Back leaves with nothing shown.
    assert run([False]) is False
    assert shown == [READ_ERROR], shown
finally:
    common.settings, common.pa, pages.ErrorPage, pages.PINEntryPage = saved
    pincodes.PinAttempt.setup = real_setup
return_value.write(b'OK')
