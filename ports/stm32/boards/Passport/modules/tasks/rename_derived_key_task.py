# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# rename_derived_key_task.py - Task to rename a derived key

from utils import get_derived_keys


async def rename_derived_key_task(on_done, key, new_name):
    from common import settings

    keys = [k for k in get_derived_keys() if k != key]
    error = settings.save_value('derived_keys', keys + [dict(key, name=new_name)])
    if error is None:
        key['name'] = new_name

    await on_done(error)
