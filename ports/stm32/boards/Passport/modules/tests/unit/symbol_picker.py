# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Key 1 in a text field opens a grid of symbols. The arrow keys reach every one and stop
# at the edges, and the checkmark types the highlighted one. Opening it takes little
# memory: Passport restarts if that runs out while a key is handled.

import common
import gc
import lvgl as lv
from display import Display
from keys import KEY_1
from pages import TextInputPage
from views import SymbolPicker

SYMBOLS = '!@#$%^&*' + '+/-=\\?|~' + '_"`\',.:;' + '()[]{}<>'
COLUMNS = 8
ROWS = 4
MAX_MEMORY = 6 * 1024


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


def draw():
    # LVGL's clock and timers, as tasks.lvgl_task runs them.
    for _ in range(5):
        lv.tick_inc(10)
        lv.timer_handler()


def free_memory():
    gc.collect()
    return gc.mem_free()


def highlighted(page):
    grid = page.symbol_picker.lvgl_root
    return grid.get_btn_text(grid.get_selected_btn())


def test_memory(page, group):
    # Once before measuring, since the first time also loads what stays loaded.
    group.send_data(KEY_1)
    draw()
    group.send_data(KEY_1)
    draw()
    assert not page.is_showing_symbols and page.symbol_picker is None

    closed = free_memory()
    group.send_data(KEY_1)
    draw()
    used = closed - free_memory()
    assert page.is_showing_symbols
    assert used < MAX_MEMORY, used
    group.send_data(KEY_1)
    assert not page.is_showing_symbols


def test_every_symbol(page, group):
    typed = ''
    for index, symbol in enumerate(SYMBOLS):
        group.send_data(KEY_1)
        for _ in range(index // COLUMNS):
            group.send_data(lv.KEY.DOWN)
        for _ in range(index % COLUMNS):
            group.send_data(lv.KEY.RIGHT)
        # Only the grid holds its texts by now.
        gc.collect()
        draw()
        assert highlighted(page) == symbol, (highlighted(page), symbol)
        page.right_action(False)
        typed += symbol
        assert page.input.get_text() == typed, (page.input.get_text(), typed)
        assert not page.is_showing_symbols


def test_edges(page, group):
    group.send_data(KEY_1)
    for key in (lv.KEY.LEFT, lv.KEY.UP):
        group.send_data(key)
        assert highlighted(page) == SYMBOLS[0]
    for _ in range(COLUMNS + 1):
        group.send_data(lv.KEY.RIGHT)
    assert highlighted(page) == SYMBOLS[COLUMNS - 1]
    for _ in range(ROWS + 1):
        group.send_data(lv.KEY.DOWN)
    assert highlighted(page) == SYMBOLS[-1]
    group.send_data(lv.KEY.LEFT)
    group.send_data(lv.KEY.UP)
    assert highlighted(page) == SYMBOLS[-2 - COLUMNS]

    # The grid takes the whole width of the field and shows all of its rows.
    draw()
    grid = page.symbol_picker.lvgl_root
    font = grid.get_style_text_font(lv.PART.ITEMS)
    assert grid.get_width() == page.lvgl_root.get_content_width()
    gaps = (ROWS - 1) * grid.get_style_pad_row(lv.PART.MAIN)
    assert grid.get_content_height() - gaps >= ROWS * font.line_height

    text = page.input.get_text()
    page.left_action(False)
    assert not page.is_showing_symbols
    assert page.input.get_text() == text


def run():
    assert ''.join(SymbolPicker.symbols) == SYMBOLS
    names = ('ui', 'keypad')
    originals = {name: getattr(common, name, None) for name in names}
    common.ui, common.keypad = UI(), Keypad()
    Display()
    parent = lv.obj(lv.scr_act())
    parent.set_size(230, 220)
    parent.set_style_pad_all(0, 0)
    parent.set_flex_flow(lv.FLEX_FLOW.COLUMN)
    group = lv.group_create()
    # The hold timer isn't part of this: the passphrase page has it off too.
    page = TextInputPage(hold_digits=False)
    page.mount(parent)
    page.attach(group)
    try:
        test_memory(page, group)
        test_every_symbol(page, group)
        test_edges(page, group)
    finally:
        page.detach()
        page.unmount()
        parent.delete()
        group._del()
        for name, value in originals.items():
            setattr(common, name, value)


run()
return_value.write(b'OK')
