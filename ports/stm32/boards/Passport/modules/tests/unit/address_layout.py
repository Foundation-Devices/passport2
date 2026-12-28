# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# An address is laid out in lines that fit across a page, so LVGL never wraps one, and a
# 62-character address takes four lines: the verified address page then fits on screen. On the
# Founder's Edition, where the scrollbar never fades, no line runs under it.

import passport
import constants

if not passport.IS_COLOR:
    # As main.py does, before the card reads them.
    constants.set_gen1_constants()

import common
import lvgl as lv
from constants import CARD_PAD_LEFT, CARD_PAD_RIGHT, CARD_PAD_BOTTOM, STATUSBAR_HEIGHT
from display import Display
from pages import LongQuestionPage, LongTextPage, SuccessPage
from public_constants import MARGIN_FOR_ADDRESSES
from utils import address_page_width, stylize_address
from views import Card, VerifiedIcon

# The first BIP-86 address of the abandon seed, and the P2WSH address of BIP-173.
TAPROOT = 'bc1p5cyxnuxmeuwuvkwfem96lqzszd02n6xdcjrs20cac6yqjjwudpxqkedrcr'
P2WSH = 'bc1qrp33g0q5c5txsp9arysrx4k6zdkfs4nce4xj0gdcccefvpysxf3qccfmv3'
# A valid Taproot address of wide letters, too wide for four groups to a line.
WIDE = 'bc1pmwmwmwmwmwmwmwmwmwmwmwmwmwmwmwmwmwmwmwmwmwmwmwmwmwmqxh6f5e'
# Not an address, but as wide as a legacy one can be.
WIDE_LEGACY = '1' + 'W' * 33


class UI:
    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        pass


class Keypad:
    def set_active_page(self, page):
        pass


def show(page, check):
    card = Card(title='Primary')
    card.set_size(Display.WIDTH - (CARD_PAD_LEFT + CARD_PAD_RIGHT),
                  Display.HEIGHT - (CARD_PAD_BOTTOM + STATUSBAR_HEIGHT))
    card.mount(lv.scr_act())
    try:
        card.set_page(page)
        lv.scr_act().update_layout()
        check(page)
    finally:
        page.unmount()
        card.unmount()


def test_layout():
    line_height = lv.font_default().line_height

    for address in (TAPROOT, P2WSH, WIDE, WIDE_LEGACY):
        text = stylize_address(address)
        lines = text.count('\n') + 1

        def unwrapped(page):
            label = page.text.lvgl_root
            assert label.get_content_width() == address_page_width(), label.get_content_width()
            assert label.get_content_height() == lines * line_height, (address, lines)

        show(LongTextPage(text=text, centered=True, margins=MARGIN_FOR_ADDRESSES), unwrapped)

        if address in (TAPROOT, P2WSH):
            assert lines == 4, (address, lines)

            def fits(page):
                assert page.container.lvgl_root.get_scroll_bottom() <= 0, address

            show(SuccessPage(text='{}\n\nReceive Address 3'.format(text), margins=MARGIN_FOR_ADDRESSES,
                             custom_view=VerifiedIcon), fits)


def test_clear_of_scrollbar():
    text = '\n\n'.join([stylize_address(TAPROOT)] * 4)

    for page_class in (LongTextPage, LongQuestionPage, SuccessPage):
        def clear(page):
            container = page.container.lvgl_root
            assert container.get_scroll_bottom() > 0
            hor, ver, area = lv.area_t(), lv.area_t(), lv.area_t()
            container.get_scrollbar_area(hor, ver)
            assert ver.x2 > ver.x1
            label = page.text_view if page_class is SuccessPage else page.text
            label.lvgl_root.get_coords(area)
            assert area.x2 < ver.x1, (page_class, area.x2, ver.x1)

        show(page_class(text=text, margins=MARGIN_FOR_ADDRESSES), clear)


Display()
original_ui, original_keypad = common.ui, common.keypad
common.ui, common.keypad = UI(), Keypad()
try:
    test_layout()
    if not passport.IS_COLOR:
        test_clear_of_scrollbar()
finally:
    common.ui, common.keypad = original_ui, original_keypad

return_value.write(b'OK')
