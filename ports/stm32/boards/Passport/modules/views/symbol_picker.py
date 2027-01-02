# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# symbol_picker.py - View to display a grid of symbols to the user and let them select one

import lvgl as lv
from styles import FONT_NORMAL
from styles.style import Stylize
from views import View
from styles.colors import FD_BLUE, WHITE, LIGHT_GREY, NORMAL_TEXT, SYMBOL_PICKER_TEXT
from constants import MENU_ITEM_CORNER_RADIUS
import passport

PADDING = 8
ROW_HEIGHT = 17 if passport.IS_COLOR else 21
ROW_GAP = 8


class SymbolPicker(View):
    # One widget draws every symbol. A label for each leaves the free memory in small pieces,
    # and Passport restarts when the next redraw finds none that's large enough.
    symbols = [
        '!@#$%^&*',
        '+/-=\\?|~',
        '_"`\',.:;',
        '()[]{}<>',
    ]

    def __init__(self):
        super().__init__()
        self.row = 0
        self.col = 0

        rows = len(self.symbols)
        self.set_size(lv.pct(100), 2 * PADDING + rows * ROW_HEIGHT + (rows - 1) * ROW_GAP)
        # The widget gives its own state to the selected symbol only.
        self.add_state(lv.STATE.FOCUS_KEY)

        with Stylize(self) as default:
            default.radius(MENU_ITEM_CORNER_RADIUS)
            default.bg_color(LIGHT_GREY)
            default.pad(top=PADDING, right=2, bottom=PADDING, left=2)
            default.pad_row(ROW_GAP)
            default.pad_col(6)

        with Stylize(self, selector=lv.PART.ITEMS) as items:
            items.font(FONT_NORMAL)
            items.text_color(SYMBOL_PICKER_TEXT)

        with Stylize(self, selector=lv.PART.ITEMS | lv.STATE.FOCUS_KEY) as focus:
            if passport.IS_COLOR:
                focus.text_color(FD_BLUE)
            else:
                focus.radius(4)
                focus.text_color(NORMAL_TEXT)
                focus.bg_color(WHITE)

    def create_lvgl_root(self, lvgl_parent):
        root = lv.btnmatrix(lvgl_parent)
        # The theme draws a button around each symbol.
        root.remove_style_all()
        return root

    def mount(self, lvgl_parent):
        super().mount(lvgl_parent)
        # A line break ends each row, and an empty text the last one.
        texts = list('\n'.join(self.symbols))
        texts.append('')
        self.lvgl_root.set_map(texts)
        self.update_cursor()
        return self.lvgl_root

    def update_cursor(self, row=None, col=None):
        if row is not None:
            self.row = row
        if col is not None:
            self.col = col
        if self.is_mounted():
            self.lvgl_root.set_selected_btn(self.row * len(self.symbols[0]) + self.col)

    def cursor_left(self):
        if self.col > 0:
            self.update_cursor(col=self.col - 1)

    def cursor_right(self):
        if self.col < len(self.symbols[self.row]) - 1:
            self.update_cursor(col=self.col + 1)

    def cursor_up(self):
        if self.row > 0:
            self.update_cursor(row=self.row - 1)

    def cursor_down(self):
        if self.row < len(self.symbols) - 1:
            self.update_cursor(row=self.row + 1)

    def get_selected_symbol(self):
        return SymbolPicker.symbols[self.row][self.col]
