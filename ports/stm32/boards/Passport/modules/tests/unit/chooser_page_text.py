# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A chooser's text has air around it: it started at the very top of the page, its lines
# ran almost to the sides, and the first option followed close. The text and all of its
# options still show at once, on both screens.

import passport
import constants

if not passport.IS_COLOR:
    # As main.py does, before the card reads them.
    constants.set_gen1_constants()

import common
import flows
import lvgl as lv
import menus
import pages
import uasyncio as asyncio
from constants import CARD_PAD_LEFT, CARD_PAD_RIGHT, CARD_PAD_BOTTOM, STATUSBAR_HEIGHT
from display import Display
from errors import Error
from views import Card


class UI:
    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        pass

    def set_more_below(self, more_below):
        pass


class Settings:
    def get(self, key, default=None):
        return default


def coords(view):
    area = lv.area_t()
    view.lvgl_root.get_coords(area)
    return area


def check(page, top, bottom, sides):
    card = Card(title='Title')
    card.set_size(Display.WIDTH - (CARD_PAD_LEFT + CARD_PAD_RIGHT),
                  Display.HEIGHT - (CARD_PAD_BOTTOM + STATUSBAR_HEIGHT))
    card.mount(lv.scr_act())
    try:
        card.set_page(page)
        lv.scr_act().update_layout()
        text = page.text_view.lvgl_root
        paddings = (text.get_style_pad_top(0), text.get_style_pad_bottom(0),
                    text.get_style_pad_left(0), text.get_style_pad_right(0))
        assert paddings == (top, bottom, sides, sides), (page.text, paddings)
        assert not page.text.startswith('\n') and not page.text.endswith('\n'), page.text
        area, options = coords(page), coords(page.scroll_container)
        assert coords(page.text_view).y1 == area.y1 and coords(page.text_view).y2 < options.y1, page.text
        assert page.scroll_container.lvgl_root.get_scroll_bottom() <= 0, (page.text, options.y1, options.y2)
        assert options.y2 <= area.y2, (page.text, options.y2, area.y2)
    finally:
        page.unmount()
        card.unmount()


async def large_transaction_page():
    # The page the flow shows for a transaction too large to scan quickly.
    shown = []

    class Scan:
        def __init__(self, *args, **kwargs):
            pass

        async def run(self):
            return Error.PSBT_OVERSIZED

    class Chooser(pages.YesNoChooserPage):
        async def show(self):
            shown.append(self)
            return True

    originals = flows.ScanQRFlow, pages.YesNoChooserPage
    flows.ScanQRFlow, pages.YesNoChooserPage = Scan, Chooser
    try:
        await flows.SignPsbtQRFlow().scan_transaction()
    finally:
        flows.ScanQRFlow, pages.YesNoChooserPage = originals
    assert len(shown) == 1
    return shown[0]


Display()
originals = common.ui, common.settings
common.ui, common.settings = UI(), Settings()
try:
    margins = (20, 18, 16) if passport.IS_COLOR else (12, 12, 14)
    entry = [entry for entry in menus.advanced_menu() if entry['label'] == 'Signing Overview'][0]
    check(pages.SettingPage(**entry['args']), *margins)
    for text in ('Explore receive or change addresses?', 'Review the raw descriptor and extended public keys?',
                 'How would you like to back up this wallet policy?'):
        check(pages.YesNoChooserPage(text=text), *margins)
    # Too long for the usual margins.
    check(asyncio.run(large_transaction_page()), *((18, 14, 16) if passport.IS_COLOR else (7, 7, 14)))
finally:
    common.ui, common.settings = originals

return_value.write(b'OK')
