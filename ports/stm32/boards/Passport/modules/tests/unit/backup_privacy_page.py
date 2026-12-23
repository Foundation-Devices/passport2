# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Settings > Advanced > Backup Privacy: off by default, and its page shows the whole
# explanation and the switch at once, on both screens.

import passport
import constants

if not passport.IS_COLOR:
    # As main.py does, before the card reads them.
    constants.set_gen1_constants()

import common
import lvgl as lv
import menus
import uasyncio as asyncio
from constants import CARD_PAD_LEFT, CARD_PAD_RIGHT, CARD_PAD_BOTTOM, STATUSBAR_HEIGHT
from display import Display
from pages import MenuPage
from views import Card

TEXT = ('Exclude account and derived key details for passphrase wallets from future backups.\n\n'
        "These backups won't restore those details.")


class UI:
    def __init__(self, card):
        self.card = card

    def get_active_page(self):
        return self.card.page

    def set_page(self, page):
        self.card.set_page(page)

    def is_top_level(self):
        return False

    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        pass


class Keypad:
    def set_active_page(self, page):
        pass


class Settings:
    def __init__(self):
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


def coords(obj):
    area = lv.area_t()
    obj.get_coords(area)
    return area


def check_page(items, args):
    screen = lv.obj(lv.scr_act())
    screen.set_size(Display.WIDTH, Display.HEIGHT)
    card = Card()
    card.set_pos(CARD_PAD_LEFT, STATUSBAR_HEIGHT)
    card.set_size(Display.WIDTH - (CARD_PAD_LEFT + CARD_PAD_RIGHT),
                  Display.HEIGHT - (CARD_PAD_BOTTOM + STATUSBAR_HEIGHT))
    card.mount(screen)
    group = lv.group_create()
    card.attach(group)
    common.ui = UI(card)
    # As MenuFlow opens it.
    page = MenuPage(items, **args)
    try:
        asyncio.run(page.display())
        # As the next screen refresh does before drawing.
        lv.scr_act().update_layout()

        area = coords(page.lvgl_root)
        text = coords(page.text_view.lvgl_root)
        item = page.visible_items[0]
        switch = coords(item.lvgl_root)
        label = coords(item.label_view.lvgl_root)
        state = (area.y1, area.y2, text.y1, text.y2, switch.y1, switch.y2, label.y1, label.y2)

        assert page.text_view.lvgl_root.get_text() == TEXT
        assert page.lvgl_root.get_scroll_bottom() <= 0 and page.lvgl_root.get_scroll_y() == 0, state
        assert area.y1 <= text.y1 < text.y2 and switch.y2 <= area.y2, state
        # The items overlap by 4 pixels, which the text's bottom padding makes up for.
        assert text.y2 - 12 < switch.y1, state
        # The switch leaves its label a single line.
        assert label.y2 - label.y1 < 24, state
        assert page.get_focused_item()[0] == 0
    finally:
        card.detach()
        page.unmount()
        card.unmount()
        screen.delete()
        group._del()


Display()
originals = common.ui, common.keypad, common.settings
common.keypad, common.settings = Keypad(), Settings()
try:
    entries = [entry for entry in menus.advanced_menu() if entry['label'] == 'Backup Privacy']
    assert len(entries) == 1
    entry = entries[0]
    assert entry['args'] == {'text': TEXT}

    item = entry['submenu']()[0]
    assert item['is_toggle']
    for expected in (False, True, False):
        assert item['value'](None) is expected
        check_page(entry['submenu'](), entry['args'])
        item['action'](item, None)
        assert common.settings.get('backup_privacy') is not expected
finally:
    common.ui, common.keypad, common.settings = originals

return_value.write(b'OK')
