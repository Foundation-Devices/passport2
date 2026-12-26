# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A multisig PSBT that Passport has signed already, opened again. Passport has nothing left
# to sign, and the review shows the registered wallet's change as change, with the same
# check of its address index, as it did before signing. For a wallet that isn't registered
# the PSBT is still accepted, and the change shows as a payment. CASE comes from
# test_unit.py.
#
# Made with embit, testnet. The wallet is a 2-of-2 P2WSH of the BIP39 test vector seeds
# "abandon x11 about" (Passport) and "legal winner thank year wave sausage worth useful
# legal winner thank yellow", at m/48'/1'/0'/2'. Its input is at .../0/7, and Passport has
# signed it. The first output pays another wallet and the second is the change, at .../1/3
# in SIGNED_PSBT and at .../1/2147483647 in FAR_CHANGE_PSBT.

import uasyncio
from ubinascii import a2b_base64, unhexlify
from uio import BytesIO

import common
import history
import stash
from multisig_wallet import MultisigWallet
from psbt import psbtObject
from public_constants import AF_P2WSH
from registration_mac import RegistrationKey
from tasks.double_check_psbt_change_task import double_check_psbt_change_task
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
XFP = int.from_bytes(unhexlify('73c5da0a'), 'little')
XPUBS = (
    (XFP, "m/48'/1'/0'/2'",
     'tpubDFH9dgzveyD8zTbPUFuLrGmCydNvxehyNdUXKJAQN8x4aZ4j6UZqGfnqFrD4NqyaTVGKbvEW54tsvPTK2UoSbCC1PJY8iCNiwTL3RWZEheQ'),
    (int.from_bytes(unhexlify('b8688df1'), 'little'), "m/48'/1'/0'/2'",
     'tpubDEfobrrtptRTbKf4gysDhoabneABDTAcdj3Vbn4XwPsLE2pmqpizSPRG6zHsbAMuiSgWmWPsYCLHTKTPpyrGJ5rAoTpKoQNZcxodiPf2tSJ'),
)
SIGNED_PSBT = (
    'cHNidP8BAH0CAAAAAeddt8vbi/EAfte2176coctI2q3zqhdrHC3456TEEowQAAAAAAD/////ApBfAQAAAAAAFgAU8ozs5duv'
    'GfsgWWby4j22jvYSbQPIqQEAAAAAACIAIJQEBKiQdj9eZ9cLUBpjtMC2CFzFMJglqANqxntIpmSqAAAAAAABAF4CAAAAATMz'
    'MzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzAAAAAAD/////AUANAwAAAAAAIgAg6CAXsFcjkxMMhFruEdyLRVo0tZXC'
    '3VuTWeo4d00RCf4AAAAAAQErQA0DAAAAAAAiACDoIBewVyOTEwyEWu4R3ItFWjS1lcLdW5NZ6jh3TREJ/iICA5SIcTDQi+4i'
    'CIU7c3MNkDStKGNJpHJuYSH3kEfh8ahhRjBDAh8pRbyHhdRanHBJcaugwT6g9hkJ+TaYwILI6Iq4nUXLAiAso/2vEyhmZq6h'
    '864y9uzFVlmizpzjcU37yuIUf1hWuwEBBUdSIQOUiHEw0IvuIgiFO3NzDZA0rShjSaRybmEh95BH4fGoYSEDveXjujhV6FHL'
    '3hpRMDdSa+M9SisvbCpUdPRtnIsNSQ9SriIGA5SIcTDQi+4iCIU7c3MNkDStKGNJpHJuYSH3kEfh8ahhHHPF2gowAACAAQAA'
    'gAAAAIACAACAAAAAAAcAAAAiBgO95eO6OFXoUcveGlEwN1Jr4z1KKy9sKlR09G2ciw1JDxy4aI3xMAAAgAEAAIAAAACAAgAA'
    'gAAAAAAHAAAAAAABAUdSIQOLq6UdhB9rCMxgD8xveAMNSsJ/2rSzjCLgsXHLHAY2QiED79oIiW1D3L5Ic7a3g3bO7/efnJ8X'
    'KpqR/vN2O7GAPxJSriICA4urpR2EH2sIzGAPzG94Aw1Kwn/atLOMIuCxccscBjZCHHPF2gowAACAAQAAgAAAAIACAACAAQAA'
    'AAMAAAAiAgPv2giJbUPcvkhztreDds7v95+cnxcqmpH+83Y7sYA/Ehy4aI3xMAAAgAEAAIAAAACAAgAAgAEAAAADAAAAAA=='
)
FAR_CHANGE_PSBT = (
    'cHNidP8BAH0CAAAAAeddt8vbi/EAfte2176coctI2q3zqhdrHC3456TEEowQAAAAAAD/////ApBfAQAAAAAAFgAU8ozs5duv'
    'GfsgWWby4j22jvYSbQPIqQEAAAAAACIAIJoPaLe008Ge3REWhJR8hMqmD/BGBJkDH4ymm3Jw2UM2AAAAAAABAF4CAAAAATMz'
    'MzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzAAAAAAD/////AUANAwAAAAAAIgAg6CAXsFcjkxMMhFruEdyLRVo0tZXC'
    '3VuTWeo4d00RCf4AAAAAAQErQA0DAAAAAAAiACDoIBewVyOTEwyEWu4R3ItFWjS1lcLdW5NZ6jh3TREJ/iICA5SIcTDQi+4i'
    'CIU7c3MNkDStKGNJpHJuYSH3kEfh8ahhRzBEAiAx6otOOE0moe/BvAR+n/ZS0mvxcFBoolooyddLvLu8aAIgG+lp/fxkAQUs'
    'VFvFHoKUsJnEzUm8sqIJyMUpr9gE9QsBAQVHUiEDlIhxMNCL7iIIhTtzcw2QNK0oY0mkcm5hIfeQR+HxqGEhA73l47o4VehR'
    'y94aUTA3UmvjPUorL2wqVHT0bZyLDUkPUq4iBgOUiHEw0IvuIgiFO3NzDZA0rShjSaRybmEh95BH4fGoYRxzxdoKMAAAgAEA'
    'AIAAAACAAgAAgAAAAAAHAAAAIgYDveXjujhV6FHL3hpRMDdSa+M9SisvbCpUdPRtnIsNSQ8cuGiN8TAAAIABAACAAAAAgAIA'
    'AIAAAAAABwAAAAAAAQFHUiECI+/GVuOBUq6w/RGIPpXTs2wSjRASnDuaVOaJD6EDlBUhAw1pV+1/3zUZi4WtjX9IQJT0El8U'
    'ZD7qdZwo6DgvozZ7Uq4iAgMNaVftf981GYuFrY1/SECU9BJfFGQ+6nWcKOg4L6M2exxzxdoKMAAAgAEAAIAAAACAAgAAgAEA'
    'AAD///9/IgICI+/GVuOBUq6w/RGIPpXTs2wSjRASnDuaVOaJD6EDlBUcuGiN8TAAAIABAACAAAAAgAIAAIABAAAA////fwA='
)

# The PSBT, whether its wallet is registered, whether the change shows as change, and the
# review's warnings.
CASES = {
    'registered': (SIGNED_PSBT, True, True, ['Already Signed']),
    'far-change': (FAR_CHANGE_PSBT, True, True, ['Already Signed', 'Suspicious Change Outputs']),
    'not-registered': (SIGNED_PSBT, False, False, ['Already Signed']),
}


class Seed:
    # The Secure Element's secret, which keys each registration's MAC.
    def fetch(self):
        return bytearray(range(1, 73))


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
    # Each of the PSBT's maps, as a set of (key, value).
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
    return result


async def run_test():
    psbt_base64, registered, is_change, warnings = CASES[CASE]
    if registered:
        wallet = MultisigWallet('Vault', (2, 2), XPUBS, -1, addr_fmt=AF_P2WSH, chain_type='TBTC')
        with RegistrationKey() as key:
            common.settings.set('multisig', [key.sign(wallet)])

    raw = a2b_base64(psbt_base64)
    parsed = psbtObject.read_psbt(BytesIO(raw))
    await parsed.validate()
    parsed.find_multisig_wallet()
    results = []

    async def on_validated(psbt, error_msg, error_code):
        results.append((psbt, error_msg, error_code))

    async def on_done(error_msg, error_code):
        results.append((error_msg, error_code))

    await validate_psbt_task(on_validated, len(raw), parsed)
    assert results == [(parsed, None, None)], results
    results.clear()
    assert [label for label, _ in parsed.warnings] == warnings, parsed.warnings
    assert not parsed.outputs[0].is_change
    assert bool(parsed.outputs[1].is_change) == is_change
    assert parsed.inputs[0].required_key is None

    await double_check_psbt_change_task(on_done, parsed)
    assert results == [(None, None)], results
    results.clear()

    # The PSBT comes back as it was, with no new signature.
    await sign_psbt_task(on_done, parsed)
    assert results == [(None, None)], results
    out = BytesIO()
    parsed.serialize(out)
    before, after = maps(raw), maps(out.getvalue())
    assert len(after) == len(before)
    for index in range(len(before)):
        assert after[index] == before[index], (index, after[index] ^ before[index])


async def run_all():
    settings = MemorySettings()
    settings.set('chain', 'TBTC')
    settings.set('xfp', XFP)
    originals = (common.settings, common.pa, stash.SensitiveValues, history.OutptValueCache,
                 history.verify_amount)
    common.settings = settings
    common.pa = Seed()
    stash.SensitiveValues = SeedSecrets
    history.OutptValueCache = NoValueCache
    history.verify_amount = lambda *args: None
    try:
        await run_test()
    finally:
        (common.settings, common.pa, stash.SensitiveValues, history.OutptValueCache,
         history.verify_amount) = originals


uasyncio.run(run_all())

return_value.write(b'OK')
