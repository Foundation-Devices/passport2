# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A page that must be read to its end has Forward from the start only if all of its text
# fits. A menu leaves the card without a header, so the page's own header takes some of
# the text's room after the page opens: a text just too long must not count as read.
# A question's checkmark follows the same rule, as what it accepts can be below the fold.

import passport
import constants

if not passport.IS_COLOR:
    # As main.py does, before the card reads them.
    constants.set_gen1_constants()

import common
import lvgl as lv
import microns
import uasyncio as asyncio
from constants import CARD_HEADER_HEIGHT, CARD_PAD_BOTTOM, CARD_PAD_LEFT, CARD_PAD_RIGHT, STATUSBAR_HEIGHT
from display import Display
from pages import LongQuestionPage, LongTextPage
from views import Card


class UI:
    def __init__(self, card):
        self.card = card
        self.right_micron = None

    def get_active_page(self):
        return self.card.page

    def set_page(self, page):
        self.card.set_page(page)

    push_page = set_page
    pop_page = set_page

    def set_card_header(self, force_all=False, **header):
        previous = self.card.get_header()
        self.card.set_header(force_all=force_all, **header)
        return previous

    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        self.right_micron = micron

    def set_more_below(self, more_below):
        pass


class Keypad:
    def set_active_page(self, page):
        pass


def review_page(text):
    return LongTextPage(text=text, card_header={'title': 'Wallet policy'}, require_scroll_to_end=True)


def question_page(text):
    return LongQuestionPage(text=text, card_header={'title': 'Wallet policy'})


def check_page(make_page, accept, lines):
    page = make_page('\n'.join(['Line'] * lines))
    asyncio.run(page.display())
    # As the next screen refresh does before drawing.
    lv.scr_act().update_layout()

    container = page.container.lvgl_root
    below = container.get_scroll_bottom()
    fits = below <= 0
    assert (common.ui.right_micron == accept) == fits, (lines, below)
    page.right_action(False)
    assert page.done == fits, (lines, below)
    if not fits:
        container.scroll_to_y(below, lv.ANIM.OFF)
        assert common.ui.right_micron == accept, (lines, below)
        page.right_action(False)
        assert page.done and page.result is True, (lines, below)

    # As show() does when the page closes, so the next one opens on the menu's header again.
    page.restore_statusbar_and_card_header()
    return below


def check_card(card_title):
    screen = lv.obj(lv.scr_act())
    screen.set_size(Display.WIDTH, Display.HEIGHT)
    card = Card()
    card.set_pos(CARD_PAD_LEFT, STATUSBAR_HEIGHT)
    card.set_size(Display.WIDTH - (CARD_PAD_LEFT + CARD_PAD_RIGHT),
                  Display.HEIGHT - (CARD_PAD_BOTTOM + STATUSBAR_HEIGHT))
    card.mount(screen)
    # A card applies its header styles only while mounted.
    card.set_header(title=card_title)
    group = lv.group_create()
    card.attach(group)
    common.ui = UI(card)
    try:
        for make_page, accept in ((review_page, microns.Forward), (question_page, microns.Checkmark)):
            below = [check_page(make_page, accept, lines) for lines in range(1, 17)]
            # Some fit, and one goes past the screen by less than the header's height.
            assert below[0] <= 0, below
            assert 0 < min(room for room in below if room > 0) < CARD_HEADER_HEIGHT, below
    finally:
        page = card.page
        card.detach()
        if page is not None:
            page.unmount()
        card.unmount()
        screen.delete()
        group._del()


Display()
original = common.ui, common.keypad
common.keypad = Keypad()
try:
    # Opened from a menu, then on an account's card, which has a header.
    for card_title in (None, 'Primary'):
        check_card(card_title)
finally:
    common.ui, common.keypad = original

return_value.write(b'OK')
