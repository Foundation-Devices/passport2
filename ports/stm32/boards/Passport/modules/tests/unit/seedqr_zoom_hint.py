# SPDX-FileCopyrightText: © 2027 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Nothing on a SeedQR page says that it can be zoomed in, so the page before it does, for
# the seed and for a child seed in Key Manager. Back on that page returns to the one before.
# The hint fits on the screen without scrolling.

import passport
import constants

if not passport.IS_COLOR:
    # As main.py does, before the card reads them.
    constants.set_gen1_constants()

import common
import flows
import lvgl as lv
import pages
import uasyncio as asyncio
from constants import CARD_PAD_LEFT, CARD_PAD_RIGHT, CARD_PAD_BOTTOM, STATUSBAR_HEIGHT
from data_codecs.qr_type import QRType
from display import Display
from flows.view_seed_words_flow import ViewSeedWordsFlow
from views import Card

WORDS = 'legal winner thank year wave sausage worth useful legal winner thank yellow'.split()
WARNING = 'The following QR code contains your seed words.'
HINT = 'To copy the QR code by hand, press right'

answers = []
shown = []


class UI:
    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        pass


class Keypad:
    def set_active_page(self, page):
        pass


class InfoPage(pages.InfoPage):
    # Draws each text as on the device, checks it, and presses the next button.
    async def show(self):
        card = Card(title='Advanced')
        card.set_size(Display.WIDTH - (CARD_PAD_LEFT + CARD_PAD_RIGHT),
                      Display.HEIGHT - (CARD_PAD_BOTTOM + STATUSBAR_HEIGHT))
        card.mount(lv.scr_act())
        try:
            card.set_page(self)
            while not self.done:
                lv.scr_act().update_layout()
                text, press = answers.pop(0)
                assert self.text_view.text.startswith(text), self.text_view.text
                if text == HINT:
                    assert self.container.lvgl_root.get_scroll_bottom() <= 0
                press(self)
        finally:
            self.unmount()
            card.unmount()
        return self.result


class FormatPage:
    def __init__(self, options=None, **kwargs):
        # The last one is the SeedQR.
        self.options = options

    async def show(self):
        return self.options[-1]['value']


class SeedWarningFlow:
    def __init__(self, **kwargs):
        pass

    async def run(self):
        return True


class QRPage:
    def __init__(self, qr_type=None, **kwargs):
        shown.append(qr_type)

    async def show(self):
        return True


def back(page):
    page.left_action(False)


def forward(page):
    page.right_action(False)


async def run():
    # From the QR button on the seed words.
    flow = ViewSeedWordsFlow(qr_button=True)
    flow.words = WORDS

    answers.extend([(WARNING, forward), (HINT, back), (WARNING, back)])
    await flow.qr_intro()
    assert not answers and not flow.prev_states

    answers.extend([(WARNING, forward), (HINT, forward)])
    await flow.qr_intro()
    assert not answers and not shown and len(flow.prev_states) == 1
    await flow.state()
    assert shown == [QRType.SEED_QR] and flow.result
    shown.clear()

    # From Key Manager, where SeedWarningFlow shows the warning.
    for qr_type in (QRType.COMPACT_SEED_QR, QRType.SEED_QR):
        flow = ViewSeedWordsFlow(external_key=bytes(32), qr_option=True, key_manager=True)
        flow.words, flow.qr_type = WORDS, qr_type

        answers.append((HINT, back))
        await flow.show_qr()
        assert not answers and not shown and not flow.prev_states

        answers.append((HINT, forward))
        await flow.show_qr()
        assert not answers and shown == [qr_type] and len(flow.prev_states) == 1
        shown.clear()


Display()
saved = (common.ui, common.keypad, pages.InfoPage, pages.ChooserPage, pages.ShowQRPage, flows.SeedWarningFlow)
common.ui, common.keypad = UI(), Keypad()
pages.InfoPage, pages.ChooserPage, pages.ShowQRPage = InfoPage, FormatPage, QRPage
flows.SeedWarningFlow = SeedWarningFlow
try:
    asyncio.run(run())
finally:
    (common.ui, common.keypad, pages.InfoPage, pages.ChooserPage, pages.ShowQRPage,
     flows.SeedWarningFlow) = saved

return_value.write(b'OK')
