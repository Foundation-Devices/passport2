# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Another wallet's input that spends a Taproot leaf, beside one of Passport's. Passport
# signs its own input only. The other wallet's input comes back byte for byte as it was,
# with no sighash type added, and so do the outputs' fields.
#
# Made with embit. The other wallet's input, and its two outputs, are those of the Liana
# Taproot PSBT in wallet_policy_taproot_signing.py, which names none of Passport's keys.
# Passport is the BIP39 test vector seed (abandon x11 about), testnet: its input pays its
# P2WPKH key at m/84'/1'/0'/0/0, and a third output pays a third wallet. SIGNATURE is the
# one embit makes for Passport's input, with RFC 6979 nonces, as Passport signs.

import uasyncio
from ubinascii import a2b_base64, unhexlify
from uio import BytesIO
from ustruct import pack

import common
import history
import stash
from psbt import psbtObject
from public_constants import PSBT_IN_PARTIAL_SIG, PSBT_IN_SIGHASH_TYPE
from serializations import SIGHASH_ALL
from tasks.sign_psbt_task import sign_psbt_task
from tasks.validate_psbt_task import validate_psbt_task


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
SIGNATURE = unhexlify('3044022042690082154752f2653f50761706eda316b279e5edd4d93216d58882ce3d8dab'
                      '02202c92c1cbf1c19cfafa31458ddec71f79cd1b8ff2fe472a35e2f9d31ecf0d7c8101')
PSBT_BASE64 = (
    'cHNidP8BAMUCAAAAAkAStJTuSl0hOn+ezyQ/Y5U+10XLZ23DjkRX0xfEtx1jAAAAAAD9////TM0rWJammQVrMLJDBwRS'
    'Im1THRP0l7mOk1IZR40WvQMAAAAAAP3///8DgDgBAAAAAAAWABQx1S1VIr9CLfMY4ZM6KNV1BtS6bjhKAAAAAAAAIlEg'
    'NPQ7ersmojpKtVvAoGt98QdWE90wVns20tw9nyv2LJyAuwAAAAAAABYAFKCtHIgDBgNyWRoh/rhBgiziyTTfAAAAAAAB'
    'ASughgEAAAAAACJRIDWnoAAv4P4QLNCKK0AXtR28fOpPXUKHjCW1MP9OLMe2QhXAMmcl1WCWqQht9qyqhl9ovfrvx3ZT'
    'bMiW2RhYMB4DF6ShbeVBkLU/6Uw5c7dirlGZ3dBg+S1Ev3fUgt77gyOgb0cgWqJDP0diEZqtxtkMYt/npv5XqNomu69n'
    'Hdh2515OO/2sIDPy0AVvtVLXhfYbJaNEJiVp7iWxU4Et/waTytVUY2u3ulKcwEIVwDJnJdVglqkIbfasqoZfaL3678d2'
    'U2zIltkYWDAeAxek2SYHRi7iqb5vmLuEfuU8Lgz9fJb+qBtWfEiO+UDiWF8oIPHIOtAhrFp/A9nxgxzfL0o2MCDT/yN/'
    'V3+/98hyAXcDrQN0zQCywCEWWqJDP0diEZqtxtkMYt/npv5XqNomu69nHdh2515OO/09AdkmB0Yu4qm+b5i7hH7lPC4M'
    '/XyW/qgbVnxIjvlA4lhfcTSMijAAAIABAACAAAAAgAIAAIAAAAAAAAAAACEWM/LQBW+1UteF9hslo0QmJWnuJbFTgS3/'
    'BpPK1VRja7c9AdkmB0Yu4qm+b5i7hH7lPC4M/XyW/qgbVnxIjvlA4lhfDrznGjAAAIABAACAAAAAgAIAAIAAAAAAAAAA'
    'ACEW8cg60CGsWn8D2fGDHN8vSjYwINP/I39Xf7/3yHIBdwM9AaFt5UGQtT/pTDlzt2KuUZnd0GD5LUS/d9SC3vuDI6Bv'
    'cTSMijAAAIABAACAAAAAgAIAAIACAAAAAAAAAAEXIDJnJdVglqkIbfasqoZfaL3678d2U2zIltkYWDAeAxekARggl7g0'
    'M3YoKJif+PCM6Qb3IgZGMnfshNDwWY06R594LKoAAQBSAgAAAAECAgICAgICAgICAgICAgICAgICAgICAgICAgICAgIC'
    'AgAAAAAA/////wFQwwAAAAAAABYAFNDEo+8J6Ze26Z45flGP4+QaEYyhAAAAAAEBH1DDAAAAAAAAFgAU0MSj7wnpl7bp'
    'njl+UY/j5BoRjKEiBgLnqyU3tdSelwMJquBunknzbOHJ/rvUTsjg0cygtPnDGRhzxdoKVAAAgAEAAIAAAACAAAAAAAAA'
    'AAAAAQZzAcBGIB8+Hh2j+GPeucxIGbJpwxX6hUtaITXmkWWr55IlvTE1rCBPEh36KOmhuAyoYp31hxkTj1NYHLIcFuGB'
    'DV38NpULx7pSnAHAJyDwqbwOE/aWRape+HQIItNrmMq3tjA7Y9AezrNxCrzV8a0DdM0AsgABBSD4L2td/XWmN/c1IrKq'
    'YpG+bANHhv84b0oRZI6COZtXhyEHHz4eHaP4Y965zEgZsmnDFfqFS1ohNeaRZavnkiW9MTU9ASUPkqFv6fSupXk4bVzN'
    'CvlUS/gcGNPQY0CuyppvYnlIcTSMijAAAIABAACAAAAAgAIAAIABAAAAAAAAACEHTxId+ijpobgMqGKd9YcZE49TWByy'
    'HBbhgQ1d/DaVC8c9ASUPkqFv6fSupXk4bVzNCvlUS/gcGNPQY0CuyppvYnlIDrznGjAAAIABAACAAAAAgAIAAIABAAAA'
    'AAAAACEH8Km8DhP2lkWqXvh0CCLTa5jKt7YwO2PQHs6zcQq81fE9AVfCgIpjNH/Aw2AjtD1BsQCuB8X+XGdfujN3OvXn'
    'YfRqcTSMijAAAIABAACAAAAAgAIAAIADAAAAAAAAAAEGcwHARiAfPh4do/hj3rnMSBmyacMV+oVLWiE15pFlq+eSJb0x'
    'NawgTxId+ijpobgMqGKd9YcZE49TWByyHBbhgQ1d/DaVC8e6UpwBwCcg8Km8DhP2lkWqXvh0CCLTa5jKt7YwO2PQHs6z'
    'cQq81fGtA3TNALIAAA=='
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
    # The global map, then each input's and each output's, byte for byte.
    result = []
    start = pos = 5
    while pos < len(raw):
        key_len, pos = read_compact_size(raw, pos)
        if not key_len:
            result.append(raw[start:pos])
            start = pos
            continue
        value_len, pos = read_compact_size(raw, pos + key_len)
        pos += value_len
    return result


def fields(map_raw):
    # One map's fields, as a set of (key, value).
    result = set()
    pos = 0
    while map_raw[pos]:
        key_len, pos = read_compact_size(map_raw, pos)
        key = map_raw[pos:pos + key_len]
        value_len, pos = read_compact_size(map_raw, pos + key_len)
        result.add((key, map_raw[pos:pos + value_len]))
        pos += value_len
    return result


def field(key_type, value, key=b''):
    return bytes([key_type]) + key, value


async def run_test():
    raw = a2b_base64(PSBT_BASE64)
    parsed = psbtObject.read_psbt(BytesIO(raw))
    await parsed.validate()
    parsed.find_multisig_wallet()
    validated = []

    async def on_validated(psbt, error_msg, error_code):
        validated.append((psbt, error_msg, error_code))

    await validate_psbt_task(on_validated, len(raw), parsed)
    assert validated == [(parsed, None, None)], validated
    # The other wallet's amount is only what the PSBT says.
    assert not parsed.fee_is_verified

    signed = []

    async def on_signed(error_msg, error_code):
        signed.append((error_msg, error_code))

    await sign_psbt_task(on_signed, parsed)
    assert signed == [(None, None)], signed
    assert not parsed.is_complete()

    out = BytesIO()
    parsed.serialize(out)
    before = maps(raw)
    after = maps(out.getvalue())
    assert len(after) == len(before) == 6
    assert after[1] == before[1]
    assert fields(after[2]) == fields(before[2]) | {field(PSBT_IN_SIGHASH_TYPE, pack('<I', SIGHASH_ALL)),
                                                    field(PSBT_IN_PARTIAL_SIG, SIGNATURE, PUBKEY)}
    for index in (0, 3, 4, 5):
        assert fields(after[index]) == fields(before[index]), index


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
