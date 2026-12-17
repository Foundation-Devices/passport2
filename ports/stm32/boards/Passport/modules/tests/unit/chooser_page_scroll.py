# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A setting page that opens on an option below its first screen scrolls that option just
# into view, and never past the last option.

import passport
import constants

if not passport.IS_COLOR:
    # As main.py does, before the card reads them.
    constants.set_gen1_constants()

import common
import lvgl as lv
from constants import CARD_PAD_LEFT, CARD_PAD_RIGHT, CARD_PAD_BOTTOM, STATUSBAR_HEIGHT
from display import Display
from pages import AutoShutdownSettingPage, BrightnessSettingPage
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
    value = None

    def get(self, name, default=None):
        return Settings.value


class System:
    def get_screen_brightness(self, default):
        return Settings.value


def coords(obj):
    area = lv.area_t()
    obj.get_coords(area)
    return area


def check_opens_on(page_class, value):
    screen = lv.obj(lv.scr_act())
    screen.set_size(Display.WIDTH, Display.HEIGHT)
    card = Card(title='Setting', icon='ICON_COUNTDOWN')
    card.set_pos(CARD_PAD_LEFT, STATUSBAR_HEIGHT)
    card.set_size(Display.WIDTH - (CARD_PAD_LEFT + CARD_PAD_RIGHT),
                  Display.HEIGHT - (CARD_PAD_BOTTOM + STATUSBAR_HEIGHT))
    card.mount(screen)
    Settings.value = value
    page = page_class()
    group = lv.group_create()
    try:
        card.set_page(page)
        lv.scr_act().update_layout()
        page.attach(group)
        lv.scr_act().update_layout()

        container = page.scroll_container.lvgl_root
        area = coords(container)
        top = area.y1 + container.get_style_pad_top(0)
        bottom = area.y2 - container.get_style_pad_bottom(0)
        item = coords(page.scroll_container.children[page.selected_idx].lvgl_root)
        scroll_y = container.get_scroll_y()
        state = (value, scroll_y, container.get_scroll_bottom(), item.y1 - top, bottom - item.y2)

        assert top <= item.y1 and item.y2 <= bottom, state
        assert scroll_y == 0 or item.y2 == bottom, state
    finally:
        page.detach()
        page.unmount()
        card.unmount()
        screen.delete()
        group._del()


Display()
original = common.ui, common.keypad, common.settings, common.system
common.ui, common.keypad, common.settings, common.system = UI(), Keypad(), Settings(), System()
try:
    for page_class in (AutoShutdownSettingPage, BrightnessSettingPage):
        for option in page_class.OPTIONS:
            check_opens_on(page_class, option['value'])
finally:
    common.ui, common.keypad, common.settings, common.system = original

return_value.write(b'OK')
