# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: labels read '#' as a color command, so file, account, key and device names reach them escaped."""

import asyncio
import builtins
import runpy
import sys
import types
from pathlib import Path

import pytest


MODULES = Path(__file__).resolve().parents[2]
# Drawn as it is, this would be white text on a white page.
NAME = '#ffffff x'
ESCAPED = '##ffffff x'
KEY_TYPE = {'title': 'Nostr Key', 'indexed': True, 'tn': 0}


class Stub(types.ModuleType):
    """A module whose missing names are None."""

    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)
        return None


class Flow:
    def __init__(self, initial_state=None, name=None, statusbar=None):
        self.statusbar = statusbar

    def goto(self, state):
        pass

    def set_result(self, *args):
        pass


class Page:
    """Records what it's asked to draw. Every page is refused, and a text page returns what the user typed."""
    shown = []
    typed = None

    def __init__(self, text=None, card_header=None, **kwargs):
        self.shown.append(text)
        self.header = card_header

    async def show(self, **kwargs):
        return False


class TextInputPage:
    def __init__(self, **kwargs):
        pass

    async def show(self):
        return Page.typed


@pytest.fixture
def load(monkeypatch):
    Page.shown = []
    Page.typed = NAME
    account = {'name': NAME, 'acct_num': 3}
    key = {'name': NAME, 'index': 3, 'tn': 0, 'xfp': 1}

    async def spinner_task(*args, **kwargs):
        return (None,)

    class Done:
        async def run(self):
            return True

    stubs = {name: Stub(name) for name in ('common', 'constants', 'derived_key', 'files', 'flows', 'lvgl', 'microns',
                                           'pages', 'serializations', 'styles', 'styles.colors', 'tasks',
                                           'tasks.calculate_file_sha256_task', 'errors', 'utils', 'wallets',
                                           'wallets.utils')}
    vars(stubs['flows']).update(Flow=Flow, AutoBackupFlow=Done, MenuFlow=types.SimpleNamespace(latest_menu=None))
    vars(stubs['pages']).update(ErrorPage=Page, InfoPage=Page, LongTextPage=Page, QuestionPage=Page,
                                SuccessPage=Page, TextInputPage=TextInputPage)
    vars(stubs['utils']).update(
        escape_text=lambda text: text.replace('#', '##'), get_basename=lambda path: path.rsplit('/', 1)[-1],
        spinner_task=spinner_task, get_account_by_name=lambda *args: account,
        get_account_by_number=lambda *args: account, get_derived_key_by_name=lambda *args: key,
        get_derived_key_by_index=lambda *args: key)
    vars(stubs['derived_key']).update(get_key_type_from_tn=lambda tn: KEY_TYPE)
    vars(stubs['common']).update(
        keypad=types.SimpleNamespace(clear_pending_keys=lambda: None),
        settings=types.SimpleNamespace(get=lambda key, default=None: NAME if key == 'device_name' else default,
                                       exit_temporary_mode=lambda: None))
    for name, stub in stubs.items():
        monkeypatch.setitem(sys.modules, name, stub)
    monkeypatch.setattr(builtins, 'const', lambda value: value, raising=False)

    def load(module, flow_class, **attributes):
        flow = object.__new__(runpy.run_path(str(MODULES / 'flows' / module))[flow_class])
        vars(flow).update(account=account, key=key, key_type=KEY_TYPE, **attributes)
        return flow

    return load


@pytest.mark.parametrize('module, flow_class, state, typed, attributes, text', [
    ('selected_file_flow.py', 'SelectedFileFlow', 'delete_selected_file', None, {'file_name': NAME},
     'Are you sure you want to delete {}?'),
    ('save_to_microsd_flow.py', 'SaveToMicroSDFlow', 'success', None,
     {'success_text': 'key', 'out_full': '/sd/' + NAME, 'show_check': None, 'auto_timeout': None},
     'Saved key as /sd/{}'),
    ('new_account_flow.py', 'NewAccountFlow', 'enter_account_num', '3', {'account_num': None},
     'An account named "{}" already exists with account number 3.'),
    ('new_account_flow.py', 'NewAccountFlow', 'enter_account_name', NAME, {'account_name': None},
     'Account ##3 already exists with the name "{}".'),
    ('rename_account_flow.py', 'RenameAccountFlow', 'ask_for_name', NAME, {'new_account_name': None},
     'Account ##3 already exists with the name "{}".'),
    ('new_derived_key_flow.py', 'NewDerivedKeyFlow', 'enter_index', '3', {'next_index': None, 'xfp': 1},
     'A Nostr Key named "{}" already exists with key number 3.'),
    ('new_derived_key_flow.py', 'NewDerivedKeyFlow', 'enter_key_name', NAME, {'key_name': None, 'xfp': 1},
     'Nostr Key ##3 already exists with the name "{}".'),
    ('rename_derived_key_flow.py', 'RenameDerivedKeyFlow', 'enter_name', NAME, {},
     'Nostr Key ##3 already exists with the name "{}".'),
    ('temporary_seed_flow.py', 'TemporarySeedFlow', 'use_child_seed', None, {},
     '{} will be used as a temporary seed'),
])
def test_a_name_is_escaped(load, module, flow_class, state, typed, attributes, text):
    Page.typed = typed
    flow = load(module, flow_class, **attributes)

    asyncio.run(getattr(flow, state)())

    assert Page.shown == [text.format(ESCAPED)]


def test_a_single_key_type_names_the_existing_key(load):
    flow = load('new_derived_key_flow.py', 'NewDerivedKeyFlow', xfp=1)
    flow.key_type = {'title': 'Seed', 'indexed': False, 'tn': 0}

    asyncio.run(flow.enter_index())

    assert Page.shown == ['You already have a Seed named "{}".'.format(ESCAPED)]


def test_the_signed_page_escapes_file_names(load):
    module = runpy.run_path(str(MODULES / 'flows/sign_psbt_flow.py'))
    flow_class = next(value for value in module.values() if hasattr(value, 'show_signed'))
    flow = object.__new__(flow_class)
    flow.added_signature = True

    asyncio.run(flow.show_signed('Signed file\n/sd/' + NAME))

    assert Page.shown == ['Signed file\n/sd/' + ESCAPED]


def test_the_header_of_a_renamed_key_is_escaped(load):
    header = {'title': 'Old name (3)'}
    updated = []
    sys.modules['flows'].MenuFlow.latest_menu = types.SimpleNamespace(
        get_prev_card_header=lambda: header, update_prev_card_header=updated.append)

    asyncio.run(load('rename_derived_key_flow.py', 'RenameDerivedKeyFlow', key_name=NAME).rename_key())

    assert updated == [{'title': ESCAPED + ' (3)'}]


def test_the_device_name_is_escaped_at_login(load):
    flow_class = runpy.run_path(str(MODULES / 'flows/login_flow.py'))['LoginFlow']

    assert flow_class().statusbar == {'title': ESCAPED.upper()}
