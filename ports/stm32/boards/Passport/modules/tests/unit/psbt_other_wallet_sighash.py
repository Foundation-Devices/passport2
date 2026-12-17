# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Another wallet signed its input with SIGHASH_ALL|ANYONECANPAY, and Passport signs the
# other with SIGHASH_ALL, which commits to both inputs whatever type the other uses. The
# other wallet's input comes back as it was, and the final transaction carries both
# signatures, byte for byte the one embit's finalizer writes.
#
# Made with embit, testnet. The other wallet is the BIP39 test vector seed "legal winner
# thank year wave sausage worth useful legal winner thank yellow": its P2WPKH input at
# m/84'/1'/0'/0/0 comes first. Passport is the test vector seed (abandon x11 about), and
# its input pays its P2WPKH key at the same path. The output pays a third wallet. embit
# signed Passport's input with RFC 6979 nonces and no low R grinding, as Passport signs.

import uasyncio
from ubinascii import a2b_base64, unhexlify
from uio import BytesIO

import common
import history
import stash
from psbt import psbtObject
from public_constants import PSBT_IN_PARTIAL_SIG
from tasks.sign_psbt_task import sign_psbt_task


class MemorySettings:
    def __init__(self):
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


SEED = unhexlify('5eb00bbddcf069084889a8ab9155568165f5c453ccb85e70811aaed6f6da5fc1'
                 '9a5ac40b389cd370d086206dec8aa6c43daea6690f20ad3d8d48b2d2ce9e38e4')
XFP = unhexlify('73c5da0a')
PUBKEY = unhexlify('02e7ab2537b5d49e970309aae06e9e49f36ce1c9febbd44ec8e0d1cca0b4f9c319')
SIGNATURE = unhexlify(
    '3045022100b17c8dde5e6f451aaf97f534aa4b9088eea600bcfd8613a6caef7fa4cede007402202328338c741b59'
    '29df9c13e37962530ef33b3f4015c63c1a8b4f460cf814e40701'
)
PSBT_BASE64 = (
    'cHNidP8BAHsCAAAAAqFRHdoFdF2DfbWGx3tLQYc/I4QFid/Ov13/6xLC3qwwAAAAAAD/////0Jj0VP2tZJK0MbAahYL3'
    'js0bLmD/HLvAMry4M0boQwsAAAAAAP////8BuIIBAAAAAAAWABQ9oKR+hY1VFQMorVCszfwtT9sNXAAAAAAAAQBSAgAA'
    'AAEREREREREREREREREREREREREREREREREREREREREREQAAAAAA/////wFAnAAAAAAAABYAFJIMp9bmS7kM0qeWI1TI'
    'SNJSA4WDAAAAAAEBH0CcAAAAAAAAFgAUkgyn1uZLuQzSp5YjVMhI0lIDhYMiAgJiZ7MSsv8wv+MLa8xOUh6WUUJUfPMr'
    'xF+tm9cKdwIzj0cwRAIgGd0/dQXkJTcMIFVNBjhp6AOnsnvxu4BlUxe5T+FoV4oCIGwPU7ZejWmZciKiLLk2zh4wdtUu'
    'DvMRWI3iGxSSE3+QgQEDBIEAAAAiBgJiZ7MSsv8wv+MLa8xOUh6WUUJUfPMrxF+tm9cKdwIzjxi4aI3xVAAAgAEAAIAA'
    'AACAAAAAAAAAAAAAAQBSAgAAAAEiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIgAAAAAA/////wFg6gAAAAAA'
    'ABYAFNDEo+8J6Ze26Z45flGP4+QaEYyhAAAAAAEBH2DqAAAAAAAAFgAU0MSj7wnpl7bpnjl+UY/j5BoRjKEiBgLnqyU3'
    'tdSelwMJquBunknzbOHJ/rvUTsjg0cygtPnDGRhzxdoKVAAAgAEAAIAAAACAAAAAAAAAAAAAAA=='
)
FINAL = unhexlify(
    '02000000000102a1511dda05745d837db586c77b4b41873f23840589dfcebf5dffeb12c2deac300000000000ffff'
    'ffffd098f454fdad6492b431b01a8582f78ecd1b2e60ff1cbbc032bcb83346e8430b0000000000ffffffff01b882'
    '0100000000001600143da0a47e858d55150328ad50accdfc2d4fdb0d5c02473044022019dd3f7505e425370c2055'
    '4d063869e803a7b27bf1bb80655317b94fe168578a02206c0f53b65e8d69997222a22cb936ce1e3076d52e0ef311'
    '588de21b1492137f908121026267b312b2ff30bfe30b6bcc4e521e965142547cf32bc45fad9bd70a7702338f0248'
    '3045022100b17c8dde5e6f451aaf97f534aa4b9088eea600bcfd8613a6caef7fa4cede007402202328338c741b59'
    '29df9c13e37962530ef33b3f4015c63c1a8b4f460cf814e407012102e7ab2537b5d49e970309aae06e9e49f36ce1'
    'c9febbd44ec8e0d1cca0b4f9c31900000000'
)


class SeedSecrets:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def derive_path(self, path, register=True):
        from trezorcrypto import bip32
        from utils import str_to_keypath

        node = bip32.from_seed(SEED, 'secp256k1')
        for index in str_to_keypath(0, path)[1:]:
            node.derive(index)
        return node


class NoValueCache:
    @staticmethod
    def record_amounts(entries):
        pass


def read_compact_size(raw, pos):
    first = raw[pos]
    if first < 0xfd:
        return first, pos + 1
    size = {0xfd: 2, 0xfe: 4, 0xff: 8}[first]
    return int.from_bytes(raw[pos + 1:pos + 1 + size], 'little'), pos + 1 + size


def maps(raw):
    # The global map, then each input's and each output's, as sets of (key, value).
    result = [set()]
    pos = 5
    while pos < len(raw):
        key_len, pos = read_compact_size(raw, pos)
        if not key_len:
            result.append(set())
            continue
        key = raw[pos:pos + key_len]
        value_len, pos = read_compact_size(raw, pos + key_len)
        result[-1].add((key, raw[pos:pos + value_len]))
        pos += value_len
    return result[:-1]


async def run_test():
    raw = a2b_base64(PSBT_BASE64)
    parsed = psbtObject.read_psbt(BytesIO(raw))
    await parsed.validate()
    parsed.consider_inputs()
    parsed.consider_keys()
    parsed.consider_outputs()
    assert parsed.presigned_inputs == {0}, parsed.presigned_inputs

    signed = []

    async def on_signed(error_msg, error_code):
        signed.append((error_msg, error_code))

    await sign_psbt_task(on_signed, parsed)
    assert signed == [(None, None)], signed

    out = BytesIO()
    parsed.serialize(out)
    before = maps(raw)
    after = maps(out.getvalue())
    assert len(after) == len(before) == 4
    for index in (0, 1, 3):
        assert after[index] == before[index], index
    assert before[2] < after[2]
    assert (bytes([PSBT_IN_PARTIAL_SIG]) + PUBKEY, SIGNATURE) in after[2]

    assert parsed.is_complete()
    out = BytesIO()
    parsed.finalize(out)
    assert out.getvalue() == FINAL


async def run_all():
    settings = MemorySettings()
    settings.set('chain', 'TBTC')
    settings.set('xfp', int.from_bytes(XFP, 'little'))
    originals = (common.settings, stash.SensitiveValues, history.OutptValueCache,
                 history.verify_amount)
    common.settings = settings
    stash.SensitiveValues = SeedSecrets
    history.OutptValueCache = NoValueCache
    history.verify_amount = lambda *args: None
    try:
        await run_test()
    finally:
        (common.settings, stash.SensitiveValues, history.OutptValueCache,
         history.verify_amount) = originals


uasyncio.run(run_all())

return_value.write(b'OK')
