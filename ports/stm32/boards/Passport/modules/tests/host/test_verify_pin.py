# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: Passport asks for the PIN again before it shows or exports a seed, or shows the backup code."""

import asyncio
import builtins
import re
import runpy
import sys
import types
from pathlib import Path

import pytest


MODULES = Path(__file__).resolve().parents[2]
SESSION_ATTEMPTS = 21


class Flow:
    def __init__(self, initial_state=None, name=None, statusbar=None):
        self.state = initial_state
        self.prev_states = []
        self.done = False
        self.result = None

    def goto(self, state, save_curr=True):
        if save_curr:
            self.prev_states.append(self.state)
        self.state = state

    def back(self):
        if self.prev_states:
            self.state = self.prev_states.pop()

    def set_result(self, result, forget_state=True):
        self.result = result
        self.done = True

    async def run(self):
        while not self.done:
            await self.state()
        return self.result


def stub_module(name, default=None, **attrs):
    module = types.ModuleType(name)
    module.__dict__.update(attrs)
    if default is not None:
        module.__getattr__ = default
    return module


@pytest.fixture
def env(monkeypatch):
    """Pages answer from env.answers (True when not scripted) and are logged in env.log."""
    env = types.SimpleNamespace(log=[], answers={}, texts={}, spinner_calls=[], spinner_results=[],
                                warnings=[], warning_results=[], resets=[])

    def make_page(name):
        class Page:
            def __init__(self, *args, **kwargs):
                self.text = kwargs.get('text', args[0] if args else None)
                self.options = kwargs.get('options')

            async def show(self):
                env.log.append(name)
                env.texts.setdefault(name, []).append(self.text)
                scripted = env.answers.get(name)
                answer = scripted.pop(0) if scripted else True
                if self.options is not None:
                    return next(o['value'] for o in self.options if o['label'] == answer)
                return answer
        return Page

    async def spinner_task(text, task, args=()):
        env.spinner_calls.append((text, task, list(args)))
        return env.spinner_results.pop(0)

    class SeedWarningFlow:
        def __init__(self, **kwargs):
            env.warnings.append(kwargs.get('verify_pin', True))

        async def run(self):
            return env.warning_results.pop(0) if env.warning_results else True

    class SubFlow:
        def __init__(self, *args, **kwargs):
            pass

        async def run(self):
            return True

    class GetSeedWordsFlow(SubFlow):
        async def run(self):
            return ['abandon'] * 12

    class VerifyPINFlow:
        async def run(self):
            env.log.append('PIN')
            return env.pin_ok.pop(0) if isinstance(env.pin_ok, list) else env.pin_ok

    env.pin_ok = True
    env.flows = stub_module('flows', Flow=Flow, VerifyPINFlow=VerifyPINFlow, SeedWarningFlow=SeedWarningFlow,
                            GetSeedWordsFlow=GetSeedWordsFlow, SaveToMicroSDFlow=SubFlow)
    env.common = stub_module('common', settings=types.SimpleNamespace(get=lambda key, default=None: default),
                             pa=types.SimpleNamespace(attempts_left=SESSION_ATTEMPTS))
    stubs = {
        'lvgl': stub_module('lvgl', default=lambda name: name),
        'microns': stub_module('microns', default=lambda name: name),
        'pages': stub_module('pages', default=make_page),
        'flows': env.flows,
        'tasks': stub_module('tasks', login_task=None, verify_pin_task='verify_pin_task'),
        'utils': stub_module('utils', spinner_task=spinner_task, is_passphrase_active=lambda: False,
                             B2A=str, stylize_address=str),
        'serializations': stub_module('serializations', sha256=None),
        'common': env.common,
        'machine': stub_module('machine', reset=lambda: env.resets.append(True)),
        'stash': stub_module('stash'),
        'data_codecs': stub_module('data_codecs'),
        'data_codecs.qr_type': stub_module('data_codecs.qr_type',
                                           QRType=types.SimpleNamespace(SEED_QR=1, COMPACT_SEED_QR=2)),
        'public_constants': stub_module('public_constants', MARGIN_FOR_ADDRESSES=0),
    }
    for name, stub in stubs.items():
        monkeypatch.setitem(sys.modules, name, stub)
    monkeypatch.setattr(builtins, 'const', lambda value: value, raising=False)

    login_flow = stub_module('flows.login_flow', **runpy.run_path(str(MODULES / 'flows/login_flow.py')))
    monkeypatch.setitem(sys.modules, 'flows.login_flow', login_flow)

    env.load = lambda path, name: runpy.run_path(str(MODULES / path))[name]
    return env


@pytest.mark.parametrize('key_manager,pages', [
    (False, ['InfoPage', 'InfoPage', 'QuestionPage']),
    (True, ['InfoPage']),
])
@pytest.mark.parametrize('pin_ok', [True, False])
def test_the_pin_comes_after_the_warnings_and_decides(env, key_manager, pages, pin_ok):
    env.pin_ok = pin_ok
    flow = env.load('flows/seed_warning_flow.py', 'SeedWarningFlow')(key_manager=key_manager)

    assert asyncio.run(flow.run()) is pin_ok
    assert env.log == pages + ['PIN']


@pytest.mark.parametrize('kwargs', [
    {'initial': True},                          # setup, backup offered
    {'initial': True, 'allow_skip': False},     # setup, words must be seen
    {'verify_pin': False},                      # already checked in this run
])
def test_no_pin_during_setup_or_when_already_checked(env, kwargs):
    flow = env.load('flows/seed_warning_flow.py', 'SeedWarningFlow')(**kwargs)

    assert asyncio.run(flow.run()) is True
    assert 'PIN' not in env.log


def test_view_seed_words_asks_once_per_run(env):
    # SeedQR, back out of the code and the warning, then microSD.
    env.answers['ChooserPage'] = ['SeedQR', 'microSD']
    env.answers['ShowQRPage'] = [False]
    env.warning_results = [True, False, True]
    flow = env.load('flows/view_seed_words_flow.py', 'ViewSeedWordsFlow')(qr_option=True, sd_option=True)

    assert asyncio.run(flow.run()) is True
    assert env.warnings == [True, False, False]


def test_child_key_export_asks_once_per_run(env):
    env.answers['ChooserPage'] = ['Export via QR', 'Export via microSD']
    env.answers['ShowQRPage'] = [False]
    env.warning_results = [True, False, True]
    flow = env.load('flows/export_derived_key_flow.py', 'ExportDerivedKeyFlow')()
    flow.key_type = {'title': 'Nostr Key'}
    flow.data = 'nsec'
    flow.state = flow.choose_export_mode

    assert asyncio.run(flow.run()) is True
    assert env.warnings == [True, False, False]


@pytest.mark.parametrize('attempts_left,text', [
    (7, 'Wrong PIN!\n\nYou have 7 attempts left.'),
    (3, 'Wrong PIN!\n\nYou have 3 attempts left before Passport is permanently disabled.'),
    (1, 'Wrong PIN!\n\nThis is your FINAL attempt before Passport is permanently disabled.'),
])
def test_wrong_pin_says_what_login_says_and_retries(env, attempts_left, text):
    env.answers['PINEntryPage'] = [('111111', True), ('123456', True)]
    env.spinner_results = [(False, attempts_left, RuntimeError()), (True, SESSION_ATTEMPTS, None)]
    flow = env.load('flows/verify_pin_flow.py', 'VerifyPINFlow')()

    assert asyncio.run(flow.run()) is True
    assert env.log == ['PINEntryPage', 'ErrorPage', 'PINEntryPage']
    assert env.texts['ErrorPage'] == [text]
    assert env.spinner_calls == [('Validating PIN', 'verify_pin_task', ['111111']),
                                 ('Validating PIN', 'verify_pin_task', ['123456'])]
    assert flow.pin == ''


@pytest.mark.parametrize('answers,spinner_results,pages', [
    ({'PINEntryPage': [('', False)]}, [], ['PINEntryPage']),
    ({'ErrorPage': [False]}, [(False, 20, RuntimeError())], ['PINEntryPage', 'ErrorPage']),
])
def test_back_shows_nothing(env, answers, spinner_results, pages):
    env.answers.update(answers)
    env.answers.setdefault('PINEntryPage', [('111111', True)])
    env.spinner_results = spinner_results
    flow = env.load('flows/verify_pin_flow.py', 'VerifyPINFlow')()

    assert asyncio.run(flow.run()) is False
    assert env.log == pages


def test_last_attempt_takes_the_login_disabled_path(env):
    env.answers['PINEntryPage'] = [('111111', True)]
    env.spinner_results = [(False, 0, RuntimeError())]
    flow = env.load('flows/verify_pin_flow.py', 'VerifyPINFlow')()

    async def until_disabled():
        await flow.enter_pin()
        await flow.check_pin()
        assert flow.state == flow.show_bricked_message
        await flow.show_bricked_message()

    asyncio.run(until_disabled())
    assert not flow.done
    assert env.texts['ErrorPage'][0].startswith('This Passport is now permanently disabled.')
    assert env.resets == [True]


class FakeAttempt:
    """The secure element: PIN 123456, FakeAttempt.left attempts left."""
    instances = []
    left = 20

    def __init__(self, fail_setup=False):
        self.attempts_left = 0
        self.fail_setup = fail_setup
        FakeAttempt.instances.append(self)

    def setup(self, pin):
        if self.fail_setup:
            raise RuntimeError(-106)
        self.pin = pin
        self.attempts_left = FakeAttempt.left

    def login(self):
        if self.pin != '123456':
            FakeAttempt.left -= 1
            self.attempts_left = FakeAttempt.left
            raise RuntimeError(-112)
        FakeAttempt.left = SESSION_ATTEMPTS
        self.attempts_left = SESSION_ATTEMPTS
        return True


@pytest.fixture
def task_env(monkeypatch):
    async def sleep_ms(ms):
        pass

    env = types.SimpleNamespace(fail_setup=False, results=[],
                                session=types.SimpleNamespace(attempts_left=SESSION_ATTEMPTS, pin='123456',
                                                              is_logged_in=True))
    FakeAttempt.instances = []
    FakeAttempt.left = 20
    monkeypatch.setitem(sys.modules, 'common', stub_module('common', pa=env.session))
    monkeypatch.setitem(sys.modules, 'uasyncio', stub_module('uasyncio', sleep_ms=sleep_ms))
    monkeypatch.setitem(sys.modules, 'pincodes',
                        stub_module('pincodes', PinAttempt=lambda: FakeAttempt(env.fail_setup)))
    task = runpy.run_path(str(MODULES / 'tasks/verify_pin_task.py'))['verify_pin_task']

    async def on_done(*args):
        env.results.append(args)

    env.check = lambda pin: asyncio.run(task(on_done, pin))
    return env


@pytest.mark.parametrize('pin,fail_setup,ok,attempts_left', [
    ('123456', False, True, SESSION_ATTEMPTS),
    ('111111', False, False, 19),
    # Not 0, which would read as a disabled Passport
    ('123456', True, False, SESSION_ATTEMPTS),
])
def test_task_checks_without_touching_the_login_state(task_env, pin, fail_setup, ok, attempts_left):
    task_env.fail_setup = fail_setup
    before = dict(vars(task_env.session))

    task_env.check(pin)

    assert [(r[0], r[1], r[2] is None) for r in task_env.results] == [(ok, attempts_left, ok)]
    assert len(FakeAttempt.instances) == 1
    assert vars(task_env.session) == dict(before, attempts_left=attempts_left)


def test_wrong_pins_bring_the_pin_page_warning(task_env):
    source = (MODULES / 'pages/pin_entry_page.py').read_text()
    warn_at = int(re.search(r'^NUM_ATTEMPTS_LEFT_BRICK_WARNING = (\d+)', source, re.M).group(1))
    FakeAttempt.left = task_env.session.attempts_left = warn_at + 2

    task_env.check('111111')
    assert task_env.session.attempts_left == warn_at + 1
    task_env.check('111111')
    assert task_env.session.attempts_left == warn_at

    task_env.check('123456')
    assert task_env.session.attempts_left == SESSION_ATTEMPTS


BACKUP_CODE = [7] * 20


@pytest.fixture
def backup_env(env, monkeypatch):
    env.settings = {}
    env.common.settings = types.SimpleNamespace(get=lambda key, default=None: env.settings.get(key, default),
                                                set=env.settings.__setitem__)
    env.spinner_results = [(BACKUP_CODE, None)] * 3

    class BackupCommonFlow:
        def __init__(self, backup_code, **kwargs):
            pass

        async def run(self):
            env.log.append('Backup')
            return True

    env.flows.BackupCommonFlow = BackupCommonFlow
    sys.modules['tasks'].get_backup_code_task = 'get_backup_code_task'
    sys.modules['utils'].recolor = lambda color, text: text
    stubs = {
        'constants': stub_module('constants', TOTAL_BACKUP_CODE_DIGITS=len(BACKUP_CODE)),
        'errors': stub_module('errors', Error=None),
        'pages.question_page': stub_module('pages.question_page',
                                           QuestionPage=sys.modules['pages'].QuestionPage),
        'styles': stub_module('styles'),
        'styles.colors': stub_module('styles.colors', HIGHLIGHT_TEXT_HEX='HIGHLIGHT'),
    }
    for name, stub in stubs.items():
        monkeypatch.setitem(sys.modules, name, stub)
    return env


@pytest.mark.parametrize('pin_ok,pages', [
    (True, ['QuestionPage', 'PIN', 'BackupCodePage']),
    # Back to the question, where the user leaves
    (False, ['QuestionPage', 'PIN', 'QuestionPage']),
])
def test_view_backup_code_asks_for_the_pin_before_reading_the_code(backup_env, pin_ok, pages):
    backup_env.pin_ok = pin_ok
    backup_env.answers['QuestionPage'] = [True, False]
    flow = backup_env.load('flows/view_backup_code_flow.py', 'ViewBackupCodeFlow')()

    assert asyncio.run(flow.run()) is pin_ok
    assert backup_env.log == pages
    assert len(backup_env.spinner_calls) == (1 if pin_ok else 0)


@pytest.mark.parametrize('initial_backup,quiz_passed,next_state', [
    (False, False, 'enter_pin'),        # Backup Now shows the code
    (True, False, 'get_backup_code'),   # setup, or a restore that hands out a new code
    (False, True, 'get_backup_code'),   # a routine backup doesn't show the code
])
def test_backup_asks_for_the_pin_only_when_it_shows_the_code(backup_env, initial_backup, quiz_passed, next_state):
    backup_env.settings['backup_quiz'] = quiz_passed
    flow = backup_env.load('flows/backup_flow.py', 'BackupFlow')(initial_backup=initial_backup)

    asyncio.run(flow.show_intro())
    assert flow.state.__name__ == next_state


def test_backup_now_asks_once_per_run_and_back_returns_to_the_intro(backup_env):
    # A wrong PIN, then the right one; Back from the code twice, then leave from the intro.
    backup_env.pin_ok = [False, True]
    backup_env.answers['InfoPage'] = [True, True, True, False]
    backup_env.answers['BackupCodePage'] = [False, False]
    flow = backup_env.load('flows/backup_flow.py', 'BackupFlow')()

    assert asyncio.run(flow.run()) is False
    assert backup_env.log == ['InfoPage', 'PIN', 'InfoPage', 'PIN', 'BackupCodePage',
                              'InfoPage', 'BackupCodePage', 'InfoPage']
    assert len(backup_env.spinner_calls) == 2


def test_backup_now_goes_on_to_the_quiz_and_the_backup(backup_env):
    backup_env.answers['BackupCodePage'] = [True, BACKUP_CODE]
    flow = backup_env.load('flows/backup_flow.py', 'BackupFlow')()

    assert asyncio.run(flow.run()) is True
    assert backup_env.log == ['InfoPage', 'PIN', 'BackupCodePage', 'InfoPage', 'BackupCodePage',
                              'SuccessPage', 'Backup']
    assert backup_env.settings == {'backup_quiz': True}
