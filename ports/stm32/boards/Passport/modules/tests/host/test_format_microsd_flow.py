# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: Format Card ends when a step fails, and only erases the card the user agreed to erase."""

import asyncio
import os
import runpy
import sys
import types
from pathlib import Path

import pytest


MODULES = Path(__file__).resolve().parents[2]
QUESTION = ('QuestionPage', 'Erase and reformat the microSD card?')
FORMATTING = ('ProgressPage', 'Formatting microSD')
MAKING = ('spinner', 'Creating new file system')
INSERT = ('InsertMicroSDPage', None)
FAILED = ('ErrorPage', 'Unable to complete formatting.')
COMPLETE = ('SuccessPage', 'Formatting complete.')
BLOCKS = 1024


class Error:
    MICROSD_CARD_MISSING = 'missing'
    MICROSD_FORMAT_ERROR = 'format error'


class Card:
    def __init__(self, number, answers=True, formattable=True):
        self.number = number
        self.answers = answers
        self.formattable = formattable
        self.blocks = 0
        self.file_systems = 0

    @property
    def untouched(self):
        return not self.blocks and not self.file_systems


@pytest.fixture
def slot(monkeypatch):
    """Runs the flow and its tasks with a card slot. Returns what was shown, and who was erased."""
    slot = types.SimpleNamespace(card=None, powered=None, events=[], answers=[], swaps={}, microns=None)

    def happened(event):
        # Something in `swaps` puts another card in the slot, or none, when it comes up.
        slot.events.append(event)
        if event in slot.swaps:
            slot.card = slot.swaps.pop(event)

    class SDCard:
        # As sdcard.c: a card says who it is when it's powered up, and one that was swapped in
        # takes no command until then.
        def present(self):
            return slot.card is not None

        def power(self, on):
            if not on:
                slot.powered = None
            elif slot.powered is None and slot.card is not None and slot.card.answers:
                slot.powered = slot.card
            return slot.powered is not None

        def cid(self):
            return slot.powered and slot.powered.number

        def ioctl(self, op, _arg):
            # mkfs() powers the card up through the block device it's given (1 is INIT).
            return 0 if op == 1 and self.power(1) else 5

        def readblocks(self, block, data):
            return slot.powered is not None and slot.powered is slot.card

        def writeblocks(self, block, data):
            if slot.powered is None or slot.powered is not slot.card:
                return False
            slot.card.blocks += 1
            if ('block', block) in slot.swaps:
                slot.card = slot.swaps.pop(('block', block))
            return True

    class VfsFat:
        @staticmethod
        def mkfs(sd):
            if sd.ioctl(1, 0) != 0 or not sd.readblocks(0, None) or not slot.card.formattable:
                raise OSError(5)
            slot.card.file_systems += 1

    class Page:
        def __init__(self, text=None, **kwargs):
            self.text = text
            self.kwargs = kwargs

        async def show(self):
            happened((type(self).__name__, self.text))
            if type(self).__name__ not in ('QuestionPage', 'InsertMicroSDPage'):
                return None
            answer = slot.answers.pop(0)
            if isinstance(answer, Card):
                # Passport can't mount these cards, so the page only goes on if any card will do.
                slot.card = answer
                return self.kwargs.get('any_card', False)
            return answer

    class ProgressPage(Page):
        def set_progress(self, percent):
            pass

        def set_result(self, result):
            self.result = result

        async def show(self):
            slot.microns = [self.kwargs.get(side, 'an arrow') for side in ('left_micron', 'right_micron')]
            await super().show()
            while not hasattr(self, 'result'):
                await asyncio.sleep(0)
            return self.result

    async def spinner_task(text, task, args=()):
        happened(('spinner', text))
        result = []

        async def on_done(*values):
            result.extend(values)

        await task(on_done, *args)
        return tuple(result)

    async def sleep_ms(_ms):
        await asyncio.sleep(0)

    def umount(_path):
        raise OSError(19)

    def load(path, name):
        return runpy.run_path(str(MODULES / path))[name]

    pages = types.SimpleNamespace(ProgressPage=ProgressPage, **{
        name: type(name, (Page,), {}) for name in ('QuestionPage', 'InsertMicroSDPage', 'SuccessPage', 'ErrorPage')})
    animations = types.SimpleNamespace(TRANSITION_DIR_REPLACE=0, TRANSITION_DIR_POP=1, TRANSITION_DIR_PUSH=2)
    stubs = {
        'animations': types.SimpleNamespace(constants=animations),
        'animations.constants': animations,
        'callgate': types.SimpleNamespace(fill_random=lambda data: None),
        'common': types.SimpleNamespace(
            ui=None, settings=None, system=types.SimpleNamespace(get_sd_root=lambda: '/sd')),
        'errors': types.SimpleNamespace(Error=Error),
        'pages': pages,
        'passport': types.SimpleNamespace(IS_SIMULATOR=False),
        'pyb': types.SimpleNamespace(SDCard=SDCard),
        'uasyncio': types.SimpleNamespace(sleep_ms=sleep_ms),
        'uerrno': types.SimpleNamespace(ENODEV=19, ENOENT=2),
        'utils': types.SimpleNamespace(
            handle_fatal_error=None, spinner_task=spinner_task, start_task=asyncio.ensure_future),
        'utime': types.SimpleNamespace(),
    }
    monkeypatch.setattr(os, 'umount', umount, raising=False)
    monkeypatch.setattr(os, 'VfsFat', VfsFat, raising=False)
    for name, stub in stubs.items():
        monkeypatch.setitem(sys.modules, name, stub)
    monkeypatch.setitem(sys.modules, 'files', types.SimpleNamespace(**runpy.run_path(str(MODULES / 'files.py'))))
    monkeypatch.setitem(sys.modules, 'flows', types.SimpleNamespace(Flow=load('flows/flow.py', 'Flow')))
    monkeypatch.setitem(sys.modules, 'tasks', types.SimpleNamespace(
        format_microsd_task=load('tasks/format_microsd_task.py', 'format_microsd_task'),
        make_microsd_file_system_task=load(
            'tasks/make_microsd_file_system_task.py', 'make_microsd_file_system_task')))
    format_flow = load('flows/format_microsd_flow.py', 'FormatMicroSDFlow')

    async def run():
        flow = format_flow()
        for _ in range(20):
            if flow.done:
                return flow.result
            await flow.state()
        pytest.fail('Format Card never ends: {}'.format(slot.events))

    slot.run = lambda: asyncio.run(run())
    return slot


def test_formats_the_card(slot):
    slot.card = card = Card(1)
    slot.answers = [True]
    assert slot.run() is True
    assert slot.events == [QUESTION, FORMATTING, MAKING, COMPLETE]
    assert (card.blocks, card.file_systems) == (BLOCKS, 1)
    # Nothing can be pressed on the progress page.
    assert slot.microns == [None, None]


def test_no_leaves_the_card_alone(slot):
    slot.card = card = Card(1)
    slot.answers = [False]
    assert slot.run() is False
    assert slot.events == [QUESTION]
    assert card.untouched


def test_no_file_system_reports_an_error(slot):
    slot.card = Card(1, formattable=False)
    slot.answers = [True]
    assert slot.run() is False
    assert slot.events == [QUESTION, FORMATTING, MAKING, FAILED]


def test_card_that_does_not_answer_reports_an_error(slot):
    slot.card = Card(1, answers=False)
    slot.answers = [True]
    assert slot.run() is False
    assert slot.events == [QUESTION, FORMATTING, FAILED]


# When the first card leaves the slot, and what was shown by then.
MOMENTS = {
    'while formatting': (('block', 10), [QUESTION, FORMATTING]),
    'after the last block': (('block', BLOCKS - 1), [QUESTION, FORMATTING, MAKING]),
    'before the file system': (MAKING, [QUESTION, FORMATTING, MAKING]),
}


@pytest.mark.parametrize('moment', MOMENTS)
def test_card_taken_out_asks_again_for_the_next_card(slot, moment):
    when, before = MOMENTS[moment]
    slot.card, slot.swaps, other = Card(1), {when: None}, Card(2)
    slot.answers = [True, other, True]
    assert slot.run() is True
    assert slot.events == before + [INSERT, QUESTION, FORMATTING, MAKING, COMPLETE]
    assert (other.blocks, other.file_systems) == (BLOCKS, 1)


@pytest.mark.parametrize('moment', MOMENTS)
def test_next_card_can_be_kept(slot, moment):
    when, before = MOMENTS[moment]
    slot.card, slot.swaps, other = Card(1), {when: None}, Card(2)
    slot.answers = [True, other, False]
    assert slot.run() is False
    assert slot.events == before + [INSERT, QUESTION]
    assert other.untouched


@pytest.mark.parametrize('moment', MOMENTS)
@pytest.mark.parametrize('erase', [True, False])
def test_card_swapped_without_being_missed_asks_about_the_new_one(slot, moment, erase):
    # The slot is never seen empty here, so only the identity of the card gives it away.
    first, other = Card(1), Card(2)
    slot.card, slot.swaps = first, {MOMENTS[moment][0]: other}
    slot.answers = [True, erase]
    assert slot.run() is erase
    asked = [QUESTION, FORMATTING, MAKING, QUESTION]
    assert slot.events == asked + ([FORMATTING, MAKING, COMPLETE] if erase else [])
    assert first.file_systems == 0
    assert (other.blocks, other.file_systems) == ((BLOCKS, 1) if erase else (0, 0))


def test_no_card_asks_again_once_there_is_one(slot):
    other = Card(1)
    slot.answers = [True, other, False]
    assert slot.run() is False
    assert slot.events == [QUESTION, FORMATTING, INSERT, QUESTION]
    assert other.untouched


def test_card_taken_out_and_leaving(slot):
    slot.card, slot.swaps = Card(1), {MAKING: None}
    slot.answers = [True, False]
    assert slot.run() is False
    assert slot.events == [QUESTION, FORMATTING, MAKING, INSERT]
    # The next card is powered up from the start.
    assert slot.powered is None
