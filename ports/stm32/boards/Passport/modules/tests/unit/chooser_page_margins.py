# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# On mono, a setting page scrolled to its last item leaves as much space between that
# item and the card's bottom border as between the item and the border at its side:
# the border curves up into the list, and the item nearly touched it. Colour already
# had the space and keeps its layout, with the list down to the bottom of the page.

import passport
import constants

if not passport.IS_COLOR:
    # As main.py does, before the card reads them.
    constants.set_gen1_constants()

import common
import lvgl as lv
from constants import CARD_PAD_LEFT, CARD_PAD_RIGHT, CARD_PAD_BOTTOM, STATUSBAR_HEIGHT
from display import Display
from pages import AutoShutdownSettingPage
from views import Card


class UI:
    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        pass


class Keypad:
    def set_active_page(self, page):
        pass


class Settings:
    def get(self, name, default=None):
        return default


def coords(obj):
    area = lv.area_t()
    obj.get_coords(area)
    return area


def white_test():
    # Whether a pixel of the drawn screen is white. The simulator draws the whole
    # screen into one buffer, a bit per pixel on mono.
    lv.refr_now(None)
    line = Display.LINE_SIZE_BYTES
    data = lv.disp_get_default().driver.draw_buf.buf1.__dereference__(line * Display.HEIGHT)
    return lambda x, y: (data[y * line + (x >> 3)] >> (7 - (x & 7))) & 1 == 1


def check_bottom_left(item, white):
    # The card is symmetric, so the bottom-left corner of the item stands for both.
    mid = (item.y1 + item.y2) // 2
    x = item.x1 - 1
    while white(x, mid):
        x -= 1
    side = item.x1 - x

    # Up to the end of the item's rounded corner, short of its label.
    x1, x2 = x - 2, item.x1 + 24
    y1, y2 = item.y2 - 20, item.y2 + 16

    # The item's pixels, reached from inside it without crossing white.
    inside = set()
    todo = [(item.x1 + 20, item.y2 - 1)]
    while todo:
        x, y = todo.pop()
        if (x, y) in inside or not (item.x1 <= x < x2 and y1 <= y <= item.y2) or white(x, y):
            continue
        inside.add((x, y))
        todo += [(x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)]

    def edge(x, y):
        return any(white(x + dx, y + dy) for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)))

    item_edge = [p for p in inside if edge(*p)]
    border_edge = [(x, y) for y in range(y1, y2) for x in range(x1, x2)
                   if (x, y) not in inside and not white(x, y) and edge(x, y)]
    assert len(item_edge) > 20 and len(border_edge) > 20, (len(item_edge), len(border_edge))
    closest = min((bx - x) ** 2 + (by - y) ** 2 for x, y in item_edge for bx, by in border_edge)
    assert closest >= side * side, (closest, side * side)


def test_last_item():
    # The card where the main screen puts it, on its black background.
    screen = lv.obj(lv.scr_act())
    screen.set_size(Display.WIDTH, Display.HEIGHT)
    screen.set_style_bg_color(lv.color_hex(0), 0)
    screen.set_style_pad_all(0, 0)
    screen.set_style_border_width(0, 0)
    screen.set_style_radius(0, 0)
    card = Card(title='Auto-Shutdown', icon='ICON_COUNTDOWN')
    card.set_pos(CARD_PAD_LEFT, STATUSBAR_HEIGHT)
    card.set_size(Display.WIDTH - (CARD_PAD_LEFT + CARD_PAD_RIGHT),
                  Display.HEIGHT - (CARD_PAD_BOTTOM + STATUSBAR_HEIGHT))
    card.mount(screen)
    page = AutoShutdownSettingPage()
    group = lv.group_create()
    try:
        card.set_page(page)
        lv.scr_act().update_layout()
        page.attach(group)
        container = page.scroll_container.lvgl_root
        last = page.scroll_container.children[-1].lvgl_root
        lv.gridnav_set_focused(container, last, False)
        last.add_state(lv.STATE.FOCUS_KEY)
        lv.scr_act().update_layout()
        assert container.get_scroll_bottom() == 0, container.get_scroll_bottom()

        item = coords(last)
        if passport.IS_COLOR:
            assert item.y2 == coords(page.lvgl_root).y2, (item.y2, coords(page.lvgl_root).y2)
        else:
            check_bottom_left(item, white_test())
    finally:
        page.detach()
        page.unmount()
        card.unmount()
        screen.delete()
        group._del()


Display()
original = common.ui, common.keypad, common.settings
common.ui, common.keypad, common.settings = UI(), Keypad(), Settings()
try:
    test_last_item()
finally:
    common.ui, common.keypad, common.settings = original

return_value.write(b'OK')
