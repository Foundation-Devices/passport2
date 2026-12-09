# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The file picker wraps a name onto at most three lines, and a longer one is cut at
# the end of the third with '...'. Each row is as high as its name's lines: before,
# rows were sized for text wider than the text drawn, so a long name ran outside its
# row.

import common
import lvgl as lv
from display import Display
from pages import FilePickerPage
from views.table import ICON_SPACE, MAX_LINES, fit_lines, text_height

LONG = 'v2.5.0b1-dev-80ca7199-founders-passport.bin'
NAMES = ['old', 'a.bin', 'v2.5.0b1-passport.bin', 'v2.5.0b1-dev-80ca7199-passport.bin', LONG, 'x' * 120]


class UI:
    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        pass


def test_layout():
    Display()
    original_ui = common.ui
    common.ui = UI()
    parent = lv.obj(lv.scr_act())
    parent.set_size(230, 220)
    parent.set_style_pad_all(0, 0)
    parent.set_flex_flow(lv.FLEX_FLOW.COLUMN)
    files = [(name, '/sd/' + name, name == 'old') for name in NAMES]
    page = FilePickerPage(files=files)
    page.mount(parent)
    try:
        table = page.table.lvgl_root
        page.lvgl_root.update_layout()
        font = table.get_style_text_font(lv.PART.ITEMS)
        letter_space = table.get_style_text_letter_space(lv.PART.ITEMS)
        line_space = table.get_style_text_line_space(lv.PART.ITEMS)
        width = page.table.col_width - ICON_SPACE - table.get_style_pad_left(lv.PART.ITEMS) - \
            table.get_style_pad_right(lv.PART.ITEMS)
        line = font.line_height + line_space

        def height(text):
            return text_height(text, font, letter_space, line_space, width)

        expected_h = 0
        wrapped = cut = 0
        for i, name in enumerate(NAMES):
            shown = table.get_cell_value(i, 0)
            if height(name) <= MAX_LINES * line:
                assert shown == name, (name, shown)
                wrapped += height(name) > line
            else:
                # As much of the start as fits in three lines, then '...'.
                assert shown.endswith('...') and name.startswith(shown[:-3]), shown
                assert height(shown) <= MAX_LINES * line, shown
                assert height(name[:len(shown) - 2] + '...') > MAX_LINES * line, shown
                cut += 1
            expected_h += max(font.line_height, height(shown)) + \
                table.get_style_pad_top(lv.PART.ITEMS) + table.get_style_pad_bottom(lv.PART.ITEMS)
        # The names cover a wrapped name, the reported long one and a name without
        # any place to break.
        assert wrapped >= 1 and cut >= 2, (wrapped, cut)
        assert table.get_cell_value(NAMES.index(LONG), 0) != LONG

        # Each row is sized for the width its text is drawn in.
        assert table.get_self_height() == expected_h, (table.get_self_height(), expected_h)

        # A row too narrow for any letter shows only the dots.
        assert fit_lines(LONG, font, letter_space, line_space, 1, 1) == '...'
    finally:
        page.unmount()
        parent.delete()
        common.ui = original_ui


test_layout()
return_value.write(b'OK')
