# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: an exception out of LVGL's timer handler restarts Passport."""

import io
import runpy
import sys
import types
from pathlib import Path

import pytest


MODULES = Path(__file__).resolve().parents[2]


@pytest.fixture
def lvgl_task(monkeypatch):
    resets = []

    class System:
        def reset(self):
            resets.append(True)

    lvgl = types.ModuleType('lvgl')
    lvgl.timer_handler = lambda: None
    passport = types.ModuleType('passport')
    passport.IS_SIMULATOR = False
    passport.System = System
    stubs = {
        'lvgl': lvgl,
        'passport': passport,
        'uasyncio': types.SimpleNamespace(sleep_ms=None),
        'utime': types.SimpleNamespace(ticks_ms=lambda: 0, ticks_us=lambda: 0,
                                       ticks_diff=lambda end, start: end - start),
        'uio': types.SimpleNamespace(StringIO=io.StringIO),
        'qalog': types.SimpleNamespace(add_time=lambda ms: None, log=lambda *args: None, flush=lambda: None,
                                       card_depth=0),
    }
    for name, stub in stubs.items():
        monkeypatch.setitem(sys.modules, name, stub)
    monkeypatch.setattr(sys, 'print_exception', lambda e: None, raising=False)

    draw = runpy.run_path(str(MODULES / 'tasks/lvgl_task.py'))['draw']
    return lvgl, draw, resets


def test_timers_run_without_a_restart(lvgl_task):
    lvgl, draw, resets = lvgl_task
    ran = []
    lvgl.timer_handler = lambda: ran.append(True)
    draw()
    assert ran == [True] and resets == []


@pytest.mark.parametrize('error', [MemoryError, ValueError])
def test_an_exception_out_of_the_timer_handler_restarts(lvgl_task, error):
    # The exception leaves LVGL marked as running its timers, so it would never draw
    # or read the keys again.
    lvgl, draw, resets = lvgl_task

    def timer_handler():
        raise error()

    lvgl.timer_handler = timer_handler
    draw()
    assert resets == [True]
