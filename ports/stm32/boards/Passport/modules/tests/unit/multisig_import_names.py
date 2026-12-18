# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# An imported multisig wallet's name is shown as Passport stores it. The fonts draw
# only printable ASCII, and anything else as nothing, so a name with other characters
# is refused. Runs of spaces are kept as one.

import common
import passport
import stash
import trezorcrypto
import uasyncio as asyncio

import chains
from multisig_wallet import MultisigWallet
from public_constants import AF_P2SH
from utils import xfp2str, str_to_keypath

H = 0x80000000
BIP48 = [48 | H, 0 | H, 0 | H, 2 | H]
btc = chains.get_chain('BTC')


def root(seed_byte):
    return trezorcrypto.bip32.from_seed(bytes([seed_byte]) * 32, 'secp256k1')


def derive(node, path):
    node = node.clone()
    for element in path:
        node.derive(element)
    return node


MINE = root(1)


class Settings:
    def get(self, key, default=None):
        return MINE.my_fingerprint() if key == 'xfp' else default


class OwnSeed:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def derive_path(self, deriv):
        return derive(MINE, str_to_keypath(0, deriv)[1:])


KEYS = ['[%s/48h/0h/0h/2h]%s/<0;1>/*' % (xfp2str(node.my_fingerprint()).lower(),
                                         btc.serialize_public(derive(node, BIP48), AF_P2SH))
        for node in (root(2), root(3), MINE)]
DESCRIPTOR = 'wsh(sortedmulti(2,%s))' % ','.join(KEYS)


async def imported(name):
    return (await MultisigWallet.from_file('Name: %s\n%s' % (name, DESCRIPTOR))).name


async def run_tests():
    assert await imported('Vault B') == 'Vault B'
    assert await imported('Vault  \t B') == 'Vault B'
    assert await imported('') == '2-of-3'
    # A Cyrillic letter, a zero-width space and a control character.
    for name in ('Vault \u0412', 'Vault\u200b', 'Vault\x1bB'):
        try:
            await imported(name)
        except AssertionError as exc:
            assert 'Name must be ASCII' in str(exc), str(exc)
        else:
            raise AssertionError('name accepted: %r' % name)


originals = common.settings, common.noise, stash.SensitiveValues, stash.get_passphrase
try:
    common.settings = Settings()
    # Import gives each wallet a random ID. Unit tests run without main.py setting this.
    common.noise = passport.Noise()
    stash.SensitiveValues = OwnSeed
    stash.get_passphrase = lambda: ''
    asyncio.run(run_tests())
finally:
    common.settings, common.noise, stash.SensitiveValues, stash.get_passphrase = originals

return_value.write(b'OK')
