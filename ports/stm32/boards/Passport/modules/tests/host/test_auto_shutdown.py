# SPDX-FileCopyrightText: Â© 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: auto-shutdown dims and shuts down on time, also when the timer wraps around."""

import asyncio
import runpy
import sys
import types
from pathlib import Path

import pytest

MODULES = Path(__file__).resolve().parents[2]
TICKS_PERIOD = 1 << 30


class Off(Exception):
    pass


def run(monkeypatch, start, timeout, interactions=(), max_seconds=3600):
    """Runs the task on a simulated clock from start. Returns the seconds at which it dimmed and shut down."""
    clock = types.SimpleNamespace(seconds=0)
    events = {'dim': None, 'off': None}

    def ticks_ms():
        return (start + clock.seconds * 1000) % TICKS_PERIOD

    def ticks_diff(end, begin):
        return (end - begin + TICKS_PERIOD // 2) % TICKS_PERIOD - TICKS_PERIOD // 2

    async def sleep_ms(ms):
        clock.seconds += ms // 1000
        if clock.seconds in interactions:
            common.last_interaction_time = ticks_ms()
        if clock.seconds > max_seconds:
            raise Off

    def set_brightness(value):
        if events['dim'] is None:
            events['dim'] = clock.seconds

    def shutdown():
        events['off'] = clock.seconds
        raise Off

    common = types.ModuleType('common')
    common.settings = types.SimpleNamespace(get=lambda key, default: timeout)
    common.display = types.SimpleNamespace(set_brightness=set_brightness)
    common.system = types.SimpleNamespace(shutdown=shutdown)
    stubs = {
        'common': common,
        'passport': types.SimpleNamespace(IS_SIMULATOR=False),
        'qalog': types.SimpleNamespace(log=lambda *args: None, flush=lambda: None),
        'uasyncio': types.SimpleNamespace(sleep_ms=sleep_ms),
        'utime': types.SimpleNamespace(ticks_ms=ticks_ms, ticks_diff=ticks_diff),
        'utils': types.SimpleNamespace(get_screen_brightness=None, has_seed=lambda: True),
    }
    for name, stub in stubs.items():
        monkeypatch.setitem(sys.modules, name, stub)
    task = runpy.run_path(str(MODULES / 'tasks/auto_shutdown_task.py'))['auto_shutdown_task']
    with pytest.raises(Off):
        asyncio.run(task())
    return events['dim'], events['off']


@pytest.mark.parametrize('start', [
    0,                          # just started
    TICKS_PERIOD - 60 * 1000,   # wraps while waiting
    TICKS_PERIOD - 300 * 1000,  # wraps as it shuts down
])
def test_dims_and_shuts_down_on_time(monkeypatch, start):
    assert run(monkeypatch, start, timeout=300) == (270, 300)


def test_an_interaction_before_the_wrap_restarts_the_wait(monkeypatch):
    assert run(monkeypatch, TICKS_PERIOD - 60 * 1000, timeout=300, interactions=[59]) == (329, 359)


def test_never_stays_on(monkeypatch):
    assert run(monkeypatch, TICKS_PERIOD - 60 * 1000, timeout=0) == (None, None)
