# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A name field types its first letter as a capital, then lowercase, and shows the
# change in its case icon. The first letter keeps its case while its key cycles. The
# case key leaves the user in charge for the rest of the entry, and emptying the
# field brings the capital back. Other fields, the passphrase among them, keep their
# capitals.

import common
import lvgl as lv
from display import Display
from keys import KEY_0, KEY_2, KEY_3, KEY_4, KEY_6, KEY_7, KEY_8, KEY_aA1
from pages import TextInputPage
from utils import InputMode


class UI:
    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        pass


class Keypad:
    def set_active_page(self, page):
        pass

    def held_key(self):
        return 0


def wait(ms):
    # LVGL's clock and timers, as tasks.lvgl_task runs them.
    for _ in range(ms // 10):
        lv.tick_inc(10)
        lv.timer_handler()


def run(parent, group, capitalize, steps):
    page = TextInputPage(capitalize=capitalize, max_length=20)
    page.mount(parent)
    page.attach(group)
    try:
        for keys, text, mode in steps:
            for key in keys:
                if key is None:
                    # Past the time a key's letters cycle in
                    wait(1100)
                else:
                    group.send_data(key)
            assert page.input.get_text() == text, (keys, page.input.get_text(), text)
            assert page.t9.mode == mode and page.input.input_mode == mode, (keys, page.t9.mode, mode)
    finally:
        page.detach()
        page.unmount()


UPPER, LOWER = InputMode.UPPER_ALPHA, InputMode.LOWER_ALPHA


def test_text_input_capitalize():
    Display()
    original_ui, original_keypad = common.ui, common.keypad
    common.ui, common.keypad = UI(), Keypad()
    parent = lv.obj(lv.scr_act())
    parent.set_size(230, 220)
    parent.set_style_pad_all(0, 0)
    parent.set_flex_flow(lv.FLEX_FLOW.COLUMN)
    group = lv.group_create()
    try:
        run(parent, group, True, (
            ((), '', UPPER),
            ((KEY_7,), 'P', LOWER),
            ((KEY_7, KEY_7, KEY_7), 'S', LOWER),
            ((KEY_2, KEY_8, KEY_8, KEY_8, KEY_4, KEY_4, KEY_4), 'Savi', LOWER),
            ((None, KEY_6, KEY_6, KEY_4), 'Saving', LOWER),
            ((KEY_7, KEY_7, KEY_7, KEY_7), 'Savings', LOWER),
        ))
        # A letter typed after the cycle time ends is lowercase too.
        run(parent, group, True, (
            ((KEY_2, None, KEY_2), 'Aa', LOWER),
            ((KEY_0, KEY_3), 'Aa d', LOWER),
        ))
        # Deleting the first letter brings the capital back, and the case key turns it off.
        run(parent, group, True, (
            ((KEY_6, lv.KEY.BACKSPACE), '', UPPER),
            ((KEY_7, KEY_7, KEY_7, KEY_7, KEY_2), 'Sa', LOWER),
            ((KEY_aA1,), 'Sa', UPPER),
            ((KEY_6, KEY_2), 'SaMA', UPPER),
            ((lv.KEY.BACKSPACE,) * 4, '', UPPER),
            ((KEY_2,), 'A', UPPER),
        ))
        run(parent, group, True, (
            ((KEY_aA1, KEY_aA1), '', LOWER),
            ((KEY_6, KEY_2), 'ma', LOWER),
            ((lv.KEY.BACKSPACE, lv.KEY.BACKSPACE), '', LOWER),
        ))
        # Without the option, as on the passphrase page, every letter stays a capital.
        run(parent, group, False, (
            ((KEY_7, KEY_7, KEY_7, KEY_7, KEY_2, None, KEY_2), 'SAA', UPPER),
            ((lv.KEY.BACKSPACE,) * 3 + (KEY_aA1, KEY_aA1, KEY_6), 'm', LOWER),
            ((lv.KEY.BACKSPACE, KEY_2), 'a', LOWER),
        ))
    finally:
        parent.delete()
        group._del()
        common.ui, common.keypad = original_ui, original_keypad


test_text_input_capitalize()
return_value.write(b'OK')
