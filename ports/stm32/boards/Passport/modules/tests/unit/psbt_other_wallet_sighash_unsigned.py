# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Another wallet's P2WPKH input asks for SIGHASH_ALL|ANYONECANPAY. It isn't signed yet, and
# carries that wallet's own derivation. Passport signs its own input only, and the other
# wallet's input comes back byte for byte. The PSBT isn't complete, so the microSD flow
# saves it alone, with no final transaction.
#
# Made with embit, testnet: the PSBT of psbt_other_wallet_sighash.py before the other
# wallet signed. Passport's signature is the same, since its input's digest doesn't
# depend on the other input's signature.

import uasyncio
from ubinascii import a2b_base64, unhexlify
from uio import BytesIO
from ustruct import pack

import common
import files
import flows
import history
import stash
from flows.sign_psbt_microsd_flow import SignPsbtMicroSDFlow
from psbt import psbtObject
from psbt_display import format_signed_psbt_message
from public_constants import PSBT_IN_PARTIAL_SIG, PSBT_IN_SIGHASH_TYPE
from serializations import SIGHASH_ALL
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
    'SNJSA4WDAAAAAAEBH0CcAAAAAAAAFgAUkgyn1uZLuQzSp5YjVMhI0lIDhYMBAwSBAAAAIgYCYmezErL/ML/jC2vMTlIe'
    'llFCVHzzK8RfrZvXCncCM48YuGiN8VQAAIABAACAAAAAgAAAAAAAAAAAAAEAUgIAAAABIiIiIiIiIiIiIiIiIiIiIiIi'
    'IiIiIiIiIiIiIiIiIiIAAAAAAP////8BYOoAAAAAAAAWABTQxKPvCemXtumeOX5Rj+PkGhGMoQAAAAABAR9g6gAAAAAA'
    'ABYAFNDEo+8J6Ze26Z45flGP4+QaEYyhIgYC56slN7XUnpcDCargbp5J82zhyf671E7I4NHMoLT5wxkYc8XaClQAAIAB'
    'AACAAAAAgAAAAAAAAAAAAAA='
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


saved = []


class MockSaveToMicroSDFlow:
    def __init__(self, filename=None, write_fn=None, **kwargs):
        self.filename = filename
        self.write_fn = write_fn

    async def run(self):
        saved.append(self.filename)
        self.write_fn(self.filename)
        return True


async def run_test():
    raw = a2b_base64(PSBT_BASE64)
    parsed = psbtObject.read_psbt(BytesIO(raw))
    await parsed.validate()
    parsed.consider_inputs()
    parsed.consider_keys()
    parsed.consider_outputs()
    assert not parsed.presigned_inputs, parsed.presigned_inputs
    assert [label for label, _ in parsed.warnings] == [], parsed.warnings

    signed = []

    async def on_signed(error_msg, error_code):
        signed.append((error_msg, error_code))

    await sign_psbt_task(on_signed, parsed)
    assert signed == [(None, None)], signed
    assert parsed.inputs[0].added_sig is None
    assert parsed.inputs[1].added_sig == (PUBKEY, SIGNATURE)

    out = BytesIO()
    parsed.serialize(out)
    before = maps(raw)
    after = maps(out.getvalue())
    assert len(after) == len(before) == 4
    for index in (0, 1, 3):
        assert after[index] == before[index], index
    assert fields(after[2]) == fields(before[2]) | {field(PSBT_IN_SIGHASH_TYPE, pack('<I', SIGHASH_ALL)),
                                                    field(PSBT_IN_PARTIAL_SIG, SIGNATURE, PUBKEY)}
    assert not parsed.is_complete()

    # The microSD flow saves the PSBT, and no final transaction beside it.
    flow = SignPsbtMicroSDFlow()
    flow.file_path = '/sd/collab.psbt'
    flow.psbt = parsed
    written = {}
    flow.write_psbt_fn = lambda filename: written.update(psbt=filename) or setattr(flow, 'out_fn', filename)
    flow.write_final_fn = lambda filename: written.update(final=filename)
    messages = []

    async def show_signed(msg):
        messages.append(msg)
        return True

    flow.show_signed = show_signed
    await flow.return_psbt()
    assert saved == ['collab-part.psbt'], saved
    assert written == {'psbt': 'collab-part.psbt'}, written
    await flow.show_success()
    assert messages == [format_signed_psbt_message('collab-part.psbt')], messages


async def run_all():
    settings = MemorySettings()
    settings.set('chain', 'TBTC')
    settings.set('xfp', int.from_bytes(XFP, 'little'))
    originals = (common.settings, stash.SensitiveValues, history.OutptValueCache,
                 history.verify_amount, flows.SaveToMicroSDFlow, files.securely_blank_file)
    common.settings = settings
    stash.SensitiveValues = SeedSecrets
    history.OutptValueCache = NoValueCache
    history.verify_amount = lambda *args: None
    flows.SaveToMicroSDFlow = MockSaveToMicroSDFlow
    files.securely_blank_file = lambda path: None
    try:
        await run_test()
    finally:
        (common.settings, stash.SensitiveValues, history.OutptValueCache,
         history.verify_amount, flows.SaveToMicroSDFlow, files.securely_blank_file) = originals


uasyncio.run(run_all())

return_value.write(b'OK')
