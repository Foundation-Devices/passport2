# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# get_seed_words_task.py - Task to get the seed words of the current wallet.

import stash
from errors import Error
from utils import get_words_from_seed


async def get_seed_words_task(on_done):
    try:
        with stash.SensitiveValues() as sv:
            if sv.mode != 'words':
                await on_done(None, Error.NOT_BIP39_MODE)
                return

            (words, error) = get_words_from_seed(sv.raw)

            await on_done(words, error)

    except Exception as e:
        # print('get_seed_words_task(): Exception: {}'.format(e))
        # Unable to read seed!
        await on_done(None, '{}'.format(e))
