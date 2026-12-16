# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# extended_public_key.py - An account's extended public key on its own, for wallets
# and tools Passport has no pairing for.
#

import chains
import stash
from data_codecs.qr_type import QRType
from .utils import get_bip_num_from_addr_type


def create_extended_public_key_export(sw_wallet=None,
                                      addr_type=None,
                                      acct_num=0,
                                      multisig=False,
                                      legacy=False,
                                      export_mode='qr',
                                      qr_type=None):
    # As those tools expect it: the account key with the SLIP-132 prefix of its
    # address type, such as zpub for Segwit or ypub for Wrapped Segwit.
    chain = chains.current_chain()
    path = "{}'/{}'/{}'".format(get_bip_num_from_addr_type(addr_type, False), chain.b44_cointype, acct_num)
    with stash.SensitiveValues() as sv:
        xpub = chain.serialize_public(sv.derive_path(path), addr_type)
    return (xpub, None)


ExtendedPublicKeyWallet = {
    'label': 'Extended Public Key',
    'sig_types': [
        {'id': 'single-sig', 'label': 'Single-sig', 'addr_type': None,
         'create_wallet': create_extended_public_key_export},
    ],
    'select_addr_type': True,
    'export_modes': [
        {'id': 'qr', 'label': 'QR Code', 'qr_type': QRType.QR},
        {'id': 'microsd', 'label': 'microSD', 'filename_pattern': '{xfp}-account-{acct}-xpub.txt', 'ext': '.txt'},
    ],
    # The wallet that imports the key is unknown, so there is no address to compare with.
    'skip_address_validation': True,
    'custom_text': {
        'pairing_qr': "Next, scan this account's extended public key into your wallet.",
        'pairing_microsd': "Next, Passport will save this account's extended public key to a .txt file "
                           "on your microSD card.",
        'connection_complete': 'Extended public key exported',
    },
}
