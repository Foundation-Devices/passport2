# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Progress pages never showed 100%: tasks report progress in steps and finish short of
# it, and the next page replaced the progress page before a last step was drawn. A task
# that succeeds now ends on 100%, held on screen for a moment.

import utime
import pages.progress_page as progress_module
from display import Display
from pages import ProgressPage
from pages.progress_page import FULL_HOLD_MS


class Clock:
    # Stands in for utime in progress_page, so the hold runs on ticks the test moves
    # rather than on the wall clock.
    def __init__(self):
        self.now = 1000

    def ticks_ms(self):
        return self.now

    def ticks_add(self, ticks, delta):
        return utime.ticks_add(ticks, delta)

    def ticks_diff(self, end, start):
        return utime.ticks_diff(end, start)


def poll(polls):
    # One poll, as Page.show() makes every 10 ms: None while the page stays open,
    # otherwise its result in a tuple.
    try:
        next(polls)
    except StopIteration as done:
        return (done.value,)
    return None


clock = Clock()
progress_module.utime = clock
try:
    Display()

    # The last step reported was 97%. The page shows 100% until the hold runs out.
    page = ProgressPage(text='Preparing Update')
    page.set_progress(97)
    page.set_result(True)
    assert page.percent == 100 and page.get_percent_text() == '100%'
    polls = page.poll_for_done()
    assert poll(polls) is None
    clock.now += FULL_HOLD_MS - 1
    assert poll(polls) is None
    clock.now += 1
    assert poll(polls) == (True,)

    # A failure leaves the progress where it was and closes on the first poll.
    page = ProgressPage(text='Preparing Update')
    page.set_progress(40)
    page.set_result(False)
    assert poll(page.poll_for_done()) == (False,)
    assert page.percent == 40

    # A spinner that never turned into progress isn't filled in and closes on the first
    # poll.
    page = ProgressPage(text='Reading', spinner_first=True)
    page.set_result(True)
    assert poll(page.poll_for_done()) == (True,)
    assert not page.show_progress
finally:
    progress_module.utime = utime

return_value.write(b'OK')
