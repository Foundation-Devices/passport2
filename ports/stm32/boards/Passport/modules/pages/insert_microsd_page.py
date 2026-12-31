# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# insert_microsd_page.py

import lvgl as lv
import pyb
from pages import StatusPage
from styles.colors import DEFAULT_LARGE_ICON_COLOR
import microns

INSERT_TEXT = 'Please insert a\nmicroSD card.'
UNREADABLE_TEXT = "Passport can't read this microSD card.\n\nUse a card formatted as FAT32, then try again."


class InsertMicroSDPage(StatusPage):
    def __init__(self, text=None, card_header=None,
                 statusbar=None, left_micron=microns.Back, right_micron=microns.Retry, any_card=False):
        # Format Card can use a card that Passport can't mount.
        self.any_card = any_card
        # Unless the caller gives its own, the text and header follow the slot.
        self.slot_text = text is None
        self.slot_header = card_header is None
        slot_text, slot_header = self.slot_message()

        super().__init__(
            text=slot_text if self.slot_text else text,
            icon=lv.LARGE_ICON_MICROSD,
            icon_color=DEFAULT_LARGE_ICON_COLOR,
            card_header=slot_header if self.slot_header else card_header,
            statusbar=statusbar,
            left_micron=left_micron,
            right_micron=right_micron)

    @staticmethod
    def slot_message():
        # Flows show this page when the card can't be used. With a card in the slot,
        # that means Passport couldn't mount it: it isn't FAT, like an exFAT card.
        if pyb.SDCard().present():
            return UNREADABLE_TEXT, {'title': 'Unreadable microSD'}
        return INSERT_TEXT, {'title': 'No microSD'}

    def on_card_change(self, usable):
        # A card was inserted or removed while the page is open. A card Passport can
        # mount resumes the flow. Otherwise the page says why it can't go on: the card
        # inserted can't be read, or the slot is empty again.
        if self.any_card:
            usable = pyb.SDCard().present()

        if not usable:
            import common

            text, card_header = self.slot_message()
            if self.slot_text and text != self.text:
                self.set_text(text)
            if self.slot_header:
                # Not kept as prev_card_header: leaving the page restores the header it found.
                common.ui.set_card_header(**card_header)
        return usable

    async def show(self):
        from utils import show_page_with_sd_card

        result = False

        def on_sd_card_change(sd_card_present):
            # Treat SD card being inserted as success.
            nonlocal result
            result = self.on_card_change(sd_card_present)
            return result

        async def on_result(res):
            nonlocal result
            result = res
            return True

        def on_exception(exception):
            self.handle_fatal_error(exception)
            return True

        await show_page_with_sd_card(self, on_sd_card_change, on_result, on_exception)

        return result
