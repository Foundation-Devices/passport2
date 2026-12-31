# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Loading a temporary seed from a microSD backup: every way out without a seed leaves
# temporary mode, Retry after a wrong code goes straight back to the code entry, a wallet
# policy in the backup gets the same warning as in a restore, and the code page's memory is
# free before the import that follows it.

import asyncio
import importlib.util
import os
import sys
import types

import pytest


MODULES_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
sys.path.insert(1, MODULES_DIR)

from errors import Error


BACKUP = ('backup.7z', '/sd/backups/backup.7z', False)
DIGITS = [1] * 20
CODE_LINE = 'Enter the backup code from the Passport that created this backup.'
SAME_SEED = 'This is the same seed as your main wallet'
OUT_OF_MEMORY = 'Not enough memory to restore this backup. Restart Passport and try again.'
APPLIED = ('Temporary seed applied.\n\n'
           'Back up any changes before clearing the temporary seed or restarting.')
shown = []
results = {}
# When the code page's memory was freed, and what was imported after it.
memory_events = []


class Flow:
    def __init__(self, initial_state=None, name='Flow'):
        self.state = initial_state
        self.prev_states = []
        self.statusbar = None
        self.result = None
        self.done = False

    def goto(self, state):
        self.prev_states.append(self.state)
        self.state = state

    def back(self):
        if not self.prev_states:
            return False
        self.state = self.prev_states.pop()
        return True

    def set_result(self, result, forget_state=True):
        self.result = result
        self.done = True

    async def run(self):
        while not self.done:
            await self.state()
        return self.result


class Scripted:
    # Records what was shown and answers with the next scripted result for its type.
    def __init__(self, *args, **kwargs):
        self.text = kwargs.get('text', args[0] if args else None)

    async def show(self):
        name = type(self).__name__
        shown.append((name, self.text))
        return results[name].pop(0)

    run = show


PAGE_NAMES = ('BackupCodePage', 'ChooserPage', 'ErrorPage', 'InfoPage', 'InsertMicroSDPage',
              'LongSuccessPage', 'LongTextPage', 'PredictiveTextInputPage', 'QuestionPage',
              'RecoveryModeChooserPage', 'SuccessPage', 'YesNoChooserPage')
pages_module = types.ModuleType('pages')
for page_name in PAGE_NAMES:
    setattr(pages_module, page_name, type(page_name, (Scripted,), {}))
pages_module.Page = type('Page', (), {})
FilePickerFlow = type('FilePickerFlow', (Scripted,), {})


class RecoveryMode:
    BACKUP_CODE_20_DIGITS = 0
    BACKUP_PASSWORD_6_WORDS = 1


class Settings:
    def __init__(self, same_seed):
        self.temporary_mode = True
        self.current = {'xfp': 1}
        self.xfp = 1 if same_seed else 2

    def get(self, key, default=None):
        return self.xfp if key == 'xfp' else default

    def exit_temporary_mode(self):
        self.temporary_mode = False


class CardMissingError(Exception):
    pass


class RestoreTasks(types.ModuleType):
    # tasks.restore_backup_task, as the flow imports it.
    applied_task = object()

    def __init__(self, import_error):
        super().__init__('tasks.restore_backup_task')
        self.import_error = import_error

    def __getattr__(self, name):
        if name not in ('restore_backup_task', 'apply_temporary_seed_from_backup_task'):
            raise AttributeError(name)
        memory_events.append('import')
        if self.import_error is not None:
            raise self.import_error
        return self.applied_task


def load(monkeypatch, same_seed=False, card_in=True, policies=(), color=True, import_error=None):
    shown.clear()
    results.clear()
    memory_events.clear()
    settings = Settings(same_seed)
    spinner_calls = []

    common = types.ModuleType('common')
    common.settings = settings
    common.ui = types.SimpleNamespace(set_page=lambda page: memory_events.append(type(page).__name__))

    tasks = types.ModuleType('tasks')
    tasks.save_seed_task = tasks.get_backup_code_task = object()
    restore_tasks = RestoreTasks(import_error)

    async def spinner_task(text, task, args=()):
        spinner_calls.append((text, task, args))
        return (results['spinner'].pop(0),)

    def get_backup_picker_path():
        if not card_in:
            raise CardMissingError()
        return '/sd/backups'

    def bind(instance, func):
        async def method():
            return await func(instance)
        setattr(instance, func.__name__, method)

    async def show_card_missing(flow):
        # As utils.show_card_missing does.
        if await pages_module.InsertMicroSDPage().show():
            flow.back()
        else:
            flow.set_result(False if flow.return_bool else None)

    utils = types.ModuleType('utils')
    utils.spinner_task = spinner_task
    utils.insufficient_randomness = lambda words: False
    utils.get_backup_code_as_password = lambda digits: ''.join(str(digit) for digit in digits)
    utils.get_backup_picker_path = get_backup_picker_path
    utils.bind = bind
    utils.show_card_missing = show_card_missing
    utils.start_task = None
    utils.InputMode = types.SimpleNamespace(NUMERIC=2)

    constants = types.ModuleType('constants')
    constants.TOTAL_BACKUP_CODE_DIGITS = 20
    constants.NUM_BACKUP_PASSWORD_WORDS = 6
    public_constants = types.ModuleType('public_constants')
    public_constants.SEED_LENGTHS = [12, 24]
    qr_type = types.ModuleType('data_codecs.qr_type')
    qr_type.QRType = types.SimpleNamespace(COMPACT_SEED_QR=3, SEED_QR=4)
    recovery_mode = types.ModuleType('pages.recovery_mode_chooser_page')
    recovery_mode.RecoveryMode = RecoveryMode
    files = types.ModuleType('files')
    files.CardMissingError = CardMissingError
    policy_display = types.ModuleType('policy_display')
    policy_display.format_repeated_key_warning = lambda policy: policy
    wallet_policy = types.ModuleType('wallet_policy')
    wallet_policy.WalletPolicyRegistry = lambda _settings: types.SimpleNamespace(iter_policies=lambda: policies)
    passport = types.ModuleType('passport')
    passport.IS_COLOR = color
    microns = types.ModuleType('microns')
    microns.Back = microns.Forward = microns.Cancel = microns.Retry = microns.Checkmark = object()
    lvgl = types.ModuleType('lvgl')
    lvgl.LARGE_ICON_SEED = lvgl.LARGE_ICON_QUESTION = object()

    flows = types.ModuleType('flows')
    flows.Flow = Flow
    flows.FilePickerFlow = FilePickerFlow
    flows.RandomFinalWordFlow = flows.ErasePassportFlow = flows.AutoBackupFlow = flows.BackupFlow = object()

    for name, module in (('common', common), ('tasks', tasks), ('tasks.restore_backup_task', restore_tasks),
                         ('utils', utils), ('constants', constants), ('public_constants', public_constants),
                         ('data_codecs.qr_type', qr_type), ('pages', pages_module),
                         ('pages.recovery_mode_chooser_page', recovery_mode), ('files', files),
                         ('policy_display', policy_display), ('wallet_policy', wallet_policy),
                         ('passport', passport), ('microns', microns), ('lvgl', lvgl), ('flows', flows)):
        monkeypatch.setitem(sys.modules, name, module)

    for file_name, class_name in (('restore_backup_flow', 'RestoreBackupFlow'),
                                  ('restore_seed_flow', 'RestoreSeedFlow')):
        spec = importlib.util.spec_from_file_location(
            file_name + '_under_test', os.path.join(MODULES_DIR, 'flows', file_name + '.py'))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        setattr(flows, class_name, getattr(module, class_name))

    # Past the temporary seed explanation, and microSD Backup chosen as the seed format.
    results.update(InfoPage=[True], ChooserPage=['backup'], FilePickerFlow=[BACKUP],
                   RecoveryModeChooserPage=[RecoveryMode.BACKUP_CODE_20_DIGITS], spinner=[])
    flow = flows.RestoreSeedFlow(temporary=True)
    return flow, settings, spinner_calls, RestoreTasks.applied_task


def run(flow):
    return asyncio.run(flow.run())


def test_cancel_at_the_file_picker_leaves_temporary_mode(monkeypatch):
    flow, settings, spinner_calls, _task = load(monkeypatch)
    results['FilePickerFlow'] = [None]

    assert run(flow) is False
    assert not settings.temporary_mode
    assert spinner_calls == []


@pytest.mark.parametrize('card_missing_at', ('picker', 'read'))
def test_no_card_leaves_temporary_mode(monkeypatch, card_missing_at):
    flow, settings, spinner_calls, _task = load(monkeypatch, card_in=card_missing_at != 'picker')
    results.update(InfoPage=[True, True], BackupCodePage=[DIGITS], InsertMicroSDPage=[False],
                   spinner=[Error.MICROSD_CARD_MISSING])

    assert run(flow) is False
    assert not settings.temporary_mode
    assert shown[-1] == ('InsertMicroSDPage', None)
    assert len(spinner_calls) == (card_missing_at == 'read')


@pytest.mark.parametrize(('error', 'message'), (
    (Error.INVALID_BACKUP_FILE_HEADER, 'Unable to read backup file header. The backup may have been modified.'),
    (Error.CORRUPT_BACKUP_FILE, 'Corrupt data in backup file. The backup may have been modified.'),
))
def test_invalid_file_leaves_temporary_mode(monkeypatch, error, message):
    flow, settings, _spinner_calls, _task = load(monkeypatch)
    results.update(InfoPage=[True, True], BackupCodePage=[DIGITS], ErrorPage=[True], spinner=[error])

    assert run(flow) is False
    assert not settings.temporary_mode
    assert shown[-1] == ('ErrorPage', message)


@pytest.mark.parametrize('failed_import', (False, True))
def test_out_of_memory_leaves_temporary_mode(monkeypatch, failed_import):
    flow, settings, spinner_calls, _task = load(monkeypatch, import_error=MemoryError() if failed_import else None)
    results.update(InfoPage=[True, True], BackupCodePage=[DIGITS], ErrorPage=[True],
                   spinner=[Error.OUT_OF_MEMORY_ERROR])

    assert run(flow) is False
    assert not settings.temporary_mode
    assert shown[-1] == ('ErrorPage', OUT_OF_MEMORY)
    assert len(spinner_calls) == (not failed_import)
    # An empty page takes the place of the code page before anything is imported.
    assert memory_events[:2] == ['Page', 'import']


# The text needs a page that scrolls on the mono screen.
@pytest.mark.parametrize(('color', 'page'), ((True, 'SuccessPage'), (False, 'LongSuccessPage')))
def test_a_repeated_key_in_the_backup_is_warned_of(monkeypatch, color, page):
    # None is a policy without a repeated key.
    flow, settings, _spinner_calls, _task = load(monkeypatch, policies=(None, 'Repeated key'), color=color)
    results.update({'InfoPage': [True, True], 'BackupCodePage': [DIGITS], 'LongTextPage': [True], page: [True],
                    'spinner': [None]})

    assert run(flow) is True
    assert settings.temporary_mode
    assert shown[-2:] == [('LongTextPage', 'Repeated key'), (page, APPLIED)]


@pytest.mark.parametrize('same_seed', (False, True))
def test_retry_after_a_wrong_code_goes_straight_back_to_the_code(monkeypatch, same_seed):
    flow, settings, spinner_calls, task = load(monkeypatch, same_seed=same_seed)
    results.update(InfoPage=[True, True] + [True] * same_seed, BackupCodePage=[[2] * 20, DIGITS],
                   ErrorPage=[True], SuccessPage=[True], spinner=[Error.INVALID_BACKUP_CODE, None])

    assert run(flow) is True
    assert settings.temporary_mode
    assert shown[4:] == [
        ('InfoPage', CODE_LINE),
        ('BackupCodePage', None),
        ('ErrorPage', 'Invalid backup code'),
        ('BackupCodePage', None),
        ('SuccessPage', APPLIED),
    ] + [('InfoPage', SAME_SEED)] * same_seed
    assert spinner_calls == [('Applying seed', task, ['2' * 20, BACKUP[1]]),
                             ('Applying seed', task, ['1' * 20, BACKUP[1]])]
