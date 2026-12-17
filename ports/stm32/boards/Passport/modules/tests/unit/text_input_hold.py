# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Holding a digit key in a text field types its digit, once, in place of the letter its
# press typed or cycled to. A tap types letters as before. Holding 1 types 1 instead of
# leaving the symbols open. The passphrase page turns the hold off, so a held key types
# only its letter there. The keys go through the keypad driver, which knows when a key
# is released.

import common
import lvgl as lv
from display import Display
from keypad import Keypad
from keys import KEY_0, KEY_1, KEY_2, KEY_3, KEY_5, KEY_6, KEY_aA1
from pages import TextInputPage
from pages.text_input_page import HOLD_MS
from passport import System
from utils import InputMode


class Settings:
    def get(self, key, default=None):
        return default


class UI:
    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        pass


def wait(ms):
    # LVGL's clock and timers, as tasks.lvgl_task runs them. The keypad is read every 30 ms.
    for _ in range(ms // 10):
        lv.tick_inc(10)
        lv.timer_handler()


def press(key):
    # Past the next read too, which reports the key to LVGL as released.
    common.keypad.inject(key, True)
    wait(70)


def release(key):
    # A device takes a press within 120 ms of the key's release for a bounce of it, so the
    # next press comes later.
    common.keypad.inject(key, False)
    wait(150)


def tap(key):
    press(key)
    release(key)


def hold(key):
    press(key)
    wait(HOLD_MS + 40)


def check(page, text, mode=InputMode.UPPER_ALPHA, symbols=False):
    assert page.input.get_text() == text, (page.input.get_text(), text)
    assert page.t9.get_text() == text, (page.t9.get_text(), text)
    assert page.t9.mode == mode, (page.t9.mode, mode)
    assert page.is_showing_symbols == symbols


def test_text_input_hold(page):
    full = page.input.full_view.lvgl_root

    # A tap types a letter, and a held key its digit, once and only when held long enough.
    tap(KEY_5)
    wait(1000)
    check(page, 'J')
    press(KEY_5)
    wait(HOLD_MS - 100)
    check(page, 'JJ')
    wait(140)
    check(page, 'J5')
    wait(500)
    release(KEY_5)
    check(page, 'J5')

    # Held after a tap of the same key, its press cycles the tapped letter, and the digit
    # takes the cycled letter's place. The next tap starts a new letter.
    tap(KEY_5)
    press(KEY_5)
    check(page, 'J5K')
    wait(HOLD_MS)
    release(KEY_5)
    check(page, 'J5J5')
    tap(KEY_5)
    check(page, 'J5J5J')

    # Another key before the hold ends it, and space's key types 0.
    press(KEY_6)
    tap(KEY_3)
    wait(HOLD_MS)
    release(KEY_6)
    check(page, 'J5J5JMD')
    hold(KEY_0)
    release(KEY_0)
    check(page, 'J5J5JMD0')

    # Holding 1 types 1 and closes the symbols it opened, or that were showing.
    press(KEY_1)
    check(page, 'J5J5JMD0', InputMode.PUNCTUATION, True)
    wait(HOLD_MS + 40)
    check(page, 'J5J5JMD01')
    release(KEY_1)
    tap(KEY_1)
    hold(KEY_1)
    release(KEY_1)
    check(page, 'J5J5JMD011')

    # The digit takes the place of the held press's letter in a full field.
    tap(KEY_2)
    check(page, 'J5J5JMD011A')
    hold(KEY_2)
    release(KEY_2)
    check(page, 'J5J5JMD011A2')
    assert full.get_style_opa(lv.PART.MAIN) == 0
    hold(KEY_2)
    release(KEY_2)
    check(page, 'J5J5JMD011A2')
    assert full.get_style_opa(lv.PART.MAIN) > 0

    # In digit mode a held key types its digit once, as before.
    for _ in range(3):
        tap(lv.KEY.BACKSPACE)
    tap(KEY_aA1)
    hold(KEY_3)
    release(KEY_3)
    check(page, 'J5J5JMD013', InputMode.NUMERIC)


def test_no_hold(page):
    # As on the passphrase page: a held key types only the letter its press typed or cycled to.
    tap(KEY_5)
    hold(KEY_5)
    release(KEY_5)
    check(page, 'K')
    hold(KEY_0)
    release(KEY_0)
    check(page, 'K ')


def with_page(test, **options):
    # A screen that isn't loaded, so nothing is drawn while the test waits out holds.
    parent = lv.obj()
    parent.set_size(230, 220)
    parent.set_flex_flow(lv.FLEX_FLOW.COLUMN)
    group = lv.group_create()
    common.keypad_indev.set_group(group)
    page = TextInputPage(max_length=12, **options)
    page.mount(parent)
    page.attach(group)
    try:
        test(page)
    finally:
        page.detach()
        page.unmount()
        parent.delete()
        common.keypad_indev.set_group(None)
        group._del()


def run():
    names = ('settings', 'system', 'display', 'keypad', 'ui')
    originals = {name: getattr(common, name, None) for name in names}
    common.settings = Settings()
    common.system = System()
    common.display = Display()
    # One keypad for both pages: a second would add an input device that takes keys too
    common.keypad = Keypad()
    common.ui = UI()
    try:
        with_page(test_text_input_hold)
        with_page(test_no_hold, hold_digits=False)
    finally:
        for name, value in originals.items():
            setattr(common, name, value)


run()
return_value.write(b'OK')
