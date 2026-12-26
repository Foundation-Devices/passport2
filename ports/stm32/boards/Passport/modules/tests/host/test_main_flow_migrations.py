# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: every start migrates settings from before 2.3.0, and writes them only
when something changed, since each save rewrites both copies in flash."""

import asyncio
import runpy
import sys
import types
from pathlib import Path

import pytest


MODULES = Path(__file__).resolve().parents[2]
XFP = 0x0A5DC573


class Settings:
    def __init__(self, values, fail_save=False):
        self.values = values
        self.writes = []
        self.saves = 0
        self.fail_save = fail_save

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value
        self.writes.append(key)

    def remove(self, key):
        self.values.pop(key, None)
        self.writes.append(key)

    def save(self):
        if self.fail_save:
            raise OSError('flash')
        self.saves += 1


def start(monkeypatch, settings):
    monkeypatch.syspath_prepend(MODULES)

    class Flow:
        def __init__(self, initial_state, name):
            pass

        async def wait_to_die(self):
            pass

    class Done:
        def __init__(self, **kwargs):
            pass

        async def run(self):
            return True

    ui = types.SimpleNamespace(update_cards=lambda is_init: None, start_card_task=lambda card_idx: None,
                               active_card_idx=0)
    stubs = {
        'common': types.SimpleNamespace(settings=settings, ui=ui),
        'utils': types.SimpleNamespace(
            start_task=lambda coroutine: coroutine.close(), is_logged_in=lambda: True, has_seed=lambda: True,
            xfp2str=lambda xfp: '{:08X}'.format(xfp), get_accounts=lambda: settings.get('accounts', [])),
        'flows': types.SimpleNamespace(Flow=Flow, SelectSetupModeFlow=Done, LoginFlow=Done,
                                       InitialSeedSetupFlow=Done),
        'extensions': types.SimpleNamespace(),
        'extensions.extensions': types.SimpleNamespace(supported_extensions=[{'name': 'casa'}, {'name': 'postmix'}]),
    }
    for name, stub in stubs.items():
        monkeypatch.setitem(sys.modules, name, stub)

    flow = runpy.run_path(str(MODULES / 'flows/main_flow.py'))['MainFlow']()
    asyncio.run(flow.start())


def test_migrated_settings_are_not_written_again(monkeypatch):
    settings = Settings({
        'xfp': XFP,
        'next_addrs': {'0.0A5DC573.84_0': 3},
        'accounts': [{'name': 'Primary', 'acct_num': 0, 'xfp': XFP}],
        'ext.casa.enabled.0A5DC573': True,
    })
    start(monkeypatch, settings)

    assert settings.writes == []
    assert settings.saves == 0


def test_old_settings_are_migrated_and_saved_once(monkeypatch):
    settings = Settings({
        'xfp': XFP,
        'next_addrs': {'84_0': 3, '49_0': 1, '0.0A5DC573.44_0': 2},
        'accounts': [{'name': 'Primary', 'acct_num': 0}, {'name': 'Savings', 'acct_num': 1, 'xfp': XFP}],
        'ext.casa.enabled': True,
    })
    start(monkeypatch, settings)

    assert settings.values['next_addrs'] == {'0.0A5DC573.84_0': 3, '0.0A5DC573.49_0': 1, '0.0A5DC573.44_0': 2}
    assert [account['xfp'] for account in settings.values['accounts']] == [XFP, XFP]
    assert 'ext.casa.enabled' not in settings.values
    assert settings.values['ext.casa.enabled.0A5DC573'] is True
    assert settings.saves == 1


@pytest.mark.parametrize('values', [
    {'next_addrs': {'84_0': 3}},
    {'accounts': [{'name': 'Primary', 'acct_num': 0}]},
    {'ext.postmix.enabled': True},
])
def test_each_migration_alone_saves(monkeypatch, values):
    settings = Settings(dict(values, xfp=XFP))
    start(monkeypatch, settings)

    assert settings.saves == 1


def test_a_failed_save_does_not_stop_the_start(monkeypatch):
    settings = Settings({'xfp': XFP, 'next_addrs': {'84_0': 3}}, fail_save=True)
    start(monkeypatch, settings)

    assert settings.values['next_addrs'] == {'0.0A5DC573.84_0': 3}
