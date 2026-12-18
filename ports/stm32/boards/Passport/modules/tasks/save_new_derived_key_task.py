# SPDX-FileCopyrightText: © 2023 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# save_new_derived_key_task.py - Task to save a new derived key


async def save_new_derived_key_task(on_done, index, key_name, key_tn, xfp):
    from common import settings
    from utils import get_derived_keys

    keys = get_derived_keys() + [{'name': key_name,
                                  'index': index,
                                  'tn': key_tn,
                                  'xfp': xfp,
                                  'hidden': False}]
    await on_done(settings.save_value('derived_keys', keys))
