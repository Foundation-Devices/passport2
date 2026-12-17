# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The PIN page warns from 5 attempts left. The PIN re-ask gives it the count from the secure
# element, since the logged-in session doesn't count the wrong PINs entered there.

import common
from display import Display
from pages import PINEntryPage


class Settings:
    def get(self, key, default=None):
        return default


class Session:
    attempts_left = 21


def warning(page):
    if not page.brick_warning_shown:
        return None
    return page.words_container.children[0].text


Display()
saved = (common.settings, common.pa)
try:
    common.settings = Settings()
    common.pa = Session()

    assert warning(PINEntryPage()) is None
    assert warning(PINEntryPage(attempts_left=6)) is None
    assert warning(PINEntryPage(attempts_left=5)) == '5 attempts left\nuntil Passport is permanently disabled.'
    assert warning(PINEntryPage(attempts_left=1)) == \
        'This is your FINAL attempt before Passport is permanently disabled.'

    # Without a count, the page shows the session's.
    Session.attempts_left = 3
    assert warning(PINEntryPage()) == '3 attempts left\nuntil Passport is permanently disabled.'
    assert warning(PINEntryPage(attempts_left=21)) is None
finally:
    common.settings, common.pa = saved
return_value.write(b'OK')
