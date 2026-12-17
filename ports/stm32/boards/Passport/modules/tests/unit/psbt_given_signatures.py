# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Another wallet signed one input, and Passport signs the other. The final transaction
# carries both signatures, byte for byte the one embit's finalizer writes, for each
# kind of single-key input finalize() puts a given signature into. A multisig input
# given signed can't be finalized here, so that PSBT isn't complete. Nor is one with a
# Taproot key path signature given without its derivation. In the signed PSBT, the
# other wallet's input is byte for byte the one given, sighash type included.
#
# Made with embit: Passport is the BIP39 test vector seed (abandon x11 about), testnet,
# and its input pays its P2WPKH key at m/84'/1'/0'/0/0. The other wallet's input comes
# first, signed by embit, and one output pays a third wallet. embit signed Passport's
# input with RFC 6979 nonces and no low R grinding, as Passport signs, so its final
# transaction is the one Passport must write.

import uasyncio
from ubinascii import a2b_base64, unhexlify
from uio import BytesIO
from ustruct import pack

import common
import history
import stash
from psbt import psbtObject
from public_constants import PSBT_IN_SIGHASH_TYPE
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

P2WPKH_PSBT = (
    'cHNidP8BAHsCAAAAAlhjZtXMQhZG5MNW4hfr/LzvRWGZuOjQ5jOSlgbncrz/AAAAAAD/////Txmy9qNK7ocsolBaUCl6'
    '/8CEys7BUB7I+WP2g3L/P3EAAAAAAP////8BuIIBAAAAAAAWABTFpOROqCB5qNJ29qfUAkphPyq+pAAAAAAAAQBSAgAA'
    'AAHMd21DSlEjMRG7Ga1awFIGVU9ZpGLoIPafCp67l2gQbQAAAAAA/////wFAnAAAAAAAABYAFPhJDSDB3zznJNLl48p/'
    'N5i5tRDUAAAAAAEBH0CcAAAAAAAAFgAU+EkNIMHfPOck0uXjyn83mLm1ENQiAgPR0w70XFnaXrWy7OKeRCCdZvCb4m9w'
    'zY8kcHKrelHSjEcwRAIgKqOxFfRDHsiJncFk0TqPD0QaT38LxGaaUYLOBskYSGICIDZxPxitXMpls8El00kYcewuHBrm'
    'zU8V1vxiQbT+C4ZbASIGA9HTDvRcWdpetbLs4p5EIJ1m8Jvib3DNjyRwcqt6UdKMGA685xpUAACAAQAAgAAAAIAAAAAA'
    'AAAAAAABAFICAAAAAfWb7P6FBAc2khYAZbpDSyxXpRctcqmULLRAA4OWx54SAAAAAAD/////AWDqAAAAAAAAFgAU0MSj'
    '7wnpl7bpnjl+UY/j5BoRjKEAAAAAAQEfYOoAAAAAAAAWABTQxKPvCemXtumeOX5Rj+PkGhGMoSIGAuerJTe11J6XAwmq'
    '4G6eSfNs4cn+u9ROyODRzKC0+cMZGHPF2gpUAACAAQAAgAAAAIAAAAAAAAAAAAAA'
)
P2WPKH_FINAL = unhexlify(
    '02000000000102586366d5cc421646e4c356e217ebfcbcef456199b8e8d0e633929606e772bcff0000000000ffff'
    'ffff4f19b2f6a34aee872ca2505a50297affc084cacec1501ec8f963f68372ff3f710000000000ffffffff01b882'
    '010000000000160014c5a4e44ea82079a8d276f6a7d4024a613f2abea40247304402202aa3b115f4431ec8899dc1'
    '64d13a8f0f441a4f7f0bc4669a5182ce06c9184862022036713f18ad5cca65b3c125d3491871ec2e1c1ae6cd4f15'
    'd6fc6241b4fe0b865b012103d1d30ef45c59da5eb5b2ece29e44209d66f09be26f70cd8f247072ab7a51d28c0247'
    '30440220620e4ac1f7c6b5ef655d71aeb5dc0ee5e1c3c0632c4dcc1aa99cad3a87c5dbc902207a3c4dda00671131'
    'c57bcd56a1989ea7b7331ba4fa579212ac719868eca1acd9012102e7ab2537b5d49e970309aae06e9e49f36ce1c9'
    'febbd44ec8e0d1cca0b4f9c31900000000'
)
P2PKH_PSBT = (
    'cHNidP8BAHsCAAAAAlBAQjvHpcVOgW+DdDbJ1zo7nHt3jEDhtnuIWvscoBrZAAAAAAD/////Txmy9qNK7ocsolBaUCl6'
    '/8CEys7BUB7I+WP2g3L/P3EAAAAAAP////8BuIIBAAAAAAAWABTFpOROqCB5qNJ29qfUAkphPyq+pAAAAAAAAQBVAgAA'
    'AAFMXgM0cObBbjQkwQbe8Arv3hzIbKyoj9mFshqaYj+aZAAAAAAA/////wFAnAAAAAAAABl2qRQ1R2k4v1s7fv3as9Mq'
    '34eWa3Fz2YisAAAAACICAynGlqYNAGOOosQKhCt0rZI9F4LSiUaeYkg6nYG67niARzBEAiAhJ120o/S3m9j4O8dr16Mh'
    '+7W6DNpfoJ06+i185Y/iQQIgPQMGhxMdG4BKPnlKWPGu8oF9ITJCWojXz0l0hNK0G64BIgYDKcaWpg0AY46ixAqEK3St'
    'kj0XgtKJRp5iSDqdgbrueIAYDrznGiwAAIABAACAAAAAgAAAAAAAAAAAAAEAUgIAAAAB9Zvs/oUEBzaSFgBlukNLLFel'
    'Fy1yqZQstEADg5bHnhIAAAAAAP////8BYOoAAAAAAAAWABTQxKPvCemXtumeOX5Rj+PkGhGMoQAAAAABAR9g6gAAAAAA'
    'ABYAFNDEo+8J6Ze26Z45flGP4+QaEYyhIgYC56slN7XUnpcDCargbp5J82zhyf671E7I4NHMoLT5wxkYc8XaClQAAIAB'
    'AACAAAAAgAAAAAAAAAAAAAA='
)
P2PKH_FINAL = unhexlify(
    '020000000001025040423bc7a5c54e816f837436c9d73a3b9c7b778c40e1b67b885afb1ca01ad9000000006a4730'
    '44022021275db4a3f4b79bd8f83bc76bd7a321fbb5ba0cda5fa09d3afa2d7ce58fe24102203d030687131d1b804a'
    '3e794a58f1aef2817d2132425a88d7cf497484d2b41bae01210329c696a60d00638ea2c40a842b74ad923d1782d2'
    '89469e62483a9d81baee7880ffffffff4f19b2f6a34aee872ca2505a50297affc084cacec1501ec8f963f68372ff'
    '3f710000000000ffffffff01b882010000000000160014c5a4e44ea82079a8d276f6a7d4024a613f2abea4000248'
    '3045022100e41437c5d4aee2ca9906eaf3053c7c06f408f18f1f672b2de429bad476ac8d1d0220692684213f1776'
    '65320211f7d9fa6eb824ae9a11b3aa0414b4604fbfc0b90efc012102e7ab2537b5d49e970309aae06e9e49f36ce1'
    'c9febbd44ec8e0d1cca0b4f9c31900000000'
)
P2SH_P2WPKH_PSBT = (
    'cHNidP8BAHsCAAAAAultRFmbB1eNh+mht0dpWxVc+McW8pItcuutBrNeJwFrAAAAAAD/////Txmy9qNK7ocsolBaUCl6'
    '/8CEys7BUB7I+WP2g3L/P3EAAAAAAP////8BuIIBAAAAAAAWABTFpOROqCB5qNJ29qfUAkphPyq+pAAAAAAAAQBTAgAA'
    'AAE6pL6W5y0cTel56N6WodIWv7AjLmSPhPQinHJ2BnxmjwAAAAAA/////wFAnAAAAAAAABepFC05usiIe/d8+GMU/JH/'
    'HCGNR3BghwAAAAABASBAnAAAAAAAABepFC05usiIe/d8+GMU/JH/HCGNR3BghyICA845aH8/oN8d1iRn5RHi3+wQc0V2'
    'P7i0kPWM/pG2uCXeRzBEAiBs73G+7r21/GUd4t9d0jsXRbsNkdyaAkvEhi00VSjvmAIgMrHNFBtT77jmXHrNzKyZEKzz'
    'lo/Ryv4FQQS3ZkByIgMBAQQWABR8weN4RESifOHY1vkYfcInXakFwiIGA845aH8/oN8d1iRn5RHi3+wQc0V2P7i0kPWM'
    '/pG2uCXeGA685xoxAACAAQAAgAAAAIAAAAAAAAAAAAABAFICAAAAAfWb7P6FBAc2khYAZbpDSyxXpRctcqmULLRAA4OW'
    'x54SAAAAAAD/////AWDqAAAAAAAAFgAU0MSj7wnpl7bpnjl+UY/j5BoRjKEAAAAAAQEfYOoAAAAAAAAWABTQxKPvCemX'
    'tumeOX5Rj+PkGhGMoSIGAuerJTe11J6XAwmq4G6eSfNs4cn+u9ROyODRzKC0+cMZGHPF2gpUAACAAQAAgAAAAIAAAAAA'
    'AAAAAAAA'
)
P2SH_P2WPKH_FINAL = unhexlify(
    '02000000000102e96d44599b07578d87e9a1b747695b155cf8c716f2922d72ebad06b35e27016b00000000171600'
    '147cc1e3784444a27ce1d8d6f9187dc2275da905c2ffffffff4f19b2f6a34aee872ca2505a50297affc084cacec1'
    '501ec8f963f68372ff3f710000000000ffffffff01b882010000000000160014c5a4e44ea82079a8d276f6a7d402'
    '4a613f2abea40247304402206cef71beeebdb5fc651de2df5dd23b1745bb0d91dc9a024bc4862d345528ef980220'
    '32b1cd141b53efb8e65c7acdccac9910acf3968fd1cafe054104b76640722203012103ce39687f3fa0df1dd62467'
    'e511e2dfec107345763fb8b490f58cfe91b6b825de024830450221008ea9604d01a6875deaa53a1f0b5abbeaf6f4'
    '425a0715411507e1cac9ede29732022019d25181e88fea1abd2865e795813c788c38bcfbe68ff462f2b2e22ea134'
    '8cd2012102e7ab2537b5d49e970309aae06e9e49f36ce1c9febbd44ec8e0d1cca0b4f9c31900000000'
)
MULTISIG_PSBT = (
    'cHNidP8BAHsCAAAAAts9jFUoi/rBnZVoQKDbI1wy+MSn6SssCbBqYZFmzjYYAAAAAAD/////Txmy9qNK7ocsolBaUCl6'
    '/8CEys7BUB7I+WP2g3L/P3EAAAAAAP////8BuIIBAAAAAAAWABTFpOROqCB5qNJ29qfUAkphPyq+pAAAAAAAAQBeAgAA'
    'AAFXnuHM5pO+dS22VJwTBvq6pIj9d8vKopJLeU6qVvAQzAAAAAAA/////wFAnAAAAAAAACIAIHA3EOxeHLe9m8rpw1H8'
    'FuJGeqjpJfCnwub9bigbi79bAAAAAAEBK0CcAAAAAAAAIgAgcDcQ7F4ct72byunDUfwW4kZ6qOkl8KfC5v1uKBuLv1si'
    'AgMz8tAFb7VS14X2GyWjRCYlae4lsVOBLf8Gk8rVVGNrt0cwRAIgSW5Vne7+15FW6TohPB7W3RS/dsSscJhnCkQGgGRx'
    '8FICIGCgU4oXGF9GlgdKy+Drt7Kk9vEZ4uEEA2B5okNDaLxvASICA98R+AP3PDDS5txocMgmLDp0Y03T4z0f8QN/4Dxe'
    'PoqMRzBEAiBZ9gAXh8M/FugLWolUjpNbPlVaRjjYVOADIIKNRpmAHQIgAhMvrxNWVhFswX8/p24sSTxN9GI3FjAVC38o'
    'Vg86KbABAQVHUiEDM/LQBW+1UteF9hslo0QmJWnuJbFTgS3/BpPK1VRja7chA98R+AP3PDDS5txocMgmLDp0Y03T4z0f'
    '8QN/4DxePoqMUq4iBgMz8tAFb7VS14X2GyWjRCYlae4lsVOBLf8Gk8rVVGNrtxwOvOcaMAAAgAEAAIAAAACAAgAAgAAA'
    'AAAAAAAAIgYD3xH4A/c8MNLm3GhwyCYsOnRjTdPjPR/xA3/gPF4+iowcCK3FJTAAAIABAACAAAAAgAIAAIAAAAAAAAAA'
    'AAABAFICAAAAAfWb7P6FBAc2khYAZbpDSyxXpRctcqmULLRAA4OWx54SAAAAAAD/////AWDqAAAAAAAAFgAU0MSj7wnp'
    'l7bpnjl+UY/j5BoRjKEAAAAAAQEfYOoAAAAAAAAWABTQxKPvCemXtumeOX5Rj+PkGhGMoSIGAuerJTe11J6XAwmq4G6e'
    'SfNs4cn+u9ROyODRzKC0+cMZGHPF2gpUAACAAQAAgAAAAIAAAAAAAAAAAAAA'
)

P2TR_KEY_PATH_PSBT = (
    'cHNidP8BAHsCAAAAAl0HySsmGusV2JvOnZo9Cv2XmbVXfr7+RFi0+s2WLaRaAAAAAAD/////Txmy9qNK7ocsolBaUCl6/8'
    'CEys7BUB7I+WP2g3L/P3EAAAAAAP////8BuIIBAAAAAAAWABTFpOROqCB5qNJ29qfUAkphPyq+pAAAAAAAAQErQJwAAAAA'
    'AAAiUSA57ZMYStTXztqNqpgY+7SgrCkhfquLTMpxjtHLphFElgETQGQH6Ho9Fy7jVdPPx+k79+frx+d11e7Dtoeh4OtzVd'
    '0T7I91IC1GD8+PYaqkcGS3Z/iim14N6Q5+jW7hP+OoUaQAAQBSAgAAAAH1m+z+hQQHNpIWAGW6Q0ssV6UXLXKplCy0QAOD'
    'lseeEgAAAAAA/////wFg6gAAAAAAABYAFNDEo+8J6Ze26Z45flGP4+QaEYyhAAAAAAEBH2DqAAAAAAAAFgAU0MSj7wnpl7'
    'bpnjl+UY/j5BoRjKEiBgLnqyU3tdSelwMJquBunknzbOHJ/rvUTsjg0cygtPnDGRhzxdoKVAAAgAEAAIAAAACAAAAAAAAA'
    'AAAAAA=='
)
TAP_KEY_SIG = unhexlify(
    '6407e87a3d172ee355d3cfc7e93bf7e7ebc7e775d5eec3b687a1e0eb7355dd13ec8f75202d460fcf8f61aaa47064b7'
    '67f8a29b5e0de90e7e8d6ee13fe3a851a4'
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


def with_sighash(raw):
    # SIGHASH_ALL on the first input, in key type order as coordinators write it.
    pos = 5 + len(maps(raw)[0])
    while raw[pos + 1] < PSBT_IN_SIGHASH_TYPE:
        key_len, pos = read_compact_size(raw, pos)
        value_len, pos = read_compact_size(raw, pos + key_len)
        pos += value_len
    return raw[:pos] + bytes([1, PSBT_IN_SIGHASH_TYPE, 4]) + pack('<I', SIGHASH_ALL) + raw[pos:]


async def sign(raw, presigned={0}):
    parsed = psbtObject.read_psbt(BytesIO(raw))
    await parsed.validate()
    parsed.consider_inputs()
    parsed.consider_keys()
    parsed.consider_outputs()
    assert parsed.presigned_inputs == presigned, parsed.presigned_inputs
    results = []

    async def done(error_msg, error_code):
        results.append((error_msg, error_code))

    await sign_psbt_task(done, parsed)
    assert results == [(None, None)], results
    assert parsed.inputs[1].added_sig
    out = BytesIO()
    parsed.serialize(out)
    assert maps(out.getvalue())[1] == maps(raw)[1]
    return parsed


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
        p2sh_p2wpkh = a2b_base64(P2SH_P2WPKH_PSBT)
        for raw, final in ((a2b_base64(P2WPKH_PSBT), P2WPKH_FINAL),
                           (a2b_base64(P2PKH_PSBT), P2PKH_FINAL),
                           (p2sh_p2wpkh, P2SH_P2WPKH_FINAL),
                           (with_sighash(p2sh_p2wpkh), P2SH_P2WPKH_FINAL)):
            parsed = await sign(raw)
            assert parsed.is_complete()
            out = BytesIO()
            parsed.finalize(out)
            assert out.getvalue() == final

        # Two signatures in a script finalize() doesn't build: the signed PSBT goes back
        # to the coordinator instead.
        parsed = await sign(a2b_base64(MULTISIG_PSBT))
        assert not parsed.is_complete()

        # A Taproot key path signature given in PSBT_IN_TAP_KEY_SIG, with no derivation:
        # the input is signed, since its UTXO is Taproot, but Passport didn't add the
        # signature, and finalize() takes a given one only with a derivation. It stays
        # in the signed PSBT for the coordinator.
        parsed = await sign(a2b_base64(P2TR_KEY_PATH_PSBT))
        theirs = parsed.inputs[0]
        assert theirs.get(theirs.tap_key_sig) == TAP_KEY_SIG
        assert not theirs.added_tap_sig
        assert not parsed.presigned_final
        assert not parsed.is_complete()
    finally:
        (common.settings, stash.SensitiveValues, history.OutptValueCache,
         history.verify_amount) = originals


uasyncio.run(run_all())

return_value.write(b'OK')
