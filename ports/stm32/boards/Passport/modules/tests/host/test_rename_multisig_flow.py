# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Renaming a multisig wallet follows the rule for account names: spaces around the name
# are removed, and a name that is empty then opens the page again with the previous name.

import asyncio
import importlib.util
import sys
import types
from pathlib import Path

import pytest

MODULES = Path(__file__).resolve().parents[2]


class Flow:
    def __init__(self, initial_state, name):
        self.state = initial_state
        self.done = False

    def goto(self, state):
        self.state = state

    def set_result(self, result):
        self.result = result
        self.done = True

    async def run(self):
        while not self.done:
            await self.state()
        return self.result


@pytest.fixture
def rename(monkeypatch):
    """Rename the wallet "Vault" with these answers: the flow's result, the names the page opened with, and
    the names saved."""
    def run(*answers):
        answers, opened, saved = list(answers), [], []

        class TextInputPage:
            def __init__(self, initial_text, **_kwargs):
                opened.append(initial_text)

            async def show(self):
                return answers.pop(0)

        class Shown:
            def __init__(self, *_args, **_kwargs):
                pass

            async def show(self):
                return True

            run = show

        async def spinner_task(_text, _task, args):
            saved.append(args[1])
            return (None,)

        wallet = types.SimpleNamespace(name='Vault')
        for name, values in (
                ('flows', {'Flow': Flow, 'AutoBackupFlow': Shown}),
                ('microns', {'Cancel': None, 'Checkmark': None}),
                ('constants', {'MAX_MULTISIG_NAME_LEN': 20}),
                ('multisig_wallet', {'MultisigWallet': types.SimpleNamespace(get_by_idx=lambda index: wallet)}),
                ('pages', {'TextInputPage': TextInputPage, 'ErrorPage': Shown, 'SuccessPage': Shown}),
                ('lvgl', {}), ('passport', {}), ('common', {'keypad': None}),
                ('tasks', {'rename_multisig_task': None}), ('utils', {'spinner_task': spinner_task})):
            module = types.ModuleType(name)
            module.__dict__.update(values)
            monkeypatch.setitem(sys.modules, name, module)
        spec = importlib.util.spec_from_file_location('rename_multisig_flow_under_test',
                                                      MODULES / 'flows/rename_multisig_flow.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        result = asyncio.run(module.RenameMultisigFlow(context=0).run())
        assert not answers
        return result, opened, saved
    return run


def test_a_blank_name_opens_the_page_again_with_the_previous_name(rename):
    assert rename('   ', '', 'Savings') == (True, ['Vault'] * 3, ['Savings'])


def test_spaces_around_the_name_are_removed(rename):
    assert rename('  Joint  fund ') == (True, ['Vault'], ['Joint  fund'])


def test_cancel_after_a_blank_name_keeps_the_previous_name(rename):
    assert rename('   ', None) == (False, ['Vault'] * 2, [])
