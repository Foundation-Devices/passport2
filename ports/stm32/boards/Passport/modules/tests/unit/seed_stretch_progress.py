# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Every seed session turns the words into the seed with 2048 rounds of HMAC-SHA512.
# A spinner keeps turning through them, and the seed is unchanged.

from ubinascii import unhexlify

import progress
import trezorcrypto
from stash import SecretStash

# BIP39 test vector: 'abandon' x 11 + 'about', no passphrase.
SEED = unhexlify('5eb00bbddcf069084889a8ab9155568165f5c453ccb85e70811aaed6f6da5fc1'
                 '9a5ac40b389cd370d086206dec8aa6c43daea6690f20ad3d8d48b2d2ce9e38e4')

refreshes = []
original = progress.refresh
try:
    progress.refresh = lambda: refreshes.append(1)
    mode, _raw, node = SecretStash.decode(SecretStash.encode(seed_bits=bytes(16)))
finally:
    progress.refresh = original

assert mode == 'words', mode
# Before the first round and after every 128.
assert len(refreshes) == 17, len(refreshes)
expected = trezorcrypto.bip32.from_seed(SEED, 'secp256k1')
assert node.private_key() == expected.private_key()
assert node.chain_code() == expected.chain_code()

return_value.write(b'OK')
