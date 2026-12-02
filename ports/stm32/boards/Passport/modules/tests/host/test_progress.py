# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# How often long work draws the screen through progress.refresh(): often enough for a
# spinner to turn smoothly, and less often once a percentage is all that moves.

import builtins
import os
import sys
import types


MODULES = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
if MODULES not in sys.path:
    sys.path.insert(0, MODULES)

if not hasattr(builtins, 'const'):
    builtins.const = lambda value: value


def draw_times(monkeypatch, page, until_ms):
    # When refresh() draws, for work that calls it every 10 ms until until_ms.
    clock = types.SimpleNamespace(now=0)
    draws = []
    monkeypatch.setitem(sys.modules, 'utime', types.SimpleNamespace(
        ticks_ms=lambda: clock.now, ticks_diff=lambda end, begin: end - begin))
    lvgl_task = types.SimpleNamespace(draw=lambda: draws.append(clock.now))
    monkeypatch.setitem(sys.modules, 'tasks', types.SimpleNamespace(lvgl_task=lvgl_task))
    monkeypatch.setitem(sys.modules, 'tasks.lvgl_task', lvgl_task)
    import progress
    progress.begin(page)
    try:
        while clock.now < until_ms:
            clock.now += 10
            progress.refresh()
    finally:
        progress.end()
    return draws


def gaps(times):
    return {later - earlier for earlier, later in zip(times, times[1:])}


def test_spinner_draws_every_40_ms(monkeypatch):
    # spinner_task() without a progress page.
    assert gaps(draw_times(monkeypatch, None, 6000)) == {40}


def test_progress_page_draws_every_100_ms_once_its_percentage_shows(monkeypatch):
    shown = []
    draws = draw_times(monkeypatch, types.SimpleNamespace(set_progress=shown.append), 6000)
    # The page keeps its spinner for the first 3 seconds.
    assert gaps([at for at in draws if at < 3000]) == {40}
    assert gaps([at for at in draws if at > 3000]) == {100}
    assert shown == [0]
