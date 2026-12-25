# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A seed stored as an extended private key has no words, so it can't take a passphrase.
# Applying one is refused before anything changes, and the seed still opens afterwards.

import common
import stash
import trezorcrypto
import uasyncio as asyncio

from errors import Error
from ext_settings import ExtSettings
from tasks import apply_passphrase_task

WORDS = stash.SecretStash.encode(seed_bits=bytes(16))
XPRV = stash.SecretStash.encode(xprv=trezorcrypto.bip32.from_seed(bytes(range(64)), 'secp256k1'))
MASTER = stash.SecretStash.encode(master_secret=bytes(range(32)))


class Seed:
    def __init__(self, secret):
        self.secret = secret
        self.fetched = []

    def is_secret_blank(self):
        return False

    def fetch(self):
        self.fetched.append(bytearray(self.secret))
        return self.fetched[-1]


def apply(passphrase):
    errors = []

    async def on_done(error):
        errors.append(error)

    asyncio.run(apply_passphrase_task(on_done, passphrase))
    assert len(errors) == 1
    return errors[0]


def root_fingerprint():
    with stash.SensitiveValues() as sv:
        return sv.get_xfp()


def use(secret):
    common.pa = Seed(secret)
    stash.clear_passphrase()
    stash.bip39_hash = ''
    return root_fingerprint()


originals = (common.settings, common.pa)
try:
    common.settings = ExtSettings(slots=[], slot_size=8192)
    for secret in (XPRV, MASTER):
        xfp = use(secret)
        assert not stash.has_seed_words()
        assert apply('one') is Error.NOT_BIP39_MODE
        assert stash.get_passphrase() == '' and stash.bip39_hash == ''
        assert root_fingerprint() == xfp

        # Clearing always works.
        assert apply('') is None
        assert root_fingerprint() == xfp

    xfp = use(WORDS)
    assert stash.has_seed_words()
    assert not any(common.pa.fetched[-1])
    assert apply('one') is None
    assert stash.get_passphrase() == 'one' and root_fingerprint() != xfp
    assert apply('') is None
    assert root_fingerprint() == xfp
finally:
    stash.bip39_hash = ''
    common.settings, common.pa = originals

return_value.write(b'OK')
