# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# On mono, the keypad test was taller than the card: the row with *, 0 and # was cut
# off, and the page can't scroll while the keys are being tested. Every key must be
# fully visible, clear of the others, with its text inside it.

import passport
import constants

if not passport.IS_COLOR:
    # As main.py does, before the card reads them.
    constants.set_gen1_constants()

import common
import lvgl as lv
from constants import CARD_PAD_LEFT, CARD_PAD_RIGHT, CARD_PAD_BOTTOM, STATUSBAR_HEIGHT
from display import Display
from pages import TestKeypadPage
from views import Card


class UI:
    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        pass


class Keypad:
    def set_intercept_key_cb(self, callback):
        pass


def coords(obj):
    area = lv.area_t()
    obj.get_coords(area)
    return (area.x1, area.y1, area.x2, area.y2)


def visible(obj):
    # What the views around it leave of an object.
    x1, y1, x2, y2 = coords(obj)
    parent = obj.get_parent()
    while parent is not None:
        px1, py1, px2, py2 = coords(parent)
        x1, y1, x2, y2 = max(x1, px1), max(y1, py1), min(x2, px2), min(y2, py2)
        parent = parent.get_parent()
    return (x1, y1, x2, y2)


def test_every_key_fits():
    # The card where the main screen puts it.
    screen = lv.obj(lv.scr_act())
    screen.set_size(Display.WIDTH, Display.HEIGHT)
    screen.set_style_pad_all(0, 0)
    screen.set_style_border_width(0, 0)
    card = Card(title='Keypad Test')
    card.set_pos(CARD_PAD_LEFT, STATUSBAR_HEIGHT)
    card.set_size(Display.WIDTH - (CARD_PAD_LEFT + CARD_PAD_RIGHT),
                  Display.HEIGHT - (CARD_PAD_BOTTOM + STATUSBAR_HEIGHT))
    card.mount(screen)
    page = TestKeypadPage()
    try:
        card.set_page(page)
        lv.scr_act().update_layout()

        keys = []
        for key, state in page.keypad_view.key_state.items():
            frame = state['frame'].lvgl_root
            area = coords(frame)
            assert visible(frame) == area, (key, area, visible(frame))

            x1, _, x2, _ = coords(state['label'].lvgl_root)
            assert area[0] < x1 and x2 < area[2], (key, area, x1, x2)

            for other, (ox1, oy1, ox2, oy2) in keys:
                apart = area[2] < ox1 or ox2 < area[0] or area[3] < oy1 or oy2 < area[1]
                assert apart, (key, area, other, (ox1, oy1, ox2, oy2))
            keys.append((key, area))
        assert len(keys) == 18, len(keys)
    finally:
        page.unmount()
        card.unmount()
        screen.delete()


Display()
original = common.ui, common.keypad
common.ui, common.keypad = UI(), Keypad()
try:
    test_every_key_fits()
finally:
    common.ui, common.keypad = original

return_value.write(b'OK')
