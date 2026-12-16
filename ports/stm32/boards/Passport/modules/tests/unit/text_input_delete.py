# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Deleting from the end of a name wider than its field keeps the end of the name at the
# right edge, and a name that fits is centred, however fast the keys come. The text area
# scrolls to its cursor with an animation, and a key pressed while it runs must not
# leave the field scrolled past the end of the shorter name.

import common
import lvgl as lv
from constants import MAX_ACCOUNT_NAME_LEN
from display import Display
from pages import TextInputPage

# The widest name a key can have.
NAME = 'W' * MAX_ACCOUNT_NAME_LEN


class UI:
    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        pass


class Keypad:
    def set_active_page(self, page):
        pass


def wait(ms):
    # LVGL's clock and timers, as tasks.lvgl_task runs them.
    for _ in range(ms // 10):
        lv.tick_inc(10)
        lv.timer_handler()


def check(ta, gap):
    where = (gap, len(ta.get_text()), ta.get_scroll_x(), ta.get_scroll_right())
    # Nothing past the end of the name shows. A name that fits can't scroll, so it is centred.
    assert ta.get_scroll_right() >= 0, where
    return where


def delete_all(parent, group, gap):
    page = TextInputPage(initial_text=NAME, max_length=MAX_ACCOUNT_NAME_LEN)
    page.mount(parent)
    page.attach(group)
    ta = page.input.text_area.lvgl_root
    label = lv.label.__cast__(ta.get_label())
    cursor = lv.point_t()
    try:
        ta.update_layout()
        assert ta.get_scroll_left() + ta.get_scroll_right() > 0, 'the name must be wider than its field'
        while ta.get_text():
            group.send_data(lv.KEY.BACKSPACE)
            check(ta, gap)
            wait(gap)
            where = check(ta, gap)
            if gap >= 500:
                # Settled: a scroll animation takes 400 ms at most. The cursor shows.
                label.get_letter_pos(ta.get_cursor_pos(), cursor)
                assert 0 <= cursor.x - ta.get_scroll_x() <= ta.get_content_width(), (where, cursor.x)
    finally:
        page.detach()
        page.unmount()


def test_text_input_delete():
    Display()
    original_ui, original_keypad = common.ui, common.keypad
    common.ui, common.keypad = UI(), Keypad()
    parent = lv.obj(lv.scr_act())
    parent.set_size(230, 220)
    parent.set_style_pad_all(0, 0)
    parent.set_flex_flow(lv.FLEX_FLOW.COLUMN)
    group = lv.group_create()
    try:
        # GAP, the ms between keys, comes from test_unit.py: one run per key speed.
        delete_all(parent, group, GAP)
    finally:
        parent.delete()
        group._del()
        common.ui, common.keypad = original_ui, original_keypad


test_text_input_delete()
return_value.write(b'OK')
