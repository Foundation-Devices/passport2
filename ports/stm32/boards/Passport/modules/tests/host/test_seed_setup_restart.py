# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: a restart during the first backup in setup doesn't let setup end before that backup."""

import asyncio
import runpy
import sys
import types
from pathlib import Path

import pytest


MODULES = Path(__file__).resolve().parents[2]
SEED_INTRO = 'Next, let\'s create or import a wallet seed.'
CONFIRM_NEW_SEED = 'Passport will create and back up a new 12-word seed phrase.'
NEW_SEED_DONE = 'New seed created and saved.'
SETUP_DONE = 'Passport configured successfully. You can now start using your device.'


class Restart(Exception):
    """Passport restarted: an entropy failure, or the battery ran out."""


class Passport:
    """What a restart keeps: the seed in the secure element and the settings in flash."""

    def __init__(self, monkeypatch, choice, restarts):
        self.monkeypatch = monkeypatch
        self.choice = choice
        self.restarts = restarts
        self.seeded = []
        self.settings = {'manual_setup': {'state': 'setup_seed', 'prev_states': []}}

    def boot(self):
        """Runs manual setup from its seed step, as after a restart, and returns what it showed."""
        shown = []
        passport = self

        class Page:
            def __init__(self, text=None, options=None, **kwargs):
                self.text = text
                self.options = options

            async def show(self):
                if self.options is None:
                    shown.append(self.text)
                    return True
                return next(option['value'] for option in self.options
                            if option['label'] in (passport.choice, '12 Words'))

        class BackupFlow:
            def __init__(self, initial_backup, left_micron=None):
                assert initial_backup

            async def run(self):
                if passport.restarts:
                    passport.restarts -= 1
                    raise Restart()
                shown.append('Backup')
                return True

        class ViewSeedWordsFlow:
            def __init__(self, initial, allow_skip):
                assert initial

            async def run(self):
                shown.append('Seed words')
                return True

        class RestoreSeedFlow:
            def __init__(self, full_backup):
                self.full_backup = full_backup

            async def run(self):
                passport.seeded.append(True)
                await BackupFlow(initial_backup=self.full_backup).run()
                return True

        async def spinner_task(text, task, args=None):
            if task == 'save_seed_task':
                passport.seeded.append(True)
                return (None,)
            return (bytes(16), None)

        def handle_fatal_error(error):
            raise error

        settings = self.settings
        common = types.ModuleType('common')
        common.settings = types.SimpleNamespace(
            get=settings.get, set=settings.__setitem__, remove=lambda key: settings.pop(key, None))
        common.ui = types.SimpleNamespace(set_statusbar=lambda **kwargs: None)
        flows = types.ModuleType('flows')

        stubs = {
            'lvgl': types.SimpleNamespace(LARGE_ICON_SEED=None, LARGE_ICON_INFO=None),
            'microns': types.SimpleNamespace(Back=None, Forward=None, Cancel=None),
            'animations.constants': types.SimpleNamespace(
                TRANSITION_DIR_REPLACE=0, TRANSITION_DIR_PUSH=1, TRANSITION_DIR_POP=2),
            'common': common,
            'public_constants': types.SimpleNamespace(SEED_LENGTHS=[12, 24]),
            'pages': types.SimpleNamespace(InfoPage=Page, SuccessPage=Page, ChooserPage=Page, ErrorPage=Page,
                                           QuestionPage=Page, YesNoChooserPage=Page),
            'tasks': types.SimpleNamespace(new_seed_task='new_seed_task', save_seed_task='save_seed_task'),
            'stash': types.SimpleNamespace(blank_object=lambda item: None),
            'utils': types.SimpleNamespace(
                handle_fatal_error=handle_fatal_error, has_seed=lambda: bool(self.seeded),
                has_secrets=lambda: bool(self.seeded), is_logged_in=lambda: True, spinner_task=spinner_task),
            'flows': flows,
        }
        for name, stub in stubs.items():
            self.monkeypatch.setitem(sys.modules, name, stub)

        flows.Flow = runpy.run_path(str(MODULES / 'flows/flow.py'))['Flow']
        for name in ('initial_seed_setup_flow', 'new_seed_flow'):
            for key, value in runpy.run_path(str(MODULES / 'flows/{}.py'.format(name))).items():
                if key.endswith('Flow') and key != 'Flow':
                    setattr(flows, key, value)
        flows.BackupFlow = BackupFlow
        flows.ViewSeedWordsFlow = ViewSeedWordsFlow
        flows.RestoreSeedFlow = RestoreSeedFlow
        flows.RestoreBackupFlow = type('RestoreBackupFlow', (), {})
        flows.AutoBackupFlow = flows.SetInitialPINFlow = flows.UpdateFirmwareFlow = flows.LoginFlow = None

        manual_setup = runpy.run_path(str(MODULES / 'flows/manual_setup_flow.py'))['ManualSetupFlow']()
        manual_setup.ensure_pin_set = lambda: True
        try:
            assert asyncio.run(manual_setup.run()) is True
        except Restart:
            shown.append('Restart')
        return shown


@pytest.mark.parametrize('choice,first_boot,second_boot', [
    ('Create New Seed', [SEED_INTRO, CONFIRM_NEW_SEED, 'Restart'],
     ['Backup', 'Seed words', NEW_SEED_DONE, SETUP_DONE]),
    ('Import Seed', [SEED_INTRO, 'Restart'], ['Backup', SETUP_DONE]),
])
def test_restart_during_first_backup_offers_it_again(monkeypatch, choice, first_boot, second_boot):
    passport = Passport(monkeypatch, choice, restarts=1)
    assert passport.boot() == first_boot
    assert passport.seeded
    assert passport.boot() == second_boot
    assert passport.settings == {}


@pytest.mark.parametrize('choice,steps', [
    ('Create New Seed', [SEED_INTRO, CONFIRM_NEW_SEED, 'Backup', 'Seed words', NEW_SEED_DONE, SETUP_DONE]),
    ('Import Seed', [SEED_INTRO, 'Backup', SETUP_DONE]),
])
def test_setup_without_a_restart_is_unchanged(monkeypatch, choice, steps):
    passport = Passport(monkeypatch, choice, restarts=0)
    assert passport.boot() == steps
    assert passport.settings == {}
