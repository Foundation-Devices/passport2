# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: Passport asks for the PIN again before it shows or exports a seed, or shows the backup code.
Change PIN and Security Words ask for the current PIN the same way."""

import asyncio
import binascii
import builtins
import hashlib
import runpy
import struct
import sys
import types
from pathlib import Path

import pytest


MODULES = Path(__file__).resolve().parents[2]
SESSION_ATTEMPTS = 21
READ_ERROR = "Couldn't check how many PIN attempts are left."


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

    def reset(self, state):
        self.prev_states = []
        self.goto(state, save_curr=False)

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
    env = types.SimpleNamespace(log=[], answers={}, texts={}, kwargs={}, spinner_calls=[], spinner_results=[],
                                warnings=[], warning_results=[], resets=[], attempts_left=SESSION_ATTEMPTS)

    def make_page(name):
        class Page:
            def __init__(self, *args, **kwargs):
                self.text = kwargs.get('text', args[0] if args else None)
                self.options = kwargs.get('options')
                env.kwargs.setdefault(name, []).append(kwargs)

            async def show(self):
                env.log.append(name)
                env.texts.setdefault(name, []).append(self.text)
                scripted = env.answers.get(name)
                answer = scripted.pop(0) if scripted else True
                if self.options is not None and answer is not None:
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
        'tasks.verify_pin_task': stub_module('tasks.verify_pin_task', read_attempts_left=lambda: (
            env.attempts_left.pop(0) if isinstance(env.attempts_left, list) else env.attempts_left)),
        'utils': stub_module('utils', spinner_task=spinner_task, is_passphrase_active=lambda: False,
                             escape_text=str, B2A=str, stylize_address=str),
        'serializations': stub_module('serializations', sha256=None),
        'common': env.common,
        'machine': stub_module('machine', reset=lambda: env.resets.append(True)),
        'stash': stub_module('stash', blank_object=lambda item: None),
        'data_codecs': stub_module('data_codecs'),
        'data_codecs.qr_type': stub_module('data_codecs.qr_type',
                                           QRType=types.SimpleNamespace(SEED_QR=1, COMPACT_SEED_QR=2)),
        'public_constants': stub_module('public_constants', MARGIN_FOR_ADDRESSES=0,
                                        NUM_DIGITS_FOR_SECURITY_WORDS=4),
    }
    for name, stub in stubs.items():
        monkeypatch.setitem(sys.modules, name, stub)
    monkeypatch.setattr(builtins, 'const', lambda value: value, raising=False)

    login_flow = stub_module('flows.login_flow', **runpy.run_path(str(MODULES / 'flows/login_flow.py')))
    monkeypatch.setitem(sys.modules, 'flows.login_flow', login_flow)

    env.load = lambda path, name: runpy.run_path(str(MODULES / path))[name]
    env.attempts_shown = lambda: [kwargs['attempts_left'] for kwargs in env.kwargs['PINEntryPage']]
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
    env.attempts_left = attempts_left + 1
    env.answers['PINEntryPage'] = [('111111', True), ('123456', True)]
    env.spinner_results = [(False, attempts_left, RuntimeError()), (True, SESSION_ATTEMPTS, None)]
    flow = env.load('flows/verify_pin_flow.py', 'VerifyPINFlow')()

    assert asyncio.run(flow.run()) is True
    assert env.log == ['PINEntryPage', 'ErrorPage', 'PINEntryPage']
    assert env.texts['ErrorPage'] == [text]
    assert env.attempts_shown() == [attempts_left + 1, attempts_left]
    assert env.spinner_calls == [('Validating PIN', 'verify_pin_task', ['111111']),
                                 ('Validating PIN', 'verify_pin_task', ['123456'])]
    assert flow.pin == ''


@pytest.mark.parametrize('reads,answers,spinner_results,pages', [
    (SESSION_ATTEMPTS, {'PINEntryPage': [('', False)]}, [], ['PINEntryPage']),
    (SESSION_ATTEMPTS, {'ErrorPage': [False]}, [(False, 20, RuntimeError())], ['PINEntryPage', 'ErrorPage']),
    ([None], {'ErrorPage': [False]}, [], ['ErrorPage']),
])
def test_back_shows_nothing(env, reads, answers, spinner_results, pages):
    env.attempts_left = reads
    env.answers.update(answers)
    env.answers.setdefault('PINEntryPage', [('111111', True)])
    env.spinner_results = spinner_results
    flow = env.load('flows/verify_pin_flow.py', 'VerifyPINFlow')()

    assert asyncio.run(flow.run()) is False
    assert env.log == pages


@pytest.mark.parametrize('reads,spinner_results,pages', [
    # The count can't be read before the first PIN page.
    ([None, 1], [(True, SESSION_ATTEMPTS, None)], ['ErrorPage', 'PINEntryPage']),
    # The check failed without a count.
    ([SESSION_ATTEMPTS, 1], [(False, None, RuntimeError()), (True, SESSION_ATTEMPTS, None)],
     ['PINEntryPage', 'ErrorPage', 'PINEntryPage']),
])
def test_a_missing_count_is_read_again_not_guessed(env, reads, spinner_results, pages):
    env.attempts_left = reads
    env.answers['PINEntryPage'] = [('123456', True)] * 2
    env.spinner_results = spinner_results
    flow = env.load('flows/verify_pin_flow.py', 'VerifyPINFlow')()

    assert asyncio.run(flow.run()) is True
    assert env.log == pages
    assert env.texts['ErrorPage'] == [READ_ERROR]
    assert env.attempts_shown()[-1] == 1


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


@pytest.fixture
def words_flow(env, monkeypatch):
    env.saved = {}
    env.common.settings.set = env.saved.__setitem__
    sys.modules['tasks'].get_security_words_task = 'get_security_words_task'
    sys.modules['utils'].recolor = lambda color, text: text
    monkeypatch.setitem(sys.modules, 'styles', stub_module('styles'))
    monkeypatch.setitem(sys.modules, 'styles.colors', stub_module('styles.colors', HIGHLIGHT_TEXT_HEX=''))
    env.flows.VerifyPINFlow = env.load('flows/verify_pin_flow.py', 'VerifyPINFlow')
    # Backing out of the PIN, or finishing, returns to the choice, and leaving that ends the flow.
    env.answers['ChooserPage'] = ['Show at Login', None]
    return env.load('flows/show_security_words_setting_flow.py', 'ShowSecurityWordsSettingFlow')()


def test_security_words_need_the_whole_pin(env, words_flow):
    # The first four digits are right, but the PIN isn't.
    env.answers['PINEntryPage'] = [('123499', True), ('123456', True)]
    env.spinner_results = [(False, 20, RuntimeError()), (True, SESSION_ATTEMPTS, None), (['one', 'two'], None)]

    assert asyncio.run(words_flow.run()) is True
    assert env.log == ['ChooserPage', 'PINEntryPage', 'ErrorPage', 'PINEntryPage', 'InfoPage', 'ChooserPage']
    assert env.texts['ErrorPage'] == ['Wrong PIN!\n\nYou have 20 attempts left.']
    assert env.spinner_calls == [('Validating PIN', 'verify_pin_task', ['123499']),
                                 ('Validating PIN', 'verify_pin_task', ['123456']),
                                 ('Getting Security Words', 'get_security_words_task', ['1234'])]
    assert env.texts['InfoPage'] == ['Remember these security words:\n\none two']
    assert env.saved == {'security_words': True}


def test_security_words_stay_off_without_the_pin(env, words_flow):
    env.answers['PINEntryPage'] = [('123499', True)]
    env.answers['ErrorPage'] = [False]
    env.spinner_results = [(False, 20, RuntimeError())]

    assert asyncio.run(words_flow.run()) is True
    assert env.log == ['ChooserPage', 'PINEntryPage', 'ErrorPage', 'ChooserPage']
    assert env.saved == {}


PIN = b'123456'
SECRET = bytes(range(72))
# pins.c's _hmac_attempt() covers magic_value to private_state, the fields before hmac.
HMAC_AT = struct.calcsize('I32si6I')
FIELDS = ('magic_value', 'pin', 'pin_len', 'delay_achieved', 'delay_required', 'num_fails', 'attempts_left',
          'state_flags', 'private_state', 'hmac', 'change_flags', 'old_pin', 'old_pin_len', 'new_pin',
          'new_pin_len', 'secret', 'cached_main_pin')


class SecureElement:
    """The bootloader's PIN calls (pins.c), starting with PIN 123456: every call but setup refuses an
    attempt whose HMAC doesn't match its fields."""

    def __init__(self, pincodes):
        self.pc = pincodes
        self.pin = PIN
        self.attempts_left = SESSION_ATTEMPTS
        # Calls that fail once with SE_FAIL
        self.failures = []

    def hmac(self, buf):
        inner = hashlib.sha256(b'pairing secret' + bytes(buf[:HMAC_AT])).digest()
        return hashlib.sha256(inner).digest()

    def dispatch(self, cmd, buf, method):
        pc = self.pc
        attempt = dict(zip(FIELDS, struct.unpack_from(pc.PIN_ATTEMPT_FMT_V1, buf)))
        if method in self.failures:
            self.failures.remove(method)
            return -106
        if method != pc.PIN_SETUP and attempt['hmac'] != self.hmac(buf):
            return -100     # HMAC_FAIL
        if method == pc.PIN_SETUP:
            attempt.update(attempts_left=self.attempts_left, state_flags=0)
        elif method == pc.PIN_ATTEMPT:
            if attempt['pin'][:attempt['pin_len']] != self.pin:
                # The count comes back unsigned.
                self.attempts_left -= 1
                attempt['attempts_left'] = self.attempts_left
                struct.pack_into(pc.PIN_ATTEMPT_FMT_V1, buf, 0, *attempt.values())
                return pc.EPIN_AUTH_FAIL
            self.attempts_left = SESSION_ATTEMPTS
            # The cached digest stands for the PIN from here on.
            attempt.update(attempts_left=SESSION_ATTEMPTS, state_flags=pc.PA_SUCCESSFUL, pin=b'', pin_len=0)
        elif not attempt['state_flags'] & pc.PA_SUCCESSFUL:
            return pc.EPIN_WRONG_SUCCESS
        elif method == pc.PIN_GET_SECRET:
            attempt['secret'] = SECRET
        elif method == pc.PIN_CHANGE and attempt['change_flags'] & pc.CHANGE_WALLET_PIN:
            if attempt['old_pin'][:attempt['old_pin_len']] != self.pin:
                # Counted as a failed attempt, but the count doesn't come back.
                self.attempts_left -= 1
                return pc.EPIN_OLD_AUTH_FAIL
            self.attempts_left = SESSION_ATTEMPTS
            self.pin = attempt['new_pin'][:attempt['new_pin_len']]
        struct.pack_into(pc.PIN_ATTEMPT_FMT_V1, buf, 0, *attempt.values())
        buf[HMAC_AT:HMAC_AT + 32] = self.hmac(buf)
        return 0


@pytest.fixture
def se(env, monkeypatch):
    """The real PinAttempt, re-ask task and spinner results, with a session logged in."""
    async def sleep_ms(ms):
        pass

    async def spinner_task(text, task, args=()):
        result = []

        async def on_done(*args):
            result.extend(args)

        await task(on_done, *args)
        env.results.append((result[0], result[1], result[2] is None))
        return result

    stubs = {
        'trezorcrypto': stub_module('trezorcrypto'),
        'ustruct': struct,
        'ubinascii': binascii,
        'callgate': stub_module('callgate', get_is_bricked=lambda: False, get_anti_phishing_words=None,
                                get_supply_chain_validation_words=None),
        'se_commands': stub_module('se_commands', **runpy.run_path(str(MODULES / 'se_commands.py'))),
        'uasyncio': stub_module('uasyncio', sleep_ms=sleep_ms),
    }
    for name, stub in stubs.items():
        monkeypatch.setitem(sys.modules, name, stub)
    pincodes = stub_module('pincodes', **runpy.run_path(str(MODULES / 'pincodes.py')))
    monkeypatch.setitem(sys.modules, 'pincodes', pincodes)

    env.se = env.common.system = SecureElement(pincodes)
    env.common.pa = pincodes.PinAttempt()
    env.common.pa.setup(PIN)
    assert env.common.pa.login()

    task = stub_module('tasks.verify_pin_task', **runpy.run_path(str(MODULES / 'tasks/verify_pin_task.py')))
    monkeypatch.setitem(sys.modules, 'tasks.verify_pin_task', task)
    sys.modules['tasks'].verify_pin_task = task.verify_pin_task
    sys.modules['utils'].spinner_task = spinner_task
    env.results = []
    env.check = lambda pin: asyncio.run(spinner_task('Validating PIN', task.verify_pin_task, [pin]))

    def session():
        buf = bytearray(pincodes.PIN_ATTEMPT_SIZE_V1)
        env.common.pa.marshal(buf)
        return bytes(buf)
    env.session = session
    return env


@pytest.mark.parametrize('pins,results', [
    ([b'111111'], [(False, SESSION_ATTEMPTS - 1, False)]),
    ([b'111111', PIN], [(False, SESSION_ATTEMPTS - 1, False), (True, SESSION_ATTEMPTS, True)]),
    ([PIN], [(True, SESSION_ATTEMPTS, True)]),
])
def test_the_session_is_left_as_it_was(se, pins, results):
    before = se.session()

    for pin in pins:
        se.check(pin)

    assert se.results == results
    assert se.session() == before
    assert se.common.pa.fetch() == SECRET
    se.common.pa.change(old_pin=PIN, new_pin=b'654321')


def test_the_pin_can_be_changed_twice(se):
    se.common.pa.change(old_pin=PIN, new_pin=b'654321')
    se.common.pa.change(old_pin=b'654321', new_pin=b'112233')

    assert se.common.pa.fetch() == SECRET
    se.check(b'112233')
    assert se.results == [(True, SESSION_ATTEMPTS, True)]


@pytest.fixture
def change_pin(se, monkeypatch):
    """Runs Change PIN against the secure element, with the PINs typed on its pages."""
    se.volatile = {}
    se.common.settings.set_volatile = se.volatile.__setitem__
    sys.modules['serializations'].sha256 = lambda text: ('hash of', text)
    task = stub_module('tasks.change_pin_task', **runpy.run_path(str(MODULES / 'tasks/change_pin_task.py')))
    sys.modules['tasks'].change_pin_task = task.change_pin_task
    verify = stub_module('flows.verify_pin_flow', **runpy.run_path(str(MODULES / 'flows/verify_pin_flow.py')))
    monkeypatch.setitem(sys.modules, 'flows.verify_pin_flow', verify)

    def run(*pins, errors=()):
        se.answers['PINEntryPage'] = [(pin, pin != '') for pin in pins]
        se.answers['ErrorPage'] = list(errors)
        flow = se.load('flows/change_pin_flow.py', 'ChangePINFlow')()
        result = asyncio.run(flow.run())
        assert not se.answers['PINEntryPage'] and not se.answers['ErrorPage']
        return result
    return run


def test_change_pin_counts_down_like_login_and_can_be_retried(se, change_pin):
    se.se.attempts_left = 7

    assert change_pin(*['999999', '654321', '654321'] * 2, '123456', '654321', '654321', errors=[True, True]) is True

    assert se.texts['ErrorPage'] == [
        'Wrong PIN!\n\nYou have 6 attempts left.',
        'Wrong PIN!\n\nYou have 5 attempts left before Passport is permanently disabled.']
    # The page for the current PIN shows the secure element's count, which login's count misses.
    current = [kwargs['attempts_left'] for kwargs in se.kwargs['PINEntryPage']
               if kwargs['card_header']['title'] == 'Enter Current PIN']
    assert current == [7, 6, 5]
    assert se.se.pin == b'654321'
    assert se.volatile == {'pin_prefix_hash': ('hash of', '6543')}
    assert se.common.pa.fetch() == SECRET


def test_change_pin_says_which_attempt_is_the_last(se, change_pin):
    se.se.attempts_left = 2

    assert change_pin('999999', '654321', '654321', errors=[False]) is False

    assert se.texts['ErrorPage'] == [
        'Wrong PIN!\n\nThis is your FINAL attempt before Passport is permanently disabled.']
    assert se.se.pin == PIN


def test_change_pin_with_no_attempts_left_says_passport_is_disabled(se, change_pin, monkeypatch):
    class Disabled(Exception):
        pass

    async def show_bricked():
        raise Disabled

    monkeypatch.setattr(sys.modules['flows.login_flow'], 'show_bricked', show_bricked)
    se.se.attempts_left = 1

    with pytest.raises(Disabled):
        change_pin('999999', '654321', '654321')
    assert 'ErrorPage' not in se.texts


def test_change_pin_blames_the_pin_only_when_it_was_wrong(se, change_pin):
    se.se.failures = [sys.modules['pincodes'].PIN_CHANGE]

    assert change_pin('123456', '654321', '654321', '', errors=[True]) is None

    assert se.texts['ErrorPage'] == ['Unable to change PIN.']
    assert se.se.attempts_left == SESSION_ATTEMPTS
    assert se.se.pin == PIN


def test_mismatched_new_pins_use_no_attempt(se, change_pin):
    assert change_pin('999999', '654321', '654320', '', errors=[True]) is None

    assert se.texts['ErrorPage'] == ["Unable to change PIN.\n\nThe new PINs don't match."]
    assert se.se.attempts_left == SESSION_ATTEMPTS


def call_fields(buf):
    attempt = dict(zip(FIELDS, struct.unpack_from(sys.modules['pincodes'].PIN_ATTEMPT_FMT_V1, buf)))
    return [attempt[name] for name in ('old_pin', 'old_pin_len', 'new_pin', 'new_pin_len', 'secret')]


WIPED = [bytes(32), 0, bytes(32), 0, bytes(len(SECRET))]


@pytest.mark.parametrize('old_pin,changed', [(PIN, True), (b'999999', False)])
def test_no_pin_stays_after_a_change(se, old_pin, changed):
    pa = se.common.pa
    assert PIN not in pa.buf

    if changed:
        pa.change(old_pin=old_pin, new_pin=b'654321')
    else:
        with pytest.raises(sys.modules['pincodes'].BootloaderError):
            pa.change(old_pin=old_pin, new_pin=b'654321')

    # Checked before any other call, which would pack the buffer again.
    assert call_fields(pa.buf) == WIPED
    assert se.se.pin == (b'654321' if changed else PIN)
    for value in (PIN, old_pin, b'654321'):
        assert value not in se.session()


def test_no_secret_stays_after_reading_the_seed(se):
    pa = se.common.pa

    assert pa.fetch() == SECRET
    assert call_fields(pa.buf) == WIPED
    assert SECRET not in se.session()


@pytest.mark.parametrize('failing', ['PIN_SETUP', 'PIN_ATTEMPT'])
def test_a_check_the_secure_element_fails_gives_no_count(se, failing):
    se.se.failures = [getattr(sys.modules['pincodes'], failing)]

    se.check(PIN)

    # Neither the session's count nor the one setup read: both can be out of date.
    assert se.results == [(False, None, False)]


def test_one_attempt_left_shows_after_a_failed_read(se):
    # Wrong PINs at earlier re-asks left one attempt; the session still has the count from login.
    se.se.attempts_left = 1
    se.se.failures = [sys.modules['pincodes'].PIN_SETUP]
    se.answers['PINEntryPage'] = [(b'', False)]
    verify_pin_flow = se.load('flows/verify_pin_flow.py', 'VerifyPINFlow')

    assert asyncio.run(verify_pin_flow().run()) is False
    assert se.log == ['ErrorPage', 'PINEntryPage']
    assert se.texts['ErrorPage'] == [READ_ERROR]
    assert se.attempts_shown() == [1]
    assert se.common.pa.attempts_left == SESSION_ATTEMPTS


def test_after_a_wrong_pin_and_back_the_seed_can_be_read_and_shown(se):
    se.answers['PINEntryPage'] = [(b'111111', True), (PIN, True)]
    se.answers['ErrorPage'] = [False]
    verify_pin_flow = se.load('flows/verify_pin_flow.py', 'VerifyPINFlow')

    assert asyncio.run(verify_pin_flow().run()) is False
    assert se.common.pa.fetch() == SECRET

    # The next PIN page counts the wrong PIN, which the session doesn't.
    assert asyncio.run(verify_pin_flow().run()) is True
    assert se.attempts_shown() == [SESSION_ATTEMPTS, SESSION_ATTEMPTS - 1]
    assert se.common.pa.fetch() == SECRET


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
