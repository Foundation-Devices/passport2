# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: Erase Passport removes every wallet setting and keeps the device's own."""

import asyncio
import re
import runpy
import sys
import types
from pathlib import Path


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


class Settings:
    def __init__(self, values):
        self.current = dict(values)
        self.saved = False

    def remove(self, key):
        self.current.pop(key, None)

    def remove_regex(self, pattern):
        for key in [k for k in self.current if re.search(pattern, k)]:
            del self.current[key]

    def clear(self):
        self.current = {}

    def save(self):
        self.saved = True


def erase(monkeypatch, settings, full_reset):
    pa = types.SimpleNamespace(secrets=[])
    pa.change = lambda new_secret: pa.secrets.append(new_secret)

    async def sleep_ms(ms):
        pass

    stubs = {
        'common': types.SimpleNamespace(pa=pa, settings=settings),
        'flows': types.SimpleNamespace(saved_flow_keys=SAVED_FLOW_KEYS),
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
    assert settings.saved
    assert pa.secrets == [bytes(SE_SECRET_LEN)]
    assert results == [None]
