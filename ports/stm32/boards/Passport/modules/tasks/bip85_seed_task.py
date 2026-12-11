# SPDX-FileCopyrightText: © 2023 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# bip85_seed_task.py - Task to create a new seed using BIP 85


async def bip85_24_word_seed_task(on_done, index):
    await bip85_seed_task(on_done, 24, index)


async def bip85_12_word_seed_task(on_done, index):
    await bip85_seed_task(on_done, 12, index)


async def bip85_24_word_seed_xfp_task(on_done, index):
    await bip85_seed_xfp_task(on_done, 24, index)


async def bip85_12_word_seed_xfp_task(on_done, index):
    await bip85_seed_xfp_task(on_done, 12, index)


def bip85_seed(num_words, index):
    from trezorcrypto import hmac
    from utils import get_width_from_num_words
    import stash

    path = "m/83696968'/39'/0'/{}'/{}'".format(num_words, index)
    width = get_width_from_num_words(num_words)
    key = None
    entropy = None
    try:
        with stash.SensitiveValues() as sv:
            key = sv.derive_path(path).private_key()
            entropy = hmac(512, 'bip-entropy-from-k', key).digest()
        return entropy[0:width]
    finally:
        # The session wipes the derived node, but not these copies: its key, and the
        # whole digest the seed is cut from.
        if key is not None:
            stash.blank_object(key)
        if entropy is not None:
            stash.blank_object(entropy)


async def bip85_seed_task(on_done, num_words, index):
    await on_done({'priv': bip85_seed(num_words, index)}, None)


def bip85_seed_xfp(num_words, index):
    # The master fingerprint a wallet shows for the child seed's words, which carry
    # no passphrase.
    from stash import SecretStash, SensitiveValues, blank_object

    seed = None
    secret = None
    try:
        seed = bip85_seed(num_words, index)
        secret = SecretStash.encode(seed_bits=seed)
        with SensitiveValues(secret=secret, for_backup=True) as sv:
            return sv.get_xfp()
    finally:
        # Whichever was made before a failure, such as running out of memory.
        if seed is not None:
            blank_object(seed)
        if secret is not None:
            blank_object(secret)


async def bip85_seed_xfp_task(on_done, num_words, index):
    # The spinner waits for on_done, so a failure has to be reported through it too.
    try:
        xfp = bip85_seed_xfp(num_words, index)
    except Exception as e:
        await on_done(None, '{}'.format(e) or e.__class__.__name__)
        return
    await on_done(xfp, None)
