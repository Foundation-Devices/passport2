# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: Erase Passport removes all wallet data and keeps the device's own settings."""

import asyncio
import re
import runpy
import sys
import types
from pathlib import Path

import pytest


MODULES = Path(__file__).resolve().parents[2]
SE_SECRET_LEN = 72
SAVED_FLOW_KEYS = ['manual_setup', 'setup_flow', 'envoy_setup']

# What a previous owner's wallet leaves in the settings.
WALLET_SETTINGS = {
    'xfp': 0x0A5DC573,
    'xpub': 'xpub...',
    'words': True,
    'accounts': [{'name': 'Primary', 'acct_num': 0}],
    'multisig': [['Stress 2of3', 2, [], {}]],
    'multisig_policy': 1,
    'wallet_policies': [{'name': 'Liana', 'descriptor': 'wsh(...)'}],
    'backup_quiz': True,
    'enable_passphrase': True,
    'ext.casa.enabled.73c5da0a': True,
    'next_addrs': {'0': 5},
    'derived_keys': [{'name': 'qa12'}],
    'device_name': 'Vault',
    'backup_privacy': True,
    'setup_flow': {'state': 1},
}

# What Erase keeps: the device's own settings, which outlive the seed.
DEVICE_SETTINGS = {
    'chain': 'BTC',
    'terms_ok': True,
    'validated_ok': True,
    'screen_brightness': 80,
    'shutdown_timeout': 300,
    'security_words': True,
    'units': 1,
}

# The flash cache: a hash and an amount for each input or change output of a signed transaction.
SAVED_AMOUNTS = {'ovc': ['hash and amount']}


class Settings:
    def __init__(self, values):
        self.current = dict(values)
        # Every copy in flash, the one a restart would load last.
        self.flash = [dict(values), dict(values)]
        self.failing = []

    def remove(self, key):
        self.current.pop(key, None)

    def remove_regex(self, pattern):
        for key in [k for k in self.current if re.search(pattern, k)]:
            del self.current[key]

    def clear(self):
        self.current = {}

    def save(self):
        self.fail_once('save')
        self.flash.append(dict(self.current))

    def erase_old_copies(self):
        self.fail_once('erase_old_copies')
        self.flash = self.flash[-1:]

    def fail_once(self, name):
        if name in self.failing:
            self.failing.remove(name)
            raise OSError('flash')


def erase(monkeypatch, settings, full_reset, flash_cache=None):
    flash_cache = flash_cache or Settings(SAVED_AMOUNTS)
    pa = types.SimpleNamespace(secrets=[], flash_at_change=None, amounts_at_change=None)

    def clear_amounts():
        flash_cache.remove('ovc')
        flash_cache.save()

    def change(new_secret):
        pa.flash_at_change = list(settings.flash)
        pa.amounts_at_change = list(flash_cache.flash)
        pa.secrets.append(new_secret)

    pa.change = change

    async def sleep_ms(ms):
        pass

    stubs = {
        'common': types.SimpleNamespace(flash_cache=flash_cache, pa=pa, settings=settings),
        'flows': types.SimpleNamespace(saved_flow_keys=SAVED_FLOW_KEYS),
        'history': types.SimpleNamespace(OutptValueCache=types.SimpleNamespace(clear=clear_amounts)),
        'pincodes': types.SimpleNamespace(SE_SECRET_LEN=SE_SECRET_LEN),
        'uasyncio': types.SimpleNamespace(sleep_ms=sleep_ms),
    }
    for name, stub in stubs.items():
        monkeypatch.setitem(sys.modules, name, stub)

    task = runpy.run_path(str(MODULES / 'tasks/erase_passport_task.py'))['erase_passport_task']
    results = []

    async def on_done(error):
        results.append(error)

    asyncio.run(task(on_done, full_reset))
    return pa, results


def test_erase_removes_every_wallet_setting(monkeypatch):
    settings = Settings({**WALLET_SETTINGS, **DEVICE_SETTINGS})

    pa, results = erase(monkeypatch, settings, full_reset=False)

    assert settings.current == DEVICE_SETTINGS
    assert settings.flash == [DEVICE_SETTINGS]
    assert pa.secrets == [bytes(SE_SECRET_LEN)]
    assert results == [None]


@pytest.mark.parametrize('full_reset, kept', [(False, DEVICE_SETTINGS), (True, {})])
def test_wallet_data_is_erased_before_the_seed(monkeypatch, full_reset, kept):
    # Power lost right after the seed is erased must not leave the old wallet's settings or
    # input amounts in flash, not even in an older copy.
    settings = Settings({**WALLET_SETTINGS, **DEVICE_SETTINGS})

    pa, results = erase(monkeypatch, settings, full_reset)

    assert pa.flash_at_change == [kept]
    assert pa.amounts_at_change == [{}]
    assert results == [None]


@pytest.mark.parametrize('failing', ['save', 'erase_old_copies'])
@pytest.mark.parametrize('store', ['settings', 'flash_cache'])
def test_seed_is_erased_when_its_data_fails_first(monkeypatch, store, failing):
    settings = Settings({**WALLET_SETTINGS, **DEVICE_SETTINGS})
    flash_cache = Settings(SAVED_AMOUNTS)
    {'settings': settings, 'flash_cache': flash_cache}[store].failing = [failing]

    pa, results = erase(monkeypatch, settings, full_reset=False, flash_cache=flash_cache)

    assert pa.secrets == [bytes(SE_SECRET_LEN)]
    assert settings.flash == [DEVICE_SETTINGS]
    assert flash_cache.flash == [{}]
    assert results == [None]
