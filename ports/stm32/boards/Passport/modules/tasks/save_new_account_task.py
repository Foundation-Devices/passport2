# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# save_new_account_task.py - Task to save a new account

from utils import get_accounts


async def save_new_account_task(on_done, account_num, account_name):
    from common import settings

    xfp = settings.get('xfp')
    accounts = get_accounts() + [{'name': account_name, 'acct_num': account_num, 'xfp': xfp}]
    await on_done(settings.save_value('accounts', accounts))
