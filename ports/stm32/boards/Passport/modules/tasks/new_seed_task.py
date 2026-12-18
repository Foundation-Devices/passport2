# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# new_seed_task.py - Task to create a new random seed

import common
import trezorcrypto
from stash import blank_object
from utils import b2a_hex


async def new_seed_task(on_done, seed_length):
    noise = bytearray(32)
    digest = None
    try:
        # Entropy failures invoke the fatal handler before this call can return.
        common.noise.random_bytes(noise, common.noise.ALL)

        # Hash to mitigate any potential bias in RNG sources
        digest = trezorcrypto.sha256(noise).digest()

        # Math to convert number of words to number of bytes
        seed = digest[0:((seed_length // 3) * 4)]
    finally:
        # The seed is cut from the digest of the noise, so either gives it away.
        blank_object(noise)
        if digest is not None:
            blank_object(digest)

    # print('create_new_wallet_seed(): New seed = {}'.format(b2a_hex(seed)))

    await on_done(seed, None)
