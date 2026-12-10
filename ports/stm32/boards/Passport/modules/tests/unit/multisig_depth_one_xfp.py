# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A depth-one xpub, like BIP-45's m/45', records its parent's fingerprint, which
# is the master's. So the fingerprint listed for a cosigner is checked there, in
# the byte order Passport uses for fingerprints.

import chains
import trezorcrypto

from multisig_wallet import MultisigWallet
from public_constants import AF_P2SH
from utils import xfp2str

DERIVATION = "m/45'"


def cosigner(seed_byte):
    seed = trezorcrypto.bip39.seed(trezorcrypto.bip39.from_data(bytes([seed_byte]) * 16), '')
    node = trezorcrypto.bip32.from_seed(seed, 'secp256k1')
    xfp = node.my_fingerprint()
    node.derive(0x80000000 | 45)
    return xfp, chains.get_chain('BTC').serialize_public(node, AF_P2SH)


def add(xpubs, xfp, xpub):
    return MultisigWallet.check_xpub(xfp, xpub, DERIVATION, 'BTC', 0, xpubs)


xfp_a, xpub_a = cosigner(1)
xfp_b, xpub_b = cosigner(2)

# Listed under its own fingerprint: accepted, and kept as listed.
xpubs = []
add(xpubs, xfp_a, xpub_a)
add(xpubs, xfp_b, xpub_b)
assert [xfp2str(xfp) for xfp, _, _ in xpubs] == [xfp2str(xfp_a), xfp2str(xfp_b)], xpubs

# Listed under another one: refused.
try:
    add([], xfp_b, xpub_a)
except AssertionError as exc:
    assert 'xfp depth=1 wrong' in str(exc), str(exc)
else:
    raise AssertionError('a wrong fingerprint was accepted at depth 1')

return_value.write(b'OK')
