# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: Erase Passport removes all wallet data and the Developer PubKey, and keeps the device's own
settings."""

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


class System:
    """Holds the Developer PubKey. It's all zeros when there is none."""

    def __init__(self, pubkey=bytes(64), user_firmware=False, readable=True, writable=True):
        self.pubkey = bytes(pubkey)
        self.user_firmware = user_firmware
        self.readable = readable
        self.writable = writable
        self.writes = 0

    def is_user_firmware_installed(self):
        return self.user_firmware

    def set_user_firmware_pubkey(self, pubkey):
        self.writes += 1
        if self.writable:
            self.pubkey = bytes(pubkey)
        return self.writable


def erase(monkeypatch, settings, full_reset, system=None, flash_cache=None):
    system = system or System()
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
        'common': types.SimpleNamespace(flash_cache=flash_cache, pa=pa, settings=settings, system=system),
        'flows': types.SimpleNamespace(saved_flow_keys=SAVED_FLOW_KEYS),
        'history': types.SimpleNamespace(OutptValueCache=types.SimpleNamespace(clear=clear_amounts)),
        'pincodes': types.SimpleNamespace(SE_SECRET_LEN=SE_SECRET_LEN),
        'uasyncio': types.SimpleNamespace(sleep_ms=sleep_ms),
        'utils': types.SimpleNamespace(
            clear_cached_pubkey=lambda: None, is_all_zero=lambda data: not any(data),
            read_user_firmware_pubkey=lambda: (system.readable, system.pubkey if system.readable else bytes(64))),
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


DEV_PUBKEY = bytes(range(64))
STILL_INSTALLED = 'Seed and wallet settings erased. The Developer PubKey is still installed.'


@pytest.mark.parametrize('full_reset', [False, True])
@pytest.mark.parametrize('system, pubkey, writes, error', [
    ({'pubkey': DEV_PUBKEY}, bytes(64), 1, None),
    ({}, bytes(64), 0, None),
    # A key that can't be read may still be there.
    ({'pubkey': DEV_PUBKEY, 'readable': False}, bytes(64), 1, None),
    # The bootloader needs the key to start custom firmware.
    ({'pubkey': DEV_PUBKEY, 'user_firmware': True}, DEV_PUBKEY, 0, None),
    ({'pubkey': DEV_PUBKEY, 'writable': False}, DEV_PUBKEY, 1, STILL_INSTALLED),
])
def test_erase_removes_the_developer_pubkey(monkeypatch, full_reset, system, pubkey, writes, error):
    settings = Settings({**WALLET_SETTINGS, **DEVICE_SETTINGS})
    system = System(**system)

    pa, results = erase(monkeypatch, settings, full_reset, system)

    assert system.pubkey == pubkey and system.writes == writes
    # The seed and settings are erased whatever happens to the key.
    assert pa.secrets == [bytes(SE_SECRET_LEN)]
    assert settings.current == ({} if full_reset else DEVICE_SETTINGS)
    assert results == [error]


@pytest.mark.parametrize('user_firmware, answers, erased', [
    (False, [True, True], True),
    (True, [True, True, True], True),
    (True, [False], False),
])
def test_custom_firmware_is_mentioned_before_the_erase(monkeypatch, user_firmware, answers, erased):
    flow, shown = erase_flow(monkeypatch, System(DEV_PUBKEY, user_firmware), answers)

    asyncio.run(flow.confirm_erase())

    assert not answers
    assert shown[0].startswith('Custom firmware is installed') is user_firmware
    assert (flow.next_state == flow.do_erase) is erased
    if not erased:
        assert flow.result is False


def test_retry_erases_again_when_the_developer_pubkey_stays(monkeypatch):
    errors = [STILL_INSTALLED, None]
    calls = []
    resets = []

    async def spinner_task(text, task, args):
        calls.append((task, args))
        return (errors.pop(0),)

    # Retry, then the success page.
    flow, shown = erase_flow(monkeypatch, System(DEV_PUBKEY), [True, True], spinner_task, resets)

    asyncio.run(flow.do_erase())
    # The flow stays in this state, so it runs again.
    assert shown == [STILL_INSTALLED]
    assert flow.next_state is None and not hasattr(flow, 'result') and not resets

    asyncio.run(flow.do_erase())
    assert shown == [STILL_INSTALLED, 'Erase Complete.\n\nRestarting...']
    assert calls == [('erase', [False])] * 2 and resets == [True]


def erase_flow(monkeypatch, system, answers, spinner_task=None, resets=None):
    # Returns the flow and the list of texts it shows. Each page gives the next answer.
    shown = []

    class Page:
        def __init__(self, text, **kwargs):
            self.text = text

        async def show(self):
            shown.append(self.text)
            return answers.pop(0)

    class Flow:
        def __init__(self, initial_state=None, name=None):
            self.next_state = None

        def goto(self, state):
            self.next_state = state

        def set_result(self, result):
            self.result = result

    stubs = {
        'common': types.SimpleNamespace(system=system),
        'flows': types.SimpleNamespace(Flow=Flow),
        'lvgl': types.SimpleNamespace(timer_create=lambda *args: types.SimpleNamespace(_del=lambda: None)),
        'machine': types.SimpleNamespace(reset=lambda: resets.append(True)),
        'microns': types.SimpleNamespace(Shutdown=None, Retry=None),
        'pages': types.SimpleNamespace(SuccessPage=Page, QuestionPage=Page, LongQuestionPage=Page, ErrorPage=Page,
                                       ShutdownPage=Page),
        'passport': types.SimpleNamespace(IS_COLOR=True),
        'tasks': types.SimpleNamespace(erase_passport_task='erase'),
        'utils': types.SimpleNamespace(spinner_task=spinner_task),
    }
    for name, stub in stubs.items():
        monkeypatch.setitem(sys.modules, name, stub)
    return runpy.run_path(str(MODULES / 'flows/erase_passport_flow.py'))['ErasePassportFlow'](), shown
