# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Connect Wallet's Extended Public Key entry exports one account's key with the
# SLIP-132 prefix of the chosen address type, by QR code or microSD, and skips the
# receive address check, since the importing wallet is unknown.

import chains
import stash
import trezorcrypto

from data_codecs.qr_type import QRType
from flows.connect_wallet_flow import ConnectWalletFlow
from public_constants import AF_CLASSIC, AF_P2TR, AF_P2WPKH, AF_P2WPKH_P2SH
from utils import str_to_keypath
from wallets.extended_public_key import ExtendedPublicKeyWallet, create_extended_public_key_export
from wallets.sw_wallets import supported_software_wallets

ROOT = trezorcrypto.bip32.from_seed(trezorcrypto.bip39.seed('abandon ' * 11 + 'about', ''), 'secp256k1')


class AbandonSeed:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def derive_path(self, deriv):
        node = ROOT.clone()
        for element in str_to_keypath(0, deriv)[1:]:
            node.derive(element)
        return node


# The BIP44, BIP49, BIP84 and BIP86 account keys of the abandon seed.
EXPECTED = (
    (AF_P2WPKH, 0, 'zpub6rFR7y4Q2AijBEqTUquhVz398htDFrtymD9xYYfG1m4wAcvPhXNfE3EfH1r1ADqtfSdVCToUG868RvUUkgDKf31mGDtKsAYz2oz2AGutZYs'),  # noqa: E501
    (AF_P2WPKH, 1, 'zpub6rFR7y4Q2AijF6Gk1bofHLs1d66hKFamhXWdWBup1Em25wfabZqkDqvaieV63fDQFaYmaatCG7jVNUpUiM2hAMo6SAVHcrUpSnHDpNzucB7'),  # noqa: E501
    (AF_P2WPKH_P2SH, 0, 'ypub6Ww3ibxVfGzLrAH1PNcjyAWenMTbbAosGNB6VvmSEgytSER9azLDWCxoJwW7Ke7icmizBMXrzBx9979FfaHxHcrArf3zbeJJJUZPf663zsP'),  # noqa: E501
    (AF_CLASSIC, 0, 'xpub6BosfCnifzxcFwrSzQiqu2DBVTshkCXacvNsWGYJVVhhawA7d4R5WSWGFNbi8Aw6ZRc1brxMyWMzG3DSSSSoekkudhUd9yLb6qx39T9nMdj'),  # noqa: E501
    (AF_P2TR, 0, 'xpub6BgBgsespWvERF3LHQu6CnqdvfEvtMcQjYrcRzx53QJjSxarj2afYWcLteoGVky7D3UKDP9QyrLprQ3VCECoY49yfdDEHGCtMMj92pReUsQ'),  # noqa: E501
)

original = (stash.SensitiveValues, chains.current_chain)
stash.SensitiveValues = AbandonSeed
chains.current_chain = lambda: chains.get_chain('BTC')
try:
    for addr_type, acct_num, xpub in EXPECTED:
        for export_mode in ('qr', 'microsd'):
            assert create_extended_public_key_export(addr_type=addr_type, acct_num=acct_num,
                                                     export_mode=export_mode) == (xpub, None)
finally:
    stash.SensitiveValues, chains.current_chain = original

assert supported_software_wallets[-1] is ExtendedPublicKeyWallet
assert ExtendedPublicKeyWallet['select_addr_type']
assert [mode['id'] for mode in ExtendedPublicKeyWallet['export_modes']] == ['qr', 'microsd']
assert ExtendedPublicKeyWallet['export_modes'][0]['qr_type'] == QRType.QR


class Flow:
    # States are names here, so the test can see which one comes next.
    complete = 'complete'
    scan_rx_address_intro = 'scan_rx_address_intro'
    show_rx_address_intro = 'show_rx_address_intro'
    is_skip_address_verification_enabled = ConnectWalletFlow.is_skip_address_verification_enabled

    def __init__(self, sw_wallet):
        self.sw_wallet = sw_wallet
        self.state = None

    def goto(self, state, save_curr=True):
        self.state = state


for sw_wallet, expected in ((ExtendedPublicKeyWallet, 'complete'),
                            ({}, 'scan_rx_address_intro'),
                            ({'address_validation_method': 'show_address'}, 'show_rx_address_intro')):
    flow = Flow(sw_wallet)
    ConnectWalletFlow.goto_address_verification_method(flow, save_curr=False)
    assert flow.state == expected, (sw_wallet, flow.state)

return_value.write(b'OK')
