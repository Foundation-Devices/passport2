# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A multisig config's commented-out lines are ignored, except a derivation path, and a
# second Name, Policy or Format line is refused rather than replacing the first.

import common
import passport
import stash
import trezorcrypto
import uasyncio as asyncio

import chains
from multisig_wallet import MultisigWallet
from public_constants import AF_P2SH, AF_P2WSH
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


DESCRIPTOR_KEYS = ['[%s/48h/0h/0h/2h]%s/<0;1>/*' % (xfp2str(node.my_fingerprint()).lower(),
                                                    btc.serialize_public(derive(node, BIP48), AF_P2SH))
                   for node in (root(2), root(3), MINE)]
DESCRIPTOR = 'wsh(sortedmulti(2,%s))' % ','.join(DESCRIPTOR_KEYS)


PATH = "Derivation: m/48'/0'/0'/2'"
KEYS = ['%s: %s' % (xfp2str(node.my_fingerprint()), btc.serialize_public(derive(node, BIP48), AF_P2SH))
        for node in (root(2), root(3), MINE)]
OTHER_KEY = '%s: %s' % (xfp2str(root(4).my_fingerprint()), btc.serialize_public(derive(root(4), BIP48), AF_P2SH))
SETTINGS = ['Name: Vault', 'Policy: 2 of 3', 'Format: P2WSH']


async def imported(*lines):
    wallet = await MultisigWallet.from_file('\n'.join(lines))
    return wallet.name, wallet.M, wallet.N, wallet.addr_fmt


async def refused(error, *lines):
    try:
        await imported(*lines)
    except AssertionError as exc:
        assert error in str(exc), str(exc)
    else:
        raise AssertionError('config accepted: %r' % (lines,))


async def run_tests():
    vault = 'Vault', 2, 3, AF_P2WSH
    config = SETTINGS + [PATH] + KEYS
    assert await imported(*config) == vault

    # Commented-out settings and keys change nothing, before or after the real ones.
    for comment in ('# Name: Other', '#Policy: 1 of 3', '# Format: P2SH', '  # policy: 1 of 3',
                    '# ' + OTHER_KEY, '#' + OTHER_KEY, '  #1 ' + OTHER_KEY.split(': ')[1],
                    '# https://example.com/config', '# Exported by a wallet', '#'):
        assert await imported(comment, *config) == vault, comment
        assert await imported(*(config + [comment])) == vault, comment

    # They don't fill in for a missing one either: without a policy, all the keys sign.
    assert await imported('# Policy: 1 of 3', SETTINGS[0], SETTINGS[2], PATH, *KEYS) == ('Vault', 3, 3, AF_P2WSH)

    # Some wallets give the derivation path in a comment.
    for comment in ('# ' + PATH, '#' + PATH.lower()):
        assert await imported(*(SETTINGS + [comment] + KEYS)) == vault

    # Each key can have its own Derivation line.
    lines = list(SETTINGS)
    for key in KEYS:
        lines += [PATH, key]
    assert await imported(*lines) == vault

    # A second setting is refused, wherever it is, and even if it says the same.
    for line in ('Name: Other', 'Policy: 1 of 3', 'Format: P2SH') + tuple(SETTINGS):
        error = 'More than one %s line' % line.split(':')[0]
        await refused(error, line, *config)
        await refused(error, line.upper(), *config)
        await refused(error, *(config + [line]))

    # A descriptor may come with one Name line.
    assert (await imported('Name: Vault', '# Name: Other', DESCRIPTOR))[0] == 'Vault'
    await refused('More than one Name line', 'Name: Vault', DESCRIPTOR, 'Name: Other')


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
