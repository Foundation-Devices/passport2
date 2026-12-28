# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests for the order of main.py's start-up steps, with every module it uses mocked."""

import runpy
import sys
from pathlib import Path
from unittest import mock

import pytest


MODULES = Path(__file__).resolve().parents[2]
MOCKED = ('common', 'constants', 'display', 'ext_settings', 'files', 'foundation', 'history', 'keypad',
          'keypad_manager', 'passport', 'pincodes', 'schema_evolution', 'screens', 'tasks', 'trezorcrypto',
          'uasyncio', 'ui', 'ui.ui', 'urandom', 'utils')


@pytest.fixture
def start(monkeypatch):
    monkeypatch.setattr(sys, 'path', list(sys.path))
    modules = {name: mock.MagicMock() for name in MOCKED}
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)

    steps = []

    def step(name):
        steps.append(name)
        return mock.DEFAULT

    modules['ext_settings'].ExtSettings.side_effect = lambda **kwargs: mock.MagicMock(
        load=lambda: step(kwargs['name']))
    modules['history'].load.side_effect = lambda: step('history')
    modules['display'].Display.side_effect = lambda: step('display')
    modules['uasyncio'].get_event_loop.return_value.run_forever.side_effect = lambda: step('running')

    def run():
        runpy.run_path(str(MODULES / 'main.py'))
        return steps

    return modules, run


def test_history_storage_is_made_before_the_ui(start):
    # Made after its saved copy is read, and before anything else takes memory for good.
    _, run = start
    assert run() == ['user_settings', 'flash_cache', 'history', 'display', 'running']


@pytest.mark.parametrize('error', [MemoryError('memory allocation failed'), ValueError('corrupt')])
def test_passport_starts_when_the_history_cannot_load(start, error):
    modules, run = start
    modules['history'].load.side_effect = error
    assert run() == ['user_settings', 'flash_cache', 'display', 'running']
