# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Creating and renaming an account check its name the same way. A name that is empty
# once trimmed shows the page again, and the name of another account on the same seed
# is refused, Primary's too before it's saved. A renamed account may keep its own name.

import common
import uasyncio as asyncio

import flows.new_account_flow as new_account_module
import flows.rename_account_flow as rename_account_module
from constants import DEFAULT_ACCOUNT_ENTRY

XFP = 0x0D5CC573
accounts = []
answers = []
errors = []


class Settings:
    def get(self, key, default=None):
        if key == 'xfp':
            return XFP
        return list(accounts) if key == 'accounts' else default


class TextInputPage:
    def __init__(self, **kwargs):
        pass

    async def show(self):
        return answers.pop(0)


class ErrorPage:
    def __init__(self, text=None, **kwargs):
        errors.append(text)

    async def show(self):
        return True


class Flow:
    save_account = do_rename = 'saved'

    def __init__(self, account=None):
        self.account = account
        self.account_name = self.new_account_name = self.state = None

    def goto(self, state):
        self.state = state

    def back(self):
        pass


def refused(acct_num, name):
    return 'Account ##{} already exists with the name "{}".'.format(acct_num, name)


async def check(state, account, answer, name=None, error=None):
    flow = Flow(account)
    answers.append(answer)
    await state(flow)
    assert errors == ([error] if error else []), errors
    errors.clear()
    assert flow.state == ('saved' if name else None), (answer, flow.state)
    if name:
        assert name in (flow.account_name, flow.new_account_name), (answer, name)


async def run_tests():
    savings = {'name': 'Savings', 'acct_num': 1, 'xfp': XFP}
    accounts.extend([savings,
                     {'name': 'Spending', 'acct_num': 2, 'xfp': XFP},
                     {'name': 'Vault', 'acct_num': 1, 'xfp': XFP + 1}])

    for state, account in ((new_account_module.NewAccountFlow.enter_account_name, None),
                           (rename_account_module.RenameAccountFlow.ask_for_name, savings)):
        await check(state, account, '   ')
        await check(state, account, 'Spending', error=refused(2, 'Spending'))
        await check(state, account, 'Primary', error=refused(0, 'Primary'))
        await check(state, account, ' Travel ', name='Travel')
        # Another seed's account name is free.
        await check(state, account, 'Vault', name='Vault')
    await check(new_account_module.NewAccountFlow.enter_account_name, None, 'Savings', error=refused(1, 'Savings'))

    rename = rename_account_module.RenameAccountFlow.ask_for_name
    await check(rename, savings, 'Savings', name='Savings')
    await check(rename, DEFAULT_ACCOUNT_ENTRY, 'Primary', name='Primary')
    # Once account 0 is saved under another name, Primary is free.
    accounts.append({'name': 'Main', 'acct_num': 0, 'xfp': XFP})
    await check(rename, savings, 'Primary', name='Primary')
    await check(rename, savings, 'Main', error=refused(0, 'Main'))


modules = (new_account_module, rename_account_module)
originals = [(module.TextInputPage, module.ErrorPage) for module in modules]
original_settings = common.settings, new_account_module.settings
try:
    for module in modules:
        module.TextInputPage, module.ErrorPage = TextInputPage, ErrorPage
    common.settings = new_account_module.settings = Settings()
    asyncio.run(run_tests())
finally:
    for module, (text_input_page, error_page) in zip(modules, originals):
        module.TextInputPage, module.ErrorPage = text_input_page, error_page
    common.settings, new_account_module.settings = original_settings

return_value.write(b'OK')
