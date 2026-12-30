# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

import ast
import asyncio
import gc
import importlib.util
import io
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

from test_wallet_policy import KEY_INFO
from policy_errors import PolicyResourceError
from wallet_policy import MiniscriptPolicy, POLICY_STORAGE_KEY


MODULES_PARENT_INDEX = 2
MODULES = Path(__file__).resolve().parents[MODULES_PARENT_INDEX]


def load_module(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def flow_method(filename, class_name, method_name):
    tree = ast.parse((MODULES / 'flows' / filename).read_text())
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == class_name)
    method = next(node for node in cls.body if isinstance(node, ast.AsyncFunctionDef) and node.name == method_name)
    # The module's own imports that the method uses. Highlighting is left out.
    namespace = {'gc': gc, 'recolor': lambda color, text: text, 'HIGHLIGHT_TEXT_HEX': None}
    exec(compile(ast.Module(body=[method], type_ignores=[]), filename, 'exec'), namespace)
    return namespace[method_name]


class Inputs:
    """The input table, without its inputs: reading each one again from the PSBT takes long."""

    def __init__(self, policy_leaves):
        self.get_policy_leaves = policy_leaves.__getitem__
        self.count = len(policy_leaves)

    def __len__(self):
        return self.count


def authorization_pages(monkeypatch, policy, policy_leaves, sequences):
    """The pages the signing review of a policy shows, for inputs that sign in these
    leaves, with these sequence numbers. It must go on to signing."""
    pages = []

    class Series:
        def __init__(self, page_type, args):
            assert all(arg['require_scroll_to_end'] for arg in args)
            pages.extend(arg['text'] for arg in args)

        async def run(self):
            return True

    monkeypatch.setitem(sys.modules, 'flows', SimpleNamespace(SeriesOfPagesFlow=Series))
    monkeypatch.setitem(sys.modules, 'pages', SimpleNamespace(LongTextPage=object))
    states = []
    flow = SimpleNamespace(psbt=SimpleNamespace(
        active_policy=policy, txn_version=2, lock_time=0,
        inputs=Inputs(policy_leaves),
        input_iter=lambda: enumerate(SimpleNamespace(nSequence=sequence) for sequence in sequences)),
        sign_transaction='sign', goto=states.append)
    asyncio.run(flow_method('sign_psbt_common_flow.py', 'SignPsbtCommonFlow', 'show_policy_authorization')(flow))
    assert states == ['sign']
    return pages


def test_the_review_of_many_inputs_keeps_no_list_of_them(monkeypatch):
    # With 700 inputs a list of their numbers takes one block of 4 KB.
    import policy_display
    policy = MiniscriptPolicy('Test', 'BTC', 'wsh(or_d(pk(@0/<0;1>/*),and_v(v:pk(@0/<2;3>/*),older(144))))',
                              (KEY_INFO,), (0,))
    listed, policy_paths = [], policy_display.policy_paths
    monkeypatch.setattr(policy_display, 'policy_paths', lambda policy: listed.append(policy) or policy_paths(policy))
    monkeypatch.setattr(policy_display, 'compatible_path_indexes', lambda policy, version, lock, seq, leaves, paths:
                        (0, 1) if seq == 351 else (0,))
    texts = authorization_pages(monkeypatch, policy, [()] * 700, range(1, 701))
    # The policy's paths aren't listed again for each input, which took seconds.
    assert len(listed) < 20
    assert [text for text in texts if text.startswith('Inputs 1-350, 352-700\n\n')]
    assert [text for text in texts if text.startswith('Input 351\n\n')]
    assert all(text.startswith('Input') and len(text) < 1000 for text in texts)

    # Two groups that alternate have no ranges, and every page starts with the numbers.
    monkeypatch.setattr(policy_display, 'compatible_path_indexes', lambda policy, version, lock, seq, leaves, paths:
                        (0, 1) if seq % 2 else (0,))
    texts = authorization_pages(monkeypatch, policy, [()] * 700, range(1, 701))
    assert len(texts) >= 2 and all(text.startswith('350 of 700 inputs\n\n') for text in texts)


def test_the_review_says_when_memory_ran_out(monkeypatch):
    shown, results = [], []

    class Page:
        def __init__(self, text):
            shown.append(text)

        async def show(self):
            pass

    def out_of_memory():
        raise MemoryError
        yield

    monkeypatch.setitem(sys.modules, 'pages', SimpleNamespace(ErrorPage=Page))
    policy = MiniscriptPolicy('Test', 'BTC', 'wsh(pk(@0/**))', (KEY_INFO,), (0,))
    flow = SimpleNamespace(psbt=SimpleNamespace(active_policy=policy, inputs=[None], input_iter=out_of_memory),
                           set_result=results.append)
    asyncio.run(flow_method('sign_psbt_common_flow.py', 'SignPsbtCommonFlow', 'show_policy_authorization')(flow))
    assert results == [None]
    assert len(shown) == 1 and shown[0].startswith('Passport ran out of memory.')


def test_an_import_shows_every_review_page_to_its_end(monkeypatch):
    shown, states = [], []

    class Series:
        def __init__(self, page_type, args):
            shown.extend(args)

        async def run(self):
            return True

    monkeypatch.setitem(sys.modules, 'flows', SimpleNamespace(SeriesOfPagesFlow=Series))
    monkeypatch.setitem(sys.modules, 'pages', SimpleNamespace(LongTextPage=object))
    texts = ('Policy Name', 'Path 1', 'Back up this policy')
    flow = SimpleNamespace(policy=SimpleNamespace(format_review_pages=lambda: texts), goto=states.append,
                           choose_technical_details='details')
    asyncio.run(flow_method('wallet_policy_flow.py', 'ImportWalletPolicyFlow', 'show_overview')(flow))
    assert [(page['text'], page['require_scroll_to_end']) for page in shown] == [(text, True) for text in texts]
    assert states == ['details']


@pytest.mark.parametrize('compatible_sets,expected', [
    ([], 'could not be checked'),
    ([()], 'The network will reject it'),
    ([(0,), ()], 'The network will reject it'),
    ([(0,), (1,)], 'After about 1 day'),
    ([(0,), (0,)], 'Spend now (1-of-1)'),
])
def test_authorization_preserves_path_results(monkeypatch, compatible_sets, expected):
    import policy_display
    policy = MiniscriptPolicy('Test', 'BTC', 'wsh(or_d(pk(@0/<0;1>/*),and_v(v:pk(@0/<2;3>/*),older(144))))',
                              (KEY_INFO,), (0,))
    monkeypatch.setattr(policy_display, 'compatible_path_indexes', lambda policy, version, lock, seq, leaves, paths:
                        compatible_sets[seq])
    count = len(compatible_sets)
    text = '\n'.join(authorization_pages(monkeypatch, policy, [()] * count, range(count)))
    assert expected in text
    assert ('Policy Name' in text) == (not compatible_sets)
    # Inputs that allow different paths are shown apart, each with its own paths, also
    # when one of them allows none.
    assert ('Input 1' in text and 'Input 2' in text) == (len(set(compatible_sets)) > 1)
    if compatible_sets:
        assert ('Spend now' in text) == any(0 in paths for paths in compatible_sets)


@pytest.mark.parametrize('task_name,args', [
    ('save_wallet_policy_task', ('policy',)),
    ('delete_wallet_policy_task', ('id',)),
    ('rename_wallet_policy_task', ('id', 'name')),
    ('rename_wallet_policy_keys_task', ('id', ['name'])),
    ('approve_wallet_policy_task', ('policy',)),
])
@pytest.mark.parametrize('failure', ['capacity', 'io', 'callback'])
def test_policy_save_errors_and_success_callback(monkeypatch, task_name, args, failure):
    class SettingsOutOfSpace(Exception):
        pass

    original = ['original']
    current = list(original)
    saves = []

    def save():
        saves.append(list(current))
        if len(saves) == 1 and failure in ('capacity', 'io'):
            raise SettingsOutOfSpace() if failure == 'capacity' else OSError()

    def set_value(key, value):
        assert key == POLICY_STORAGE_KEY
        current[:] = value

    settings = SimpleNamespace(get=lambda key, default: current, set=set_value, save=save)

    class Registry:
        def __init__(self, settings):
            pass

        def find(self, policy_id):
            return (None, None) if failure == 'missing' else (object(), 0)

        def change(self, *args):
            current[:] = ['changed']

        save = delete = rename = rename_keys = approve = change

    errors = SimpleNamespace(USER_SETTINGS_FULL='full', USER_SETTINGS_SAVE_FAILED='failed')
    monkeypatch.setitem(sys.modules, 'common', SimpleNamespace(settings=settings))
    monkeypatch.setitem(sys.modules, 'errors', SimpleNamespace(Error=errors))
    monkeypatch.setitem(sys.modules, 'ext_settings', SimpleNamespace(SettingsOutOfSpace=SettingsOutOfSpace))
    import wallet_policy
    monkeypatch.setattr(wallet_policy, 'WalletPolicyRegistry', Registry)
    task = getattr(load_module(MODULES / 'tasks/wallet_policy_task.py'), task_name)
    results = []

    async def on_done(error):
        results.append(error)
        if failure == 'callback':
            raise RuntimeError('callback failed')

    if failure == 'callback':
        with pytest.raises(RuntimeError):
            asyncio.run(task(on_done, *args))
        assert current == ['changed']
        assert len(saves) == 1
        assert results == [None]
    else:
        asyncio.run(task(on_done, *args))
        assert current == original
        assert results == ['full' if failure == 'capacity' else 'failed']


@pytest.mark.parametrize('class_name,method_name,text', [
    ('RenameWalletPolicyFlow', 'choose_name', 'Unable to rename wallet policy.'),
    ('NameWalletPolicyKeysFlow', 'save_key_names', 'Unable to save signer names.'),
])
@pytest.mark.parametrize('error', ['full', 'failed'])
def test_a_name_that_is_not_saved_says_when_settings_are_full(monkeypatch, class_name, method_name, text, error):
    shown, results = [], []

    class Page:
        def __init__(self, *args, **kwargs):
            shown.extend(args)

        async def show(self):
            return 'Vault'

    async def spinner(label, task, args):
        return (error,)

    monkeypatch.setitem(sys.modules, 'flows', SimpleNamespace(Flow=object, SaveToMicroSDFlow=object,
                                                              AutoBackupFlow=None))
    monkeypatch.setitem(sys.modules, 'microns', SimpleNamespace(Cancel=None, Checkmark=None))
    monkeypatch.setitem(sys.modules, 'pages', SimpleNamespace(ErrorPage=Page, SuccessPage=None, TextInputPage=Page))
    monkeypatch.setitem(sys.modules, 'tasks.wallet_policy_task', SimpleNamespace(
        rename_wallet_policy_task=None, rename_wallet_policy_keys_task=None))
    monkeypatch.setitem(sys.modules, 'utils', SimpleNamespace(spinner_task=spinner))
    monkeypatch.setitem(sys.modules, 'errors', SimpleNamespace(Error=SimpleNamespace(USER_SETTINGS_FULL='full')))
    monkeypatch.setitem(sys.modules, 'ext_settings', SimpleNamespace(SETTINGS_FULL='Settings storage is full'))
    module = load_module(MODULES / 'flows' / 'wallet_policy_flow.py')
    flow = SimpleNamespace(policy=SimpleNamespace(name='Old', registration_id='id'), key_names=['Ann'],
                           set_result=results.append)
    asyncio.run(getattr(getattr(module, class_name), method_name)(flow))
    assert shown == ['Settings storage is full' if error == 'full' else text]
    assert results == [False]


def test_missing_policy_deletion_reports_save_failure(monkeypatch):
    test_policy_save_errors_and_success_callback(monkeypatch, 'delete_wallet_policy_task', ('id',), 'missing')


def test_microsd_import_bounds_read_before_decode(monkeypatch):
    data = io.BytesIO(b'x' * 8192)

    class Picker:
        def __init__(self, **kwargs):
            pass

        async def run(self):
            return 'policy', 'policy.txt', False

    async def spinner(label, task, args):
        path, binary, read_fn = args
        assert path == 'policy.txt' and binary
        return read_fn(data), None

    monkeypatch.setitem(sys.modules, 'flows', SimpleNamespace(FilePickerFlow=Picker))
    monkeypatch.setitem(sys.modules, 'tasks', SimpleNamespace(read_file_task=object()))
    monkeypatch.setitem(sys.modules, 'utils', SimpleNamespace(spinner_task=spinner))
    method = flow_method('wallet_policy_flow.py', 'ImportWalletPolicyFromMicroSDFlow', 'choose_file')

    def decode(value):
        assert len(value) == 4097
        assert data.tell() == 4097
        raise PolicyResourceError('too large')

    method.__globals__['_decode_policy'] = decode
    states = []
    flow = SimpleNamespace(show_error='error', goto=states.append)
    asyncio.run(method(flow))
    assert states == ['error']
    assert flow.error == 'too large'


@pytest.mark.parametrize('scan_result', ['qr-too-large', 'psbt-too-large'])
def test_qr_import_reports_microsd_fallback(monkeypatch, scan_result):
    class Scanner:
        def __init__(self, **kwargs):
            pass

        async def run(self):
            return scan_result

    monkeypatch.setitem(sys.modules, 'flows', SimpleNamespace(ScanQRFlow=Scanner))
    monkeypatch.setitem(sys.modules, 'data_codecs.qr_type', SimpleNamespace(QRType=SimpleNamespace(QR=1, UR2=2)))
    monkeypatch.setitem(sys.modules, 'foundation', SimpleNamespace(ur=SimpleNamespace(Value=SimpleNamespace(BYTES=1))))
    monkeypatch.setitem(sys.modules, 'errors', SimpleNamespace(Error=SimpleNamespace(
        QR_TOO_LARGE='qr-too-large', PSBT_OVERSIZED='psbt-too-large')))
    states = []
    flow = SimpleNamespace(show_error='error', goto=states.append)
    asyncio.run(flow_method('wallet_policy_flow.py', 'ImportWalletPolicyFromQRFlow', 'scan')(flow))
    assert states == ['error']
    assert 'microSD' in flow.error


@pytest.mark.parametrize('exists, result', [(True, True), (True, False), (False, False)])
def test_policy_menu_verifies_selected_policy(monkeypatch, exists, result):
    policy = object() if exists else None
    settings = object()
    calls = []

    class MockRegistry:
        def __init__(self, actual_settings):
            assert actual_settings is settings

        def get(self, registration_id):
            assert registration_id == 'selected-policy'
            return policy

    class MockVerifyAddressFlow:
        def __init__(self, sig_type, wallet_policy):
            assert sig_type == 'policy'
            assert wallet_policy is policy
            calls.append('verify')

        async def run(self):
            return result

    class MockErrorPage:
        def __init__(self, message):
            assert message == 'Wallet policy was not found.'
            calls.append('missing')

        async def show(self):
            pass

    monkeypatch.setitem(sys.modules, 'common', SimpleNamespace(settings=settings))
    monkeypatch.setitem(sys.modules, 'flows', SimpleNamespace(VerifyAddressFlow=MockVerifyAddressFlow))
    monkeypatch.setitem(sys.modules, 'pages', SimpleNamespace(ErrorPage=MockErrorPage))
    monkeypatch.setattr('wallet_policy.WalletPolicyRegistry', MockRegistry)
    results = []
    flow = SimpleNamespace(registration_id='selected-policy', set_result=results.append)
    asyncio.run(flow_method('wallet_policy_flow.py', 'VerifyWalletPolicyAddressFlow', 'verify')(flow))
    assert results == [result]
    assert calls == ['verify' if exists else 'missing']


@pytest.mark.parametrize('key_count', [1, 2])
def test_policy_import_starts_with_wallet_name_prompt(monkeypatch, key_count):
    class Flow:
        def __init__(self, initial_state, name):
            self.state = initial_state

        def goto(self, state, save_curr=True):
            self.state = state

    monkeypatch.setitem(sys.modules, 'flows', SimpleNamespace(Flow=Flow, SaveToMicroSDFlow=object))
    monkeypatch.setitem(sys.modules, 'common', SimpleNamespace(settings=None))
    # A policy that isn't saved yet.
    monkeypatch.setattr('wallet_policy.WalletPolicyRegistry',
                        lambda settings: SimpleNamespace(find_same=lambda policy: (None, None)))
    module = load_module(MODULES / 'flows' / 'wallet_policy_flow.py')
    policy = SimpleNamespace(keys=[SimpleNamespace(fingerprint="00000000")] * key_count, key_names=[''] * key_count,
                             owned_key_indexes=(0,), policy_id='new')
    flow = module.ImportWalletPolicyFlow(policy)
    asyncio.run(flow.state())
    assert flow.state.__name__ == 'choose_name'


def test_policy_import_can_go_back_from_review_without_external_signers(monkeypatch):
    class Series:
        def __init__(self, *args):
            pass

        async def run(self):
            return False

    monkeypatch.setitem(sys.modules, 'flows', SimpleNamespace(SeriesOfPagesFlow=Series))
    monkeypatch.setitem(sys.modules, 'pages', SimpleNamespace(LongTextPage=object))
    results = []
    flow = SimpleNamespace(policy=SimpleNamespace(format_review_pages=lambda: ['Review']),
                           external_key_indexes=(), back=lambda: results.append('back') or True)
    asyncio.run(flow_method('wallet_policy_flow.py', 'ImportWalletPolicyFlow', 'show_overview')(flow))
    assert results == ['back']


def test_policy_import_can_go_back_from_first_signer_name(monkeypatch):
    class TextInputPage:
        def __init__(self, **kwargs):
            pass

        async def show(self):
            return None

    monkeypatch.setitem(sys.modules, 'microns', SimpleNamespace(Back=None, Checkmark=None))
    monkeypatch.setitem(sys.modules, 'pages', SimpleNamespace(ErrorPage=object, TextInputPage=TextInputPage))
    monkeypatch.setitem(sys.modules, 'policy_display', SimpleNamespace(
        format_fingerprint=lambda value: value, suggested_key_name=lambda policy, index: 'Signer'))
    results = []
    flow = SimpleNamespace(policy=SimpleNamespace(keys=[SimpleNamespace(fingerprint='12345678')]),
                           external_key_indexes=(0,), key_names=[''], key_name_position=0,
                           back=lambda: results.append('back'))
    asyncio.run(flow_method('wallet_policy_flow.py', 'ImportWalletPolicyFlow', 'choose_key_name')(flow))
    assert results == ['back']


@pytest.mark.parametrize('name,response', [
    ('HQ3FM2R2', 'HQ3FM2R2'),
    ('Supplied name', 'Supplied name'),
    ('HQ3FM2R2', 'My wallet'),
    ('HQ3FM2R2', None),
])
@pytest.mark.parametrize('external_keys', [(), (1,)])
def test_policy_name_prompt_preserves_prefill_editing_and_cancel(monkeypatch, name, response, external_keys):
    class TextInputPage:
        def __init__(self, **kwargs):
            assert kwargs['initial_text'] == name

        async def show(self):
            return response

    monkeypatch.setitem(sys.modules, 'microns', SimpleNamespace(Cancel=None, Checkmark=None))
    monkeypatch.setitem(sys.modules, 'pages', SimpleNamespace(TextInputPage=TextInputPage))
    policy = MiniscriptPolicy(name, 'BTC', 'wsh(pk(@0/**))', (KEY_INFO,), (0,))
    states = []
    results = []
    flow = SimpleNamespace(policy=policy, external_key_indexes=external_keys,
                           choose_key_name='signers', show_overview='overview',
                           goto=states.append, set_result=results.append)
    asyncio.run(flow_method('wallet_policy_flow.py', 'ImportWalletPolicyFlow', 'choose_name')(flow))
    if response is None:
        assert results == [False]
        assert states == []
    else:
        assert flow.policy.name == response
        assert flow.policy.policy_id == policy.policy_id
        assert states == ['signers' if external_keys else 'overview']


def policies_from_an_earlier_release():
    # Name, template, and whether one person may count as two signers.
    signer = KEY_INFO.replace(KEY_INFO[-1], '1')
    return [(MiniscriptPolicy(name, 'BTC', template, (KEY_INFO, signer), (0,)), warned) for name, template, warned in (
        ('2 of 3', 'wsh(multi(2,@0/<0;1>/*,@1/<0;1>/*,@1/<2;3>/*))', True),
        ('1 of 3', 'wsh(thresh(1,pk(@0/<0;1>/*),s:pk(@1/<0;1>/*),s:pk(@1/<2;3>/*)))', False),
        ('2 of 2', 'wsh(multi(2,@0/<0;1>/*,@1/<0;1>/*))', False))]


def test_view_details_warns_of_a_repeated_key(monkeypatch):
    shown = []

    class Series:
        def __init__(self, page_type, args):
            shown.append([arg['text'] for arg in args])

        async def run(self):
            return False

    monkeypatch.setitem(sys.modules, 'flows', SimpleNamespace(SeriesOfPagesFlow=Series))
    monkeypatch.setitem(sys.modules, 'pages', SimpleNamespace(ErrorPage=object, LongTextPage=object))
    show_overview = flow_method('wallet_policy_flow.py', 'ViewWalletPolicyFlow', 'show_overview')
    for policy, warned in policies_from_an_earlier_release():
        asyncio.run(show_overview(SimpleNamespace(policy=policy, set_result=lambda result: None)))
        pages = shown.pop()
        assert ['The same key appears more than once' in page for page in pages] == \
            [warned and position == 1 for position in range(len(pages))], policy.name


def test_restore_warns_of_each_policy_with_a_repeated_key(monkeypatch):
    # What do_restore() runs once the settings are restored.
    import policy_display
    import wallet_policy
    policies = policies_from_an_earlier_release()
    shown = []

    class LongTextPage:
        def __init__(self, **kwargs):
            self.text = kwargs['text']

        async def show(self):
            shown.append(self.text)

    settings = object()

    class Registry:
        def __init__(self, given):
            assert given is settings

        def iter_policies(self):
            return iter([policy for policy, _ in policies])

    monkeypatch.setitem(sys.modules, 'common', SimpleNamespace(settings=settings))
    monkeypatch.setitem(sys.modules, 'pages', SimpleNamespace(LongTextPage=LongTextPage))
    monkeypatch.setattr(wallet_policy, 'WalletPolicyRegistry', Registry)
    warn = flow_method('restore_backup_flow.py', 'RestoreBackupFlow', 'warn_of_repeated_keys')
    warn.__globals__['microns'] = SimpleNamespace(Checkmark=None)
    asyncio.run(warn(None))
    assert shown == [policy_display.format_repeated_key_warning(policy) for policy, warned in policies if warned]
    assert len(shown) == 1 and '2 of 3' in shown[0]
