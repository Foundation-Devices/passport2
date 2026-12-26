# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Names of wallet policies, their signers, child keys and the device follow the rule for
# account names: spaces around the name are removed, and a name of spaces only is empty.

import asyncio
import sys
from hashlib import sha256
from types import SimpleNamespace

import pytest

from test_wallet_policy import KEY_INFO
from test_wallet_policy_flows import flow_method
from wallet_policy import MiniscriptPolicy


@pytest.fixture
def show(monkeypatch):
    """Runs a flow's name page with this answer. Returns the errors shown and the tasks run."""
    def run(filename, class_name, method_name, flow, answer, **module_globals):
        errors, tasks = [], []

        class TextInputPage:
            def __init__(self, *_args, **_kwargs):
                pass

            async def show(self):
                return answer

        class Shown:
            def __init__(self, *_args, **_kwargs):
                pass

            async def show(self):
                return True

            run = show

        class ErrorPage(Shown):
            def __init__(self, text):
                errors.append(text)

        async def spinner_task(_text, _task, args):
            tasks.append(args)
            return (None,)

        for name, values in (
                ('microns', {'Back': None, 'Cancel': None, 'Checkmark': None}),
                ('constants', {'MAX_ACCOUNT_NAME_LEN': 20}),
                ('pages', {'TextInputPage': TextInputPage, 'ErrorPage': ErrorPage, 'SuccessPage': Shown}),
                ('flows', {'AutoBackupFlow': Shown}),
                ('tasks', {'delay_task': None}),
                ('tasks.wallet_policy_task', {'rename_wallet_policy_task': None}),
                ('derived_key', {'get_key_type_from_tn': lambda tn: {'title': 'Seed'}}),
                ('policy_display', {'format_fingerprint': str, 'suggested_key_name': lambda policy, index: 'Key'}),
                ('utils', {'spinner_task': spinner_task, 'escape_text': str,
                           'get_derived_key_by_name': lambda name, tn, xfp: None})):
            monkeypatch.setitem(sys.modules, name, SimpleNamespace(**values))
        method = flow_method(filename, class_name, method_name)
        method.__globals__.update(module_globals, TextInputPage=TextInputPage, ErrorPage=ErrorPage,
                                  microns=sys.modules['microns'], MAX_ACCOUNT_NAME_LEN=20)
        asyncio.run(method(flow))
        return errors, tasks
    return run


def make_flow(**values):
    """A flow that records the states it goes to."""
    flow = SimpleNamespace(states=[], set_result=lambda result: None, **values)
    flow.goto = flow.states.append
    return flow


def make_policy():
    return MiniscriptPolicy('Vault', 'BTC', 'wsh(pk(@0/<0;1>/*))', (KEY_INFO,), (0,))


@pytest.mark.parametrize('answer,name', [('  Joint  fund ', 'Joint  fund'), ('   ', None), ('', None)])
def test_wallet_policy_names(show, answer, name):
    flow = make_flow(policy=make_policy(), external_key_indexes=(), choose_key_name='key names',
                     show_overview='overview', show_error='error')
    assert show('wallet_policy_flow.py', 'ImportWalletPolicyFlow', 'choose_name', flow, answer) == ([], [])
    # Nowhere to go means the page opens again, with the name it had.
    assert (flow.policy.name, flow.states) == ((name, ['overview']) if name else ('Vault', []))

    flow = make_flow(policy=make_policy())
    errors, tasks = show('wallet_policy_flow.py', 'RenameWalletPolicyFlow', 'choose_name', flow, answer)
    assert (errors, [args[1] for args in tasks]) == ([], [name] if name else [])


@pytest.mark.parametrize('class_name', ['ImportWalletPolicyFlow', 'NameWalletPolicyKeysFlow'])
@pytest.mark.parametrize('answer,name', [(' Office key  ', 'Office key'), ('   ', None), ('', None)])
def test_signer_names(show, class_name, answer, name):
    flow = make_flow(policy=make_policy(), external_key_indexes=(0,), key_names=['Home'], key_name_position=0)
    errors, _ = show('wallet_policy_flow.py', class_name, 'choose_key_name', flow, answer)
    assert errors == ([] if name else ['Enter a name for this signer.'])
    assert (flow.key_names, flow.key_name_position) == (([name], 1) if name else (['Home'], 0))
    # The policy refuses a name with spaces around it.
    assert flow.policy.name_keys(flow.key_names).key_names == tuple(flow.key_names)


@pytest.mark.parametrize('filename,class_name,method_name', [
    ('new_derived_key_flow.py', 'NewDerivedKeyFlow', 'enter_key_name'),
    ('rename_derived_key_flow.py', 'RenameDerivedKeyFlow', 'enter_name'),
])
@pytest.mark.parametrize('answer,name', [(' Nostr ', 'Nostr'), ('   ', None), ('', None)])
def test_child_key_names(show, filename, class_name, method_name, answer, name):
    flow = make_flow(key={'name': 'Old', 'tn': 0, 'xfp': 1}, key_type={'tn': 0, 'title': 'Seed'}, xfp=1,
                     key_name=None, save_key='save', rename_key='save')
    assert show(filename, class_name, method_name, flow, answer) == ([], [])
    assert (flow.key_name, len(flow.states)) == (name, 1 if name else 0)


@pytest.mark.parametrize('answer,saved', [
    (' Front desk ', ['Front desk']),
    ('   ', [None]),
    ('', [None]),
    # The first digits of the PIN can't be the name, whatever is typed around them.
    (' 1234', []),
])
def test_device_names(show, answer, saved):
    values = {'device_name': 'Old', 'pin_prefix_hash': sha256(b'1234').digest()}
    names = []
    settings = SimpleNamespace(get=lambda key, default=None: values.get(key, default),
                               set=lambda key, value: names.append(value))
    errors, _ = show('rename_device_flow.py', 'RenameDeviceFlow', 'rename_device', make_flow(), answer,
                     settings=settings, sha256=lambda text: sha256(text.encode()).digest())
    assert names == saved
    assert bool(errors) == (not saved)
