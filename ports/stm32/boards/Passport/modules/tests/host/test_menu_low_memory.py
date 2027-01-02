# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: a menu that runs out of memory is made once more without the page before it."""

import asyncio
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


MODULES = Path(__file__).resolve().parents[2]


class Flow:
    def __init__(self, initial_state, name):
        self.done = False

    def cleanup(self):
        pass

    def set_result(self, result):
        self.done = True


class Page:
    pass


@pytest.fixture
def screen(monkeypatch):
    """What each menu page showed, and each page put on the card without waiting for it.

    The cards slide for the first `sliding` waits."""
    seen = SimpleNamespace(menus=[], pages=[], sliding=0)

    class MenuPage:
        def __init__(self, items, *args, **kwargs):
            self.items = items

        async def show(self):
            seen.menus.append([item['label'] for item in self.items])

    def set_page(page):
        assert not seen.sliding
        seen.pages.append(page)

    async def sleep_ms(_ms):
        seen.sliding -= 1

    ui = SimpleNamespace(is_top_level=lambda: False, set_page=set_page)
    keypad = SimpleNamespace(is_animating=lambda: seen.sliding > 0)
    monkeypatch.setitem(sys.modules, 'common', SimpleNamespace(ui=ui, keypad=keypad))
    monkeypatch.setitem(sys.modules, 'uasyncio', SimpleNamespace(sleep_ms=sleep_ms))
    monkeypatch.setitem(sys.modules, 'microns', SimpleNamespace(Back=None, Checkmark=None))
    monkeypatch.setitem(sys.modules, 'pages', SimpleNamespace(MenuPage=MenuPage, Page=Page, ShutdownPage=None))
    monkeypatch.setitem(sys.modules, 'flows', SimpleNamespace(Flow=Flow, PageFlow=None))
    monkeypatch.setitem(sys.modules, 'animations.constants',
                        SimpleNamespace(TRANSITION_DIR_POP=0, TRANSITION_DIR_PUSH=1))
    return seen


def show_menu(failures, **kwargs):
    left = [failures]

    def menu():
        if left[0]:
            left[0] -= 1
            raise MemoryError()
        return [{'label': 'Import'}]

    flow = runpy.run_path(str(MODULES / 'flows' / 'menu_flow.py'))['MenuFlow'](menu, **kwargs)
    asyncio.run(flow.show_menu())
    assert flow.done


def test_a_menu_that_fits_replaces_the_page_before_it_as_always(screen):
    show_menu(0)
    assert screen.menus == [['Import']]
    assert screen.pages == []


def test_a_menu_out_of_memory_is_made_again_without_the_page_before_it(screen):
    show_menu(1, dynamic=lambda: [{'label': 'Extension'}])
    assert screen.menus == [['Extension', 'Import']]
    assert [type(page) for page in screen.pages] == [Page]


def test_a_menu_out_of_memory_during_a_slide_waits_for_its_end(screen):
    # The old card frees its memory when the slide ends, so an earlier try has no more room.
    screen.sliding = 3
    show_menu(1)
    assert screen.sliding == 0
    assert screen.menus == [['Import']]
    assert [type(page) for page in screen.pages] == [Page]


def test_a_menu_that_fits_during_a_slide_does_not_wait(screen):
    screen.sliding = 3
    show_menu(0)
    assert screen.sliding == 3
    assert screen.menus == [['Import']]


def test_a_menu_that_never_fits_still_fails(screen):
    with pytest.raises(MemoryError):
        show_menu(2)
    assert screen.menus == []
