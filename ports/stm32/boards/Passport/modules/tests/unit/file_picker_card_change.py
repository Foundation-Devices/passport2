# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Taking the card out while the file picker shows a folder, then putting it back,
# left Passport on "Please insert a microSD card" with the card in: the flow went
# to the insert page twice, so the card brought back the insert page, not the list.

import uasyncio as asyncio

import common
import pages
import utils
from files import CardMissingError
from flows import FilePickerFlow, file_picker_flow as picker

ROOT = '/sd'
FILE = ('a.bin', ROOT + '/a.bin', False)
FOLDER = ('f', ROOT + '/f', True)


class System:
    def get_sd_root(self):
        return ROOT


class Page:
    def __init__(self, kind, card_header=None, **kwargs):
        self.kind = kind
        self.title = card_header['title'] if card_header else None
        self.done = False
        self.result = None

    def set_result(self, result):
        self.result = result
        self.done = True


def list_page(**kwargs):
    return Page('list', **kwargs)


def empty_page(**kwargs):
    return Page('empty', **kwargs)


class Card:
    def __init__(self):
        self.inserted = False
        self.tree = {}
        self.events = []
        self.shown = []

    def get_file_list(self, path, **kwargs):
        if not self.inserted:
            raise CardMissingError()
        return list(self.tree.get(path, []))

    async def show_page_with_sd_card(self, page, on_sd_card_change, on_result, on_exception=None):
        # Plays the next events: a card taken out or put in, or the user's answer.
        self.shown.append((page.kind, page.title))
        while True:
            event, value = self.events.pop(0)
            if event == 'card':
                self.inserted = value
                if on_sd_card_change(value):
                    return
                if not page.done:
                    continue
                value = page.result
            if await on_result(value):
                return


card = Card()


class InsertMicroSDPage:
    # The user puts a card in, and the page returns True as for a card that mounts.
    def __init__(self, **kwargs):
        pass

    async def show(self):
        card.shown.append(('insert', None))
        card.inserted = True
        return True


async def run(inserted, tree, events):
    card.inserted = inserted
    card.tree = tree
    card.events = events
    card.shown = []
    # Flow.run() without its fatal error page, so a failure ends the test.
    flow = FilePickerFlow(show_folders=True)
    while not flow.done:
        await flow.state()
    assert not card.events, card.events
    return flow.result, card.shown


async def run_tests():
    # The report: no card, the card goes in, out, and back in, then a file is picked.
    result, shown = await run(False, {ROOT: [FILE]}, [('card', False), ('pick', FILE)])
    assert shown == [('insert', None), ('list', 'microSD'), ('insert', None), ('list', 'microSD')], shown
    assert result == FILE

    # The same with "No files found" shown, left with Back.
    result, shown = await run(True, {}, [('card', False), ('pick', False)])
    assert shown == [('empty', 'microSD'), ('insert', None), ('empty', 'microSD')], shown
    assert result is None

    # A card change on an empty folder shows that folder again, even after an
    # earlier Back from it.
    result, shown = await run(True, {ROOT: [FOLDER, FILE]}, [
        ('pick', FOLDER), ('pick', False),
        ('pick', FOLDER), ('card', True), ('pick', False),
        ('pick', FILE)])
    assert shown == [('list', 'microSD'), ('empty', 'f'), ('list', 'microSD'),
                     ('empty', 'f'), ('empty', 'f'), ('list', 'microSD')], shown
    assert result == FILE


originals = (common.system, picker.get_file_list, picker.FilePickerPage, picker.StatusPage,
             utils.show_page_with_sd_card, pages.InsertMicroSDPage)
try:
    common.system = System()
    picker.get_file_list = card.get_file_list
    picker.FilePickerPage = list_page
    picker.StatusPage = empty_page
    utils.show_page_with_sd_card = card.show_page_with_sd_card
    pages.InsertMicroSDPage = InsertMicroSDPage
    asyncio.run(run_tests())
finally:
    (common.system, picker.get_file_list, picker.FilePickerPage, picker.StatusPage,
     utils.show_page_with_sd_card, pages.InsertMicroSDPage) = originals
return_value.write(b'OK')
