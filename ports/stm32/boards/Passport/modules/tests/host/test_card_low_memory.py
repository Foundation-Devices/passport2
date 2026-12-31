# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: a microSD card that can't be mounted for lack of memory gets a second try without the last page."""

import os
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest


MODULES = Path(__file__).resolve().parents[2]
ENODEV = 19


class Page:
    done = False


class SDCard:
    def present(self):
        return True

    def power(self, _on):
        return True


@pytest.fixture
def card(monkeypatch):
    """A card whose first `failures` mounts run out of memory, with `page` on the screen."""
    state = SimpleNamespace(failures=0, mounted=False, mounts=0, page=Page(), animating=False)

    def statvfs(_path):
        if not state.mounted:
            raise OSError(ENODEV)

    def mount(*_args, **_kwargs):
        state.mounts += 1
        if state.mounts <= state.failures:
            raise MemoryError()
        state.mounted = True

    monkeypatch.setattr(os, 'statvfs', statvfs, raising=False)
    monkeypatch.setattr(os, 'mount', mount, raising=False)
    monkeypatch.setattr(os, 'umount', lambda _path: setattr(state, 'mounted', False), raising=False)
    state.set_page = lambda page: setattr(state, 'page', page)

    common = SimpleNamespace(system=SimpleNamespace(get_sd_root=lambda: '/sd'),
                             keypad=SimpleNamespace(is_animating=lambda: state.animating))
    for name, stub in {
        'common': common,
        'lvgl': SimpleNamespace(),
        'pages': SimpleNamespace(Page=Page),
        'passport': SimpleNamespace(IS_SIMULATOR=False),
        'pyb': SimpleNamespace(SDCard=SDCard),
        'uerrno': SimpleNamespace(ENODEV=ENODEV, ENOENT=2),
        'utime': SimpleNamespace(ticks_ms=lambda: 100, ticks_diff=lambda a, b: a - b),
    }.items():
        monkeypatch.setitem(sys.modules, name, stub)

    UI = runpy.run_path(str(MODULES / 'ui' / 'ui.py'))['UI']
    common.ui = UI.__new__(UI)
    common.ui.active_screen = SimpleNamespace(card_nav=SimpleNamespace(active_card=state))
    state.slot = runpy.run_path(str(MODULES / 'files.py'))['CardSlot']
    state.slot.last_change = 0
    return state


def open_card(card):
    with card.slot() as slot:
        assert slot.active and card.mounted
    assert not card.mounted


def test_a_card_that_mounts_leaves_the_page(card):
    page = card.page
    page.done = True
    open_card(card)
    assert card.mounts == 1
    assert card.page is page


def test_a_mount_out_of_memory_takes_the_page_the_user_left(card):
    page = card.page
    page.done = True
    card.failures = 1
    open_card(card)
    assert card.mounts == 2
    assert card.page is not page and not card.page.done


def test_a_page_in_use_stays(card):
    page = card.page
    card.failures = 2
    with pytest.raises(MemoryError):
        open_card(card)
    assert card.page is page


def test_a_page_sliding_out_stays(card):
    # The slide takes it off the card itself, and it never ends if the page is gone.
    page = card.page
    page.done = True
    card.animating = True
    card.failures = 2
    with pytest.raises(MemoryError):
        open_card(card)
    assert card.page is page


def test_a_mount_that_never_fits_still_fails(card):
    card.page.done = True
    card.failures = 2
    with pytest.raises(MemoryError):
        open_card(card)
    assert card.mounts == 2
