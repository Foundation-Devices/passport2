# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A seed can have up to 20 accounts, Primary included whether or not it was saved. A 21st
# is refused with a message that names the limit and says what to do.

import common
import uasyncio as asyncio
from flows import new_account_flow
from flows.new_account_flow import NewAccountFlow

XFP = 0x0A5DC573


class Settings:
    def __init__(self, acct_nums):
        self.values = {'xfp': XFP,
                       'accounts': [{'name': 'Account {}'.format(n), 'acct_num': n, 'xfp': XFP} for n in acct_nums]}

    def get(self, key, default=None):
        return self.values.get(key, default)


class ErrorPage:
    shown = []

    def __init__(self, text=None, **kwargs):
        self.text = text

    async def show(self):
        ErrorPage.shown.append(self.text)


def first_step(acct_nums):
    common.settings = new_account_flow.settings = Settings(acct_nums)
    return NewAccountFlow()


async def run_tests():
    original = common.settings, new_account_flow.settings, new_account_flow.ErrorPage
    try:
        # Primary not saved: 18 more make 19 accounts, so a 20th can be added; 19 more make 20.
        assert first_step(range(1, 19)).state.__name__ == 'enter_account_num'
        assert first_step(range(1, 20)).state.__name__ == 'show_account_limit_message'

        # Primary saved, after a rename.
        assert first_step(range(0, 19)).state.__name__ == 'enter_account_num'
        flow = first_step(range(0, 20))
        assert flow.state.__name__ == 'show_account_limit_message'

        new_account_flow.ErrorPage = ErrorPage
        await flow.show_account_limit_message()
        assert ErrorPage.shown == ['You\'ve reached the limit of 20 accounts. Delete an account to add another.']
        assert flow.result is False

        return_value.write(b'OK')
    finally:
        common.settings, new_account_flow.settings, new_account_flow.ErrorPage = original


asyncio.run(run_tests())
