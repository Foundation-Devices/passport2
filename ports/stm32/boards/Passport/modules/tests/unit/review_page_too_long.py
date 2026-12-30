# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# LVGL draws a label only down to LV_COORD_MAX, so a page that must be read to its end
# refuses a text taller than that, with an error page, instead of taking the last line
# drawn as the end.

import common
import lvgl as lv
import microns
import uasyncio as asyncio
from display import Display
from pages import ErrorPage, LongTextPage
from pages.long_text_page import TOO_LONG

# LV_COORD_MAX, and the largest height LVGL can measure.
MAX_HEIGHT = 8191
MAX_MEASURED = 32767

FOOTER = ('This message ends with whitespace.', 'It will be included in the signature.')


class UI:
    def __init__(self, parent, group):
        self.parent = parent
        self.group = group
        self.page = None
        self.left_micron = self.right_micron = None

    def get_active_page(self):
        return self.page

    def set_page(self, page):
        self.close()
        self.page = page
        if page is not None:
            page.mount(self.parent)
            page.attach(self.group)

    push_page = set_page
    pop_page = set_page

    def close(self):
        if self.page is not None:
            self.page.detach()
            self.page.unmount()
            self.page = None

    def set_left_micron(self, micron):
        self.left_micron = micron

    def set_right_micron(self, micron):
        self.right_micron = micron

    def set_more_below(self, more_below):
        self.more_below = more_below


class Keypad:
    def set_active_page(self, page):
        pass


def open_page(text, **kwargs):
    page = LongTextPage(text=text, centered=True, **kwargs)
    asyncio.run(page.display())
    lv.scr_act().update_layout()
    return page


def scroll_to_end(page):
    container = page.container.lvgl_root
    container.scroll_to_y(container.get_scroll_y() + container.get_scroll_bottom(), lv.ANIM.OFF)


def check_shown_in_full(text, footer=None):
    page = open_page(text, footer=footer, require_scroll_to_end=True)
    assert common.ui.right_micron is None
    page.right_action(False)
    assert not page.done
    assert page.text.lvgl_root.get_text() == text
    assert page.text.lvgl_root.get_height() == page.text.lvgl_root.get_self_height()
    scroll_to_end(page)
    assert common.ui.right_micron == microns.Forward
    page.right_action(False)
    assert page.done and page.result is True


async def show_refused(text, footer):
    page = LongTextPage(text=text, centered=True, footer=footer, require_scroll_to_end=True)
    shown = asyncio.create_task(page.show())
    await asyncio.sleep_ms(1)
    lv.scr_act().update_layout()
    # The error page takes the text's place, and its reason fits.
    error = common.ui.page
    assert isinstance(error, ErrorPage) and error.text == TOO_LONG, error
    assert error.container.lvgl_root.get_scroll_bottom() <= 0
    assert not common.ui.more_below
    # There's no way forward, only back.
    assert common.ui.left_micron == microns.Back and common.ui.right_micron is None
    error.right_action(False)
    assert not error.done
    error.left_action(False)
    assert await shown is False


def check_refused(text, footer=None):
    asyncio.run(show_refused(text, footer))


def test_too_long():
    line_height = open_page('Line', require_scroll_to_end=True).text.lvgl_root.get_self_height()
    longest = MAX_HEIGHT // line_height
    assert longest > 100

    def lines(count):
        return '\n'.join(['Line'] * (count - 1) + ['The end'])

    for footer in (None, FOOTER):
        check_shown_in_full(lines(longest), footer)
        check_refused(lines(longest + 1), footer)

    # The height wraps around when a newline ends the most lines LVGL can measure, and it
    # measures no further than that for more lines.
    measured = MAX_MEASURED // line_height
    for count in (measured - 1, measured, measured + 1, 2 * measured):
        check_refused('Line\n' * count, FOOTER)

    # In any of several parts.
    check_refused(['Title', lines(longest + 1), 'Address'])

    # A page that needs no review shows what fits.
    page = open_page(lines(longest + 1))
    assert common.ui.right_micron == microns.Forward
    assert page.text.lvgl_root.get_text() == lines(longest + 1)


Display()
original = common.ui, common.keypad
parent = lv.obj(lv.scr_act())
parent.set_size(230, 220)
parent.set_style_pad_all(0, 0)
parent.set_flex_flow(lv.FLEX_FLOW.COLUMN)
group = lv.group_create()
common.ui, common.keypad = UI(parent, group), Keypad()
try:
    test_too_long()
finally:
    common.ui.close()
    parent.delete()
    group._del()
    common.ui, common.keypad = original

return_value.write(b'OK')
