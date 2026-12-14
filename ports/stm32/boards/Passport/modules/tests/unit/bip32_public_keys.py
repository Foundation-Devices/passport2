# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# HD node public keys come from libsecp256k1 rather than trezor-crypto's own point
# multiplication. BIP-32 test vector 1 checks the keys along its whole chain, and the
# parent fingerprints, which hash each parent's public key, so a wrong key at any
# level shows up.

import trezorcrypto
from ubinascii import hexlify as b2a_hex
from ubinascii import unhexlify as a2b_hex

SEED = a2b_hex('000102030405060708090a0b0c0d0e0f')
HARDENED = 0x80000000

# (index, public key, parent fingerprint), from m down to m/0'/1/2'/2/1000000000.
CHAIN = (
    (None, '0339a36013301597daef41fbe593a02cc513d0b55527ec2df1050e2e8ff49c85c2', 0),
    (HARDENED, '035a784662a4a20a65bf6aab9ae98a6c068a81c52e4b032c0fb5400c706cfccc56', 0x3442193e),
    (1, '03501e454bf00751f24b1b489aa925215d66af2234e3891c3b21a52bedb3cd711c', 0x5c1bd648),
    (HARDENED | 2, '0357bfe1e341d01c69fe5654309956cbea516822fba8a601743a012a7896ee8dc2', 0xbef5a2f9),
    (2, '02e8445082a72f29b75ca48748a914df60622a609cacfce8ed0e35804560741d29', 0xee7ab90c),
    (1000000000, '022a471424da5e657499d1ff51cb43c47481a03b1e77f951fe64cec9f5a48f7011', 0xd880d7d8),
)

node = trezorcrypto.bip32.from_seed(SEED, 'secp256k1')
for index, public_key, fingerprint in CHAIN:
    if index is not None:
        node.derive(index)
    assert b2a_hex(node.public_key()).decode() == public_key, (index, node.public_key())
    assert node.fingerprint() == fingerprint, (index, node.fingerprint())

# A non-hardened child from a clone of a node whose public key is already known, as
# derive_from_parent() does for each input, gets the same key.
parent = trezorcrypto.bip32.from_seed(SEED, 'secp256k1')
parent.derive(HARDENED)
parent.public_key()
child = parent.clone()
child.derive(1)
assert b2a_hex(child.public_key()).decode() == CHAIN[2][1]

return_value.write(b'OK')
