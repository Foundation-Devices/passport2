# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A microSD card that Passport can't mount, like an exFAT card, was reported as missing:
# "Please insert a microSD card", with the card in the slot. The page now says the card
# can't be read and which format to use, also when that card is inserted while the page
# is open.

import common
import pyb
from display import Display
from pages import InsertMicroSDPage


class UI:
    def __init__(self):
        self.headers = []

    def set_card_header(self, **header):
        self.headers.append(header)


def unreadable(page):
    return page.text.startswith("Passport can't read this microSD card.") and 'FAT32' in page.text


Display()
original_ui = common.ui
try:
    common.ui = UI()

    pyb.SDCard.ejected = False
    page = InsertMicroSDPage()
    assert unreadable(page)
    assert page.card_header == {'title': 'Unreadable microSD'}

    # The flow starts with the slot empty.
    pyb.SDCard.ejected = True
    page = InsertMicroSDPage()
    assert page.text == 'Please insert a\nmicroSD card.'
    assert page.card_header == {'title': 'No microSD'}

    # A card is inserted that can't be mounted: the page says so and stays.
    pyb.SDCard.ejected = False
    assert page.on_card_change(False) is False
    assert unreadable(page)
    assert common.ui.headers[-1] == {'title': 'Unreadable microSD'}

    # It's taken out again.
    pyb.SDCard.ejected = True
    assert page.on_card_change(False) is False
    assert page.text == 'Please insert a\nmicroSD card.'
    assert common.ui.headers[-1] == {'title': 'No microSD'}

    # A card that can be mounted resumes the flow.
    pyb.SDCard.ejected = False
    assert page.on_card_change(True) is True

    # Format Card goes on with any card, but not without one.
    pyb.SDCard.ejected = True
    page = InsertMicroSDPage(any_card=True)
    assert page.on_card_change(False) is False
    assert page.text == 'Please insert a\nmicroSD card.'
    pyb.SDCard.ejected = False
    assert page.on_card_change(False) is True
    assert page.text == 'Please insert a\nmicroSD card.'

    # A caller's own text and header are kept.
    count = len(common.ui.headers)
    page = InsertMicroSDPage(text='Insert the backup card.', card_header={'title': 'Backup'})
    assert page.on_card_change(False) is False
    assert page.text == 'Insert the backup card.' and page.card_header == {'title': 'Backup'}
    assert len(common.ui.headers) == count
finally:
    common.ui = original_ui
    pyb.SDCard.ejected = False
return_value.write(b'OK')
