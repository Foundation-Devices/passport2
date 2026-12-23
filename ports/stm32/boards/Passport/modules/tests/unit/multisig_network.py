# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The multisig overview, shown on import and in the wallet's details, names the
# network, so a testnet wallet doesn't pass for a mainnet one, and lists each
# cosigner's fingerprint, so a swapped cosigner is seen.

import common

from multisig_wallet import MultisigWallet
from public_constants import AF_P2WSH

DERIVATION = "m/48'/1'/0'/2'"


class NoSavedWallets:
    def get(self, key, default=None):
        return default


def overview(chain_type):
    keys = [(xfp, DERIVATION, 'xpub-{:08x}'.format(xfp)) for xfp in (0x11111111, 0x22222222)]
    wallet = MultisigWallet('Vault', (2, 2), keys, -1, addr_fmt=AF_P2WSH, chain_type=chain_type)
    text, _ = wallet.format_overview(importing=False)
    return text


original_settings = common.settings
try:
    common.settings = NoSavedWallets()

    testnet = overview('TBTC')
    assert 'Network' in testnet, testnet
    assert '\nBitcoin Testnet\n' in testnet, testnet

    assert ' Cosigners#\n11111111\n22222222\n' in testnet, testnet

    mainnet = overview('BTC')
    assert 'Network' in mainnet, mainnet
    assert '\nBitcoin\n' in mainnet, mainnet
    assert 'Testnet' not in mainnet, mainnet
finally:
    common.settings = original_settings

return_value.write(b'OK')
