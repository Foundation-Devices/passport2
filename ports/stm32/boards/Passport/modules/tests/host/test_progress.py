# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# How often long work redraws the screen through progress.refresh(): as often as LVGL does
# while Passport is idle, so a loading circle turns the same whatever it waits for.

import asyncio
import builtins
import os
import sys
import types

import pytest


MODULES = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
if MODULES not in sys.path:
    sys.path.insert(0, MODULES)

if not hasattr(builtins, 'const'):
    builtins.const = lambda value: value

LVGL_PERIOD_MS = 30


@pytest.fixture
def screen(monkeypatch):
    # A clock, and a screen that LVGL redraws when it's asked to and 30 ms have passed.
    screen = types.SimpleNamespace(now=0, redraws=[0])

    def draw():
        if screen.now - screen.redraws[-1] >= LVGL_PERIOD_MS:
            screen.redraws.append(screen.now)

    monkeypatch.setitem(sys.modules, 'utime', types.SimpleNamespace(
        ticks_ms=lambda: screen.now, ticks_diff=lambda end, begin: end - begin))
    lvgl_task = types.SimpleNamespace(draw=draw)
    monkeypatch.setitem(sys.modules, 'tasks', types.SimpleNamespace(lvgl_task=lvgl_task))
    monkeypatch.setitem(sys.modules, 'tasks.lvgl_task', lvgl_task)
    return screen


def gaps(times):
    return {later - earlier for earlier, later in zip(times, times[1:])}


def work(screen, page, step_ms, until_ms):
    import progress
    progress.begin(page)
    try:
        while screen.now < until_ms:
            screen.now += step_ms
            progress.refresh()
    finally:
        progress.end()


@pytest.mark.parametrize('step_ms', (1, 2, 5, 10))
def test_a_spinner_is_redrawn_every_30_ms(screen, step_ms):
    work(screen, None, step_ms, 6000)
    assert gaps(screen.redraws) == {LVGL_PERIOD_MS}


def test_a_progress_page_is_redrawn_every_30_ms_before_and_after_its_percentage_shows(screen):
    shown = []
    page = types.SimpleNamespace(set_progress=lambda percent: shown.append((screen.now, percent)))
    work(screen, page, 10, 6000)
    assert gaps(screen.redraws) == {LVGL_PERIOD_MS}
    # The page keeps its spinner for the first 3 seconds.
    assert shown == [(3000, 0)]


class Flash:
    # Erasing takes the chip 90 ms, and asking whether it's done takes 1 ms.
    def __init__(self, screen):
        self.screen = screen
        self.busy_until = 0
        self.erased = []

    def is_busy(self):
        self.screen.now += 1
        return self.screen.now < self.busy_until

    def sector_erase(self, address):
        assert self.screen.now >= self.busy_until, 'still busy'
        self.erased.append(address)
        self.busy_until = self.screen.now + 90


def test_a_settings_save_redraws_while_flash_is_erased(screen, monkeypatch):
    # Saving a multisig wallet, an account or a name ends here.
    import progress
    flash = Flash(screen)
    monkeypatch.setitem(sys.modules, 'common', types.SimpleNamespace(sf=flash))
    for name in ('trezorcrypto', 'ujson', 'ustruct'):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    monkeypatch.setitem(sys.modules, 'uasyncio', types.SimpleNamespace(sleep_ms=None))
    monkeypatch.setitem(sys.modules, 'utils', types.SimpleNamespace(to_str=str, call_later_ms=None))
    monkeypatch.setitem(sys.modules, 'passport', types.SimpleNamespace(mem=None))
    monkeypatch.setitem(sys.modules, 'constants', types.SimpleNamespace(SPI_FLASH_SECTOR_SIZE=4096))
    monkeypatch.setitem(sys.modules, 'public_constants', types.SimpleNamespace(DEVICE_SETTINGS=()))
    for name in ('sffile', 'ext_settings'):
        monkeypatch.delitem(sys.modules, name, raising=False)
    from ext_settings import ExtSettings
    settings = types.SimpleNamespace(slot_size=8192)

    progress.begin()
    try:
        ExtSettings.erase_cache_entry(settings, 0)
    finally:
        progress.end()
    for name in ('sffile', 'ext_settings'):
        sys.modules.pop(name, None)

    assert flash.erased == [0, 4096]
    assert screen.now >= 180
    assert gaps(screen.redraws) == {LVGL_PERIOD_MS}


def test_creating_a_file_system_redraws_between_blocks(screen, monkeypatch):
    import progress
    written = []

    class Card:
        def writeblocks(self, block_num, buf):
            screen.now += 2
            written.append(block_num)
            return True

        def readblocks(self, block_num, buf):
            return True

        def ioctl(self, op, arg):
            return 0

        def power(self, on):
            pass

    def mkfs(card):
        assert card.readblocks(0, None) and card.ioctl(4, 0) == 0
        for block_num in range(500):
            assert card.writeblocks(block_num, None)

    monkeypatch.setitem(sys.modules, 'pyb', types.SimpleNamespace(SDCard=Card))
    monkeypatch.setitem(sys.modules, 'files', types.SimpleNamespace(inserted_card_id=lambda: b'card'))
    monkeypatch.setattr(os, 'VfsFat', types.SimpleNamespace(mkfs=mkfs), raising=False)
    path = os.path.join(MODULES, 'tasks', 'make_microsd_file_system_task.py')
    task = {}
    with open(path, encoding='utf-8') as f:
        exec(compile(f.read(), path, 'exec'), task)

    results = []

    async def on_done(error):
        results.append(error)

    progress.begin()
    try:
        asyncio.run(task['make_microsd_file_system_task'](on_done, b'card'))
    finally:
        progress.end()

    assert results == [None]
    assert written == list(range(500))
    assert gaps(screen.redraws) == {LVGL_PERIOD_MS}
