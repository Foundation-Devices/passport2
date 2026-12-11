# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# spinner_page.py

import utime
from pages import StatusPage
import microns

# How long a finished task's 100% stays on screen before the next page.
FULL_HOLD_MS = 500


class ProgressPage(StatusPage):
    def __init__(
            self,
            text=None,
            interactive=False,
            card_header=None,
            statusbar=None,
            left_micron=microns.Back,
            right_micron=microns.Forward,
            spinner_first=False):
        # spinner_first: show a spinner until the first set_progress().
        super().__init__(
            text=text,
            show_progress=not spinner_first,
            show_spinner=spinner_first,
            interactive=interactive,
            card_header=card_header,
            statusbar=statusbar,
            left_micron=left_micron,
            right_micron=right_micron)
        self.hold_until = None

    def set_result(self, result):
        # Tasks report progress in steps and finish short of 100%, and the next page
        # replaced this one before a last step could be drawn. On success, show 100%
        # and keep it on screen for a moment.
        self.hold_until = None
        if result and self.show_progress:
            self.set_progress(100)
            self.hold_until = utime.ticks_add(utime.ticks_ms(), FULL_HOLD_MS)
        super().set_result(result)

    def poll_for_done(self):
        result = yield from super().poll_for_done()
        while self.hold_until is not None and utime.ticks_diff(self.hold_until, utime.ticks_ms()) > 0:
            yield None
        return result

    def attach(self, group):
        import common

        super().attach(group)
        # Never auto-shutdown during progress
        common.settings.set_volatile('shutdown_timeout', 0)

    def detach(self):
        import common
        from keypad import feedback

        # reset auto-shutdown timer before returning to normal setting
        feedback()
        common.settings.clear_volatile('shutdown_timeout')
        super().detach()
