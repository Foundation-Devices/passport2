# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A key that would add a character to a full text flashes the field, which then fades
# back. Keys that still change the text don't: the last character that fits, another
# press of the letter key just typed, and Delete. A symbol from the picker is the same.

import common
import lvgl as lv
from display import Display
from keys import KEY_0, KEY_1, KEY_2, KEY_3
from pages import TextInputPage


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


def coords(view):
    area = lv.area_t()
    view.lvgl_root.get_coords(area)
    return (area.x1, area.y1, area.x2, area.y2)


def wait(ms):
    # LVGL's clock and timers, as tasks.lvgl_task runs them.
    for _ in range(ms // 10):
        lv.tick_inc(10)
        lv.timer_handler()


def test_text_input_full():
    Display()
    original_ui, original_keypad = common.ui, common.keypad
    common.ui, common.keypad = UI(), Keypad()
    parent = lv.obj(lv.scr_act())
    parent.set_size(230, 220)
    parent.set_style_pad_all(0, 0)
    parent.set_flex_flow(lv.FLEX_FLOW.COLUMN)
    group = lv.group_create()
    page = TextInputPage(initial_text='Ab', max_length=3)
    page.mount(parent)
    page.attach(group)
    full = page.input.full_view.lvgl_root

    def opa():
        return full.get_style_opa(lv.PART.MAIN)

    def key(k, text, flashed):
        group.send_data(k)
        assert page.t9.get_text() == text, (k, page.t9.get_text())
        assert (opa() == lv.OPA.COVER) == flashed, (k, opa())

    def symbol(text, flashed):
        group.send_data(KEY_1)
        page.right_action(False)
        assert page.t9.get_text() == text, page.t9.get_text()
        assert (opa() == lv.OPA.COVER) == flashed, opa()

    try:
        # It covers the whole field, and the mode icon and text keep their places.
        page.lvgl_root.update_layout()
        field = coords(page.input)
        assert coords(page.input.full_view) == field, (coords(page.input.full_view), field)
        assert coords(page.input.mode_view)[0] == field[0], (coords(page.input.mode_view), field)

        assert opa() == 0, opa()
        key(KEY_2, 'AbA', False)
        key(KEY_2, 'AbB', False)
        key(KEY_3, 'AbB', True)

        # It fades back, and another key starts it again.
        wait(300)
        assert 0 < opa() < lv.OPA.COVER, opa()
        key(KEY_3, 'AbB', True)
        wait(1000)
        assert opa() == 0, opa()

        key(lv.KEY.BACKSPACE, 'Ab', False)
        symbol('Ab!', False)
        symbol('Ab!', True)
        wait(1000)
        key(KEY_0, 'Ab!', True)
        wait(1000)
        assert opa() == 0, opa()
    finally:
        page.detach()
        page.unmount()
        parent.delete()
        group._del()
        common.ui, common.keypad = original_ui, original_keypad


test_text_input_full()
return_value.write(b'OK')
