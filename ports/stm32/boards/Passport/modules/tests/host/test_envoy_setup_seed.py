# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: Envoy setup goes on to connect Envoy after a new or imported seed, not after a restored backup."""

import asyncio
import runpy
import sys
import types
from pathlib import Path

import pytest


MODULES = Path(__file__).resolve().parents[2]
SEED_INTRO = 'Next, let\'s create or import a wallet seed.'
CONNECT_INTRO = 'Now, let\'s connect Passport with Envoy.'
SETUP_DONE = 'Passport configured successfully. You can now start using your device.'


def run_seed_setup(monkeypatch, choice):
    """Runs Envoy setup from its seed step, picking `choice` in the seed menu, and returns what it showed."""
    shown = []
    seeded = []

    class Page:
        def __init__(self, text=None, options=None, **kwargs):
            self.text = text
            self.options = options

        async def show(self):
            if self.options is None:
                shown.append(self.text)
                return True
            return next(option['value'] for option in self.options if option['label'] == choice)

    class SeedFlow:
        def __init__(self, full_backup):
            pass

        async def run(self):
            shown.append(type(self).__name__)
            seeded.append(True)
            return True

    class ConnectWalletFlow:
        def __init__(self, sw_wallet, statusbar):
            self.sw_wallet = sw_wallet

        async def run(self):
            shown.append('Connect ' + self.sw_wallet)
            return True

    def handle_fatal_error(error):
        raise error

    common = types.ModuleType('common')
    common.settings = types.SimpleNamespace(
        get=lambda key, default=None: default, set=lambda key, value: None, remove=lambda key: None)
    common.ui = types.SimpleNamespace(set_statusbar=lambda **kwargs: None, set_active_account=lambda entry: None)
    flows = types.ModuleType('flows')

    stubs = {
        'lvgl': types.SimpleNamespace(LARGE_ICON_SEED=None),
        'microns': types.SimpleNamespace(Back=None, Forward=None),
        'animations.constants': types.SimpleNamespace(
            TRANSITION_DIR_REPLACE=0, TRANSITION_DIR_PUSH=1, TRANSITION_DIR_POP=2),
        'common': common,
        'constants': types.SimpleNamespace(DEFAULT_ACCOUNT_ENTRY={'name': 'Primary', 'acct_num': 0}),
        'pages': types.SimpleNamespace(InfoPage=Page, SuccessPage=Page, ChooserPage=Page),
        'utils': types.SimpleNamespace(
            handle_fatal_error=handle_fatal_error, has_seed=lambda: bool(seeded), is_logged_in=lambda: True),
        'flows': flows,
    }
    for name, stub in stubs.items():
        monkeypatch.setitem(sys.modules, name, stub)

    flows.Flow = runpy.run_path(str(MODULES / 'flows/flow.py'))['Flow']
    flows.InitialSeedSetupFlow = runpy.run_path(
        str(MODULES / 'flows/initial_seed_setup_flow.py'))['InitialSeedSetupFlow']
    flows.ConnectWalletFlow = ConnectWalletFlow
    flows.SetInitialPINFlow = flows.UpdateFirmwareFlow = flows.LoginFlow = None
    for name in ('NewSeedFlow', 'RestoreSeedFlow', 'RestoreBackupFlow'):
        setattr(flows, name, type(name, (SeedFlow,), {}))

    envoy_setup = runpy.run_path(str(MODULES / 'flows/envoy_setup_flow.py'))['EnvoySetupFlow']()
    envoy_setup.ensure_pin_set = lambda: True
    envoy_setup.state = envoy_setup.setup_seed

    assert asyncio.run(envoy_setup.run()) is True
    return shown


@pytest.mark.parametrize('choice,steps', [
    ('Create New Seed', ['NewSeedFlow', CONNECT_INTRO, 'Connect Envoy', SETUP_DONE]),
    ('Import Seed', ['RestoreSeedFlow', CONNECT_INTRO, 'Connect Envoy', SETUP_DONE]),
    ('Restore Backup', ['RestoreBackupFlow', SETUP_DONE]),
])
def test_envoy_is_connected_unless_a_backup_was_restored(monkeypatch, choice, steps):
    assert run_seed_setup(monkeypatch, choice) == [SEED_INTRO] + steps
