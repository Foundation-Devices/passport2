# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Another wallet's single-key input carries that wallet's own derivation, beside
# Passport's input. Passport signs its own input only, and the other wallet's input comes
# back byte for byte, whatever its script type. An input is Passport's only when the key
# its script needs has a derivation with Passport's fingerprint, so Passport's own input
# with that fingerprint changed isn't signed either. "Already Signed" shows when Passport's
# keys have signed all they can, as when a signed payjoin is scanned again, and "Partially
# Signed Already" names only the inputs other wallets signed. CASE comes from test_unit.py.
#
# Made with embit, testnet. Passport is the BIP39 test vector seed (abandon x11 about): its
# input, the second, pays its P2WPKH key at m/84'/1'/0'/0/0. The other wallet is the test
# vector seed "legal winner thank year wave sausage worth useful legal winner thank
# yellow", whose P2PKH, P2SH-P2WPKH, P2WPKH and Taproot inputs are at its first address of
# BIP44, 49, 84 and 86. One output pays a third wallet. The fee is 1000 sats in every case.
# embit signed Passport's input with RFC 6979 nonces and no low R grinding, as Passport
# signs.
#
# - signed: the other wallet has signed its P2WPKH input.
# - no-derivation: the other wallet's P2WPKH input has no derivation at all.
# - changed-xfp: the first input is Passport's, at m/84'/1'/0'/0/1, with fingerprint
#   DEADBEEF and only its witness UTXO.
# - changed-xfp-only: that input of Passport's alone.
# - multisig-signed: one input, a 2-of-2 P2WSH of Passport's and the other wallet's keys at
#   m/48'/1'/0'/2'/0/0, that Passport has signed.
# - rescan-p2wpkh: the p2wpkh case as Passport gives it back, scanned again.
# - first-p2tr, rescan-p2tr: both inputs Taproot key path at the first BIP86 address, before
#   and after Passport signs, its signature where Passport writes it.
# - multisig-first, multisig-rescan: two inputs of that 2-of-2 wallet, at .../0/0 and
#   .../0/1. Passport has signed the first and not the second, then both.

import uasyncio
from ubinascii import a2b_base64, unhexlify
from uio import BytesIO
from ustruct import pack

import common
import history
import stash
from exceptions import IncorrectActiveKey
from multisig_wallet import MultisigWallet
from psbt import psbtObject
from public_constants import AF_P2WSH, PSBT_IN_PARTIAL_SIG, PSBT_IN_SIGHASH_TYPE, PSBT_IN_TAP_KEY_SIG
from serializations import SIGHASH_ALL, SIGHASH_DEFAULT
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
P2WPKH_PSBT = (
    'cHNidP8BAHsCAAAAAqFRHdoFdF2DfbWGx3tLQYc/I4QFid/Ov13/6xLC3qwwAAAAAAD/////0Jj0VP2tZJK0MbAahYL3'
    'js0bLmD/HLvAMry4M0boQwsAAAAAAP////8BuIIBAAAAAAAWABQ9oKR+hY1VFQMorVCszfwtT9sNXAAAAAAAAQBSAgAA'
    'AAEREREREREREREREREREREREREREREREREREREREREREQAAAAAA/////wFAnAAAAAAAABYAFJIMp9bmS7kM0qeWI1TI'
    'SNJSA4WDAAAAAAEBH0CcAAAAAAAAFgAUkgyn1uZLuQzSp5YjVMhI0lIDhYMiBgJiZ7MSsv8wv+MLa8xOUh6WUUJUfPMr'
    'xF+tm9cKdwIzjxi4aI3xVAAAgAEAAIAAAACAAAAAAAAAAAAAAQBSAgAAAAEiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIi'
    'IiIiIiIiIgAAAAAA/////wFg6gAAAAAAABYAFNDEo+8J6Ze26Z45flGP4+QaEYyhAAAAAAEBH2DqAAAAAAAAFgAU0MSj'
    '7wnpl7bpnjl+UY/j5BoRjKEiBgLnqyU3tdSelwMJquBunknzbOHJ/rvUTsjg0cygtPnDGRhzxdoKVAAAgAEAAIAAAACA'
    'AAAAAAAAAAAAAA=='
)
P2WPKH_SIG = unhexlify(
    '3045022100b17c8dde5e6f451aaf97f534aa4b9088eea600bcfd8613a6caef7fa4cede007402202328338c741b59'
    '29df9c13e37962530ef33b3f4015c63c1a8b4f460cf814e40701'
)
P2PKH_PSBT = (
    'cHNidP8BAHsCAAAAAsRo5K36fLxeNTuBH5m4Y4rYsUq/990xfsEZqfFt100eAAAAAAD/////0Jj0VP2tZJK0MbAahYL3'
    'js0bLmD/HLvAMry4M0boQwsAAAAAAP////8BuIIBAAAAAAAWABQ9oKR+hY1VFQMorVCszfwtT9sNXAAAAAAAAQBVAgAA'
    'AAEREREREREREREREREREREREREREREREREREREREREREQAAAAAA/////wFAnAAAAAAAABl2qRR8Imyd3ZWE6GZDXY6g'
    'zhbJ0EkFtIisAAAAACIGAggPqrgzxHh7qrrC60f2SiZU+SobcMqNwvCWeReaw2KhGLhojfEsAACAAQAAgAAAAIAAAAAA'
    'AAAAAAABAFICAAAAASIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiAAAAAAD/////AWDqAAAAAAAAFgAU0MSj'
    '7wnpl7bpnjl+UY/j5BoRjKEAAAAAAQEfYOoAAAAAAAAWABTQxKPvCemXtumeOX5Rj+PkGhGMoSIGAuerJTe11J6XAwmq'
    '4G6eSfNs4cn+u9ROyODRzKC0+cMZGHPF2gpUAACAAQAAgAAAAIAAAAAAAAAAAAAA'
)
P2PKH_SIG = unhexlify(
    '304402205a662cf49855cb9c686325b0554b121328569da4c3260c4c1efc7b6849a359a50220369277d20b09bf85'
    'd961e81def3aed76a9c093fdaf61d99a11c689fa8d1deab501'
)
P2SH_P2WPKH_PSBT = (
    'cHNidP8BAHsCAAAAAu3pPoV9O+URWC3TBPwRR17hDBpri92ainly5iIDV8YxAAAAAAD/////0Jj0VP2tZJK0MbAahYL3'
    'js0bLmD/HLvAMry4M0boQwsAAAAAAP////8BuIIBAAAAAAAWABQ9oKR+hY1VFQMorVCszfwtT9sNXAAAAAAAAQBTAgAA'
    'AAEREREREREREREREREREREREREREREREREREREREREREQAAAAAA/////wFAnAAAAAAAABepFI31JvkdXLC6J7osAJTT'
    'nVX/bVinhwAAAAABASBAnAAAAAAAABepFI31JvkdXLC6J7osAJTTnVX/bVinhwEEFgAUoVy9M0Fb8pVz0yhlUWPOZhMK'
    'KWkiBgIEmacGgaa9fSkLkC/7XgwJqkdpGmh/f/uR0UO68KObhRi4aI3xMQAAgAEAAIAAAACAAAAAAAAAAAAAAQBSAgAA'
    'AAEiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIgAAAAAA/////wFg6gAAAAAAABYAFNDEo+8J6Ze26Z45flGP'
    '4+QaEYyhAAAAAAEBH2DqAAAAAAAAFgAU0MSj7wnpl7bpnjl+UY/j5BoRjKEiBgLnqyU3tdSelwMJquBunknzbOHJ/rvU'
    'Tsjg0cygtPnDGRhzxdoKVAAAgAEAAIAAAACAAAAAAAAAAAAAAA=='
)
P2SH_P2WPKH_SIG = unhexlify(
    '30440220229acbea40caadb303b03a87f01c803e04cdc44a8c9c30e65295a069cf5a705602203fc5a32c1bdd5c46'
    '2b69789031d4d683354cd0de3d52911a39e3f4bc4216448b01'
)
P2TR_PSBT = (
    'cHNidP8BAHsCAAAAAodoP4Q8dmpqxNaDF0UHyikeHg7jyeh6TGui5N0p+65yAAAAAAD/////0Jj0VP2tZJK0MbAahYL3'
    'js0bLmD/HLvAMry4M0boQwsAAAAAAP////8BuIIBAAAAAAAWABQ9oKR+hY1VFQMorVCszfwtT9sNXAAAAAAAAQBeAgAA'
    'AAEREREREREREREREREREREREREREREREREREREREREREQAAAAAA/////wFAnAAAAAAAACJRICk0Ecc49JLUa73qjqzz'
    'QTT1F/Jf3bjhM23Gv93Ffmk8AAAAAAEBK0CcAAAAAAAAIlEgKTQRxzj0ktRrveqOrPNBNPUX8l/duOEzbca/3cV+aTwh'
    'Fp/whzIofcoGI0PPQ/dj6oTc1ANIod1vkJVr6wxZwzuUGQC4aI3xVgAAgAEAAIAAAACAAAAAAAAAAAABFyCf8IcyKH3K'
    'BiNDz0P3Y+qE3NQDSKHdb5CVa+sMWcM7lAABAFICAAAAASIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiAAAA'
    'AAD/////AWDqAAAAAAAAFgAU0MSj7wnpl7bpnjl+UY/j5BoRjKEAAAAAAQEfYOoAAAAAAAAWABTQxKPvCemXtumeOX5R'
    'j+PkGhGMoSIGAuerJTe11J6XAwmq4G6eSfNs4cn+u9ROyODRzKC0+cMZGHPF2gpUAACAAQAAgAAAAIAAAAAAAAAAAAAA'
)
P2TR_SIG = unhexlify(
    '304402200629974749c8471a16c562dcc4ba2348c335b37fa0101cf282e2964faedbaa7702207af31c172b1881e1'
    '1f8b3b88657fa3badadc1cb325ceb8961fa5f284ed00104c01'
)
SIGNED_PSBT = (
    'cHNidP8BAHsCAAAAAqFRHdoFdF2DfbWGx3tLQYc/I4QFid/Ov13/6xLC3qwwAAAAAAD/////0Jj0VP2tZJK0MbAahYL3'
    'js0bLmD/HLvAMry4M0boQwsAAAAAAP////8BuIIBAAAAAAAWABQ9oKR+hY1VFQMorVCszfwtT9sNXAAAAAAAAQBSAgAA'
    'AAEREREREREREREREREREREREREREREREREREREREREREQAAAAAA/////wFAnAAAAAAAABYAFJIMp9bmS7kM0qeWI1TI'
    'SNJSA4WDAAAAAAEBH0CcAAAAAAAAFgAUkgyn1uZLuQzSp5YjVMhI0lIDhYMiAgJiZ7MSsv8wv+MLa8xOUh6WUUJUfPMr'
    'xF+tm9cKdwIzj0cwRAIgLPoC8BJsp4HntyNBOJBD3v2PcCNZ5ioW/4b3zo031DoCICipt3Q805tLXZdCpulPQlwSUXXa'
    'YwEMZRuEnZPAvKO+ASIGAmJnsxKy/zC/4wtrzE5SHpZRQlR88yvEX62b1wp3AjOPGLhojfFUAACAAQAAgAAAAIAAAAAA'
    'AAAAAAABAFICAAAAASIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiAAAAAAD/////AWDqAAAAAAAAFgAU0MSj'
    '7wnpl7bpnjl+UY/j5BoRjKEAAAAAAQEfYOoAAAAAAAAWABTQxKPvCemXtumeOX5Rj+PkGhGMoSIGAuerJTe11J6XAwmq'
    '4G6eSfNs4cn+u9ROyODRzKC0+cMZGHPF2gpUAACAAQAAgAAAAIAAAAAAAAAAAAAA'
)
NO_DERIVATION_PSBT = (
    'cHNidP8BAHsCAAAAAqFRHdoFdF2DfbWGx3tLQYc/I4QFid/Ov13/6xLC3qwwAAAAAAD/////0Jj0VP2tZJK0MbAahYL3'
    'js0bLmD/HLvAMry4M0boQwsAAAAAAP////8BuIIBAAAAAAAWABQ9oKR+hY1VFQMorVCszfwtT9sNXAAAAAAAAQBSAgAA'
    'AAEREREREREREREREREREREREREREREREREREREREREREQAAAAAA/////wFAnAAAAAAAABYAFJIMp9bmS7kM0qeWI1TI'
    'SNJSA4WDAAAAAAEBH0CcAAAAAAAAFgAUkgyn1uZLuQzSp5YjVMhI0lIDhYMAAQBSAgAAAAEiIiIiIiIiIiIiIiIiIiIi'
    'IiIiIiIiIiIiIiIiIiIiIgAAAAAA/////wFg6gAAAAAAABYAFNDEo+8J6Ze26Z45flGP4+QaEYyhAAAAAAEBH2DqAAAA'
    'AAAAFgAU0MSj7wnpl7bpnjl+UY/j5BoRjKEiBgLnqyU3tdSelwMJquBunknzbOHJ/rvUTsjg0cygtPnDGRhzxdoKVAAA'
    'gAEAAIAAAACAAAAAAAAAAAAAAA=='
)
CHANGED_XFP_PSBT = (
    'cHNidP8BAHsCAAAAArOJnhJFkj2a/x2IdSLGj3mWpKWvGJYm+gW5quRT4moCAAAAAAD/////0Jj0VP2tZJK0MbAahYL3'
    'js0bLmD/HLvAMry4M0boQwsAAAAAAP////8BuIIBAAAAAAAWABQ9oKR+hY1VFQMorVCszfwtT9sNXAAAAAAAAQEfQJwA'
    'AAAAAAAWABRvoBZQCjxqc367Jg4t3KeLqSNFWCIGA+7tIFppAi/tSmKgJFfzaZsZwGv3S/gBrMbZroS8FqnhGN6tvu9U'
    'AACAAQAAgAAAAIAAAAAAAQAAAAABAFICAAAAASIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiAAAAAAD/////'
    'AWDqAAAAAAAAFgAU0MSj7wnpl7bpnjl+UY/j5BoRjKEAAAAAAQEfYOoAAAAAAAAWABTQxKPvCemXtumeOX5Rj+PkGhGM'
    'oSIGAuerJTe11J6XAwmq4G6eSfNs4cn+u9ROyODRzKC0+cMZGHPF2gpUAACAAQAAgAAAAIAAAAAAAAAAAAAA'
)
CHANGED_XFP_SIG = unhexlify(
    '304402200a7dd70fb93920873e22501aa88144cfa27f25c0b8660ed3cec863825eb864fb022040d0a8404c3a6a99'
    'fddabdc87aaa815bd1335c925caef6c0d24269c1021c201f01'
)
CHANGED_XFP_ONLY_PSBT = (
    'cHNidP8BAFICAAAAAdCY9FT9rWSStDGwGoWC947NGy5g/xy7wDK8uDNG6EMLAAAAAAD/////AXjmAAAAAAAAFgAUPaCk'
    'foWNVRUDKK1QrM38LU/bDVwAAAAAAAEAUgIAAAABIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIAAAAAAP//'
    '//8BYOoAAAAAAAAWABTQxKPvCemXtumeOX5Rj+PkGhGMoQAAAAABAR9g6gAAAAAAABYAFNDEo+8J6Ze26Z45flGP4+Qa'
    'EYyhIgYC56slN7XUnpcDCargbp5J82zhyf671E7I4NHMoLT5wxkY3q2+71QAAIABAACAAAAAgAAAAAAAAAAAAAA='
)
MULTISIG_SIGNED_PSBT = (
    'cHNidP8BAFICAAAAAeELhlhWmxScWoIxlrzZUca7Ej9/zkXrMRlvdCAaBU6hAAAAAAD/////AXjmAAAAAAAAFgAUPaCk'
    'foWNVRUDKK1QrM38LU/bDVwAAAAAAAEAXgIAAAABMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMzMAAAAAAP//'
    '//8BYOoAAAAAAAAiACA+bjo5tUnYqrLjwy8B7wVw0bfRcFcNT6tZxViC/HeeFQAAAAABAStg6gAAAAAAACIAID5uOjm1'
    'SdiqsuPDLwHvBXDRt9FwVw1Pq1nFWIL8d54VIgIDC5DtLoa61/Kk/pdpu0F9e6nKoRJIB9v7Ni377rZefgFHMEQCIBOa'
    'KMAxJxRpGBhM68BM56YPCsZa2V0AdflS81Wo3TZ8AiA5TsUqGK4/rRMSSxgJR/ZMOoJKFiHQY1Rv0X1Q1Yr4gwEBBUdS'
    'IQMLkO0uhrrX8qT+l2m7QX17qcqhEkgH2/s2Lfvutl5+ASEDqpO2pw7SFlivL6/Mc0TMxb/wcDzYcr2dnwaCXgLyFFxS'
    'riIGAwuQ7S6GutfypP6XabtBfXupyqESSAfb+zYt++62Xn4BHHPF2gowAACAAQAAgAAAAIACAACAAAAAAAAAAAAiBgOq'
    'k7anDtIWWK8vr8xzRMzFv/BwPNhyvZ2fBoJeAvIUXBy4aI3xMAAAgAEAAIAAAACAAgAAgAAAAAAAAAAAAAA='
)
RESCAN_P2WPKH_PSBT = (
    'cHNidP8BAHsCAAAAAqFRHdoFdF2DfbWGx3tLQYc/I4QFid/Ov13/6xLC3qwwAAAAAAD/////0Jj0VP2tZJK0MbAahYL3'
    'js0bLmD/HLvAMry4M0boQwsAAAAAAP////8BuIIBAAAAAAAWABQ9oKR+hY1VFQMorVCszfwtT9sNXAAAAAAAAQBSAgAA'
    'AAEREREREREREREREREREREREREREREREREREREREREREQAAAAAA/////wFAnAAAAAAAABYAFJIMp9bmS7kM0qeWI1TI'
    'SNJSA4WDAAAAAAEBH0CcAAAAAAAAFgAUkgyn1uZLuQzSp5YjVMhI0lIDhYMiBgJiZ7MSsv8wv+MLa8xOUh6WUUJUfPMr'
    'xF+tm9cKdwIzjxi4aI3xVAAAgAEAAIAAAACAAAAAAAAAAAAAAQBSAgAAAAEiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIiIi'
    'IiIiIiIiIgAAAAAA/////wFg6gAAAAAAABYAFNDEo+8J6Ze26Z45flGP4+QaEYyhAAAAAAEBH2DqAAAAAAAAFgAU0MSj'
    '7wnpl7bpnjl+UY/j5BoRjKEiAgLnqyU3tdSelwMJquBunknzbOHJ/rvUTsjg0cygtPnDGUgwRQIhALF8jd5eb0Uar5f1'
    'NKpLkIjupgC8/YYTpsrvf6TO3gB0AiAjKDOMdBtZKd+cE+N5YlMO8zs/QBXGPBqLT0YM+BTkBwEBAwQBAAAAIgYC56sl'
    'N7XUnpcDCargbp5J82zhyf671E7I4NHMoLT5wxkYc8XaClQAAIABAACAAAAAgAAAAAAAAAAAAAA='
)
FIRST_P2TR_PSBT = (
    'cHNidP8BAHsCAAAAAqyhsaS+fVz4HK1dqiAjkb68ZbE6dOYuWMCxBNmvQ07vAAAAAAD/////25FDwIJaDXOi1yhUyVAI'
    'kcRvRIz9PI1FoVG0LiXP6KAAAAAAAP////8BuIIBAAAAAAAWABQ9oKR+hY1VFQMorVCszfwtT9sNXAAAAAAAAQBeAgAA'
    'AAFERERERERERERERERERERERERERERERERERERERERERAAAAAAA/////wFAnAAAAAAAACJRICk0Ecc49JLUa73qjqzz'
    'QTT1F/Jf3bjhM23Gv93Ffmk8AAAAAAEBK0CcAAAAAAAAIlEgKTQRxzj0ktRrveqOrPNBNPUX8l/duOEzbca/3cV+aTwh'
    'Fp/whzIofcoGI0PPQ/dj6oTc1ANIod1vkJVr6wxZwzuUGQC4aI3xVgAAgAEAAIAAAACAAAAAAAAAAAABFyCf8IcyKH3K'
    'BiNDz0P3Y+qE3NQDSKHdb5CVa+sMWcM7lAABAF4CAAAAAVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVAAAA'
    'AAD/////AWDqAAAAAAAAIlEgO4KysqkYUxXab4DaXwbQRA2KXhRX+pM4fC2RnIbsh4YAAAAAAQErYOoAAAAAAAAiUSA7'
    'grKyqRhTFdpvgNpfBtBEDYpeFFf6kzh8LZGchuyHhiEWVTVcqDyXPx2Xzg44Q8hdeJBa8WtNxTG8SI5XIS0jARYZAHPF'
    '2gpWAACAAQAAgAAAAIAAAAAAAAAAAAEXIFU1XKg8lz8dl84OOEPIXXiQWvFrTcUxvEiOVyEtIwEWAAA='
)
RESCAN_P2TR_PSBT = (
    'cHNidP8BAHsCAAAAAqyhsaS+fVz4HK1dqiAjkb68ZbE6dOYuWMCxBNmvQ07vAAAAAAD/////25FDwIJaDXOi1yhUyVAI'
    'kcRvRIz9PI1FoVG0LiXP6KAAAAAAAP////8BuIIBAAAAAAAWABQ9oKR+hY1VFQMorVCszfwtT9sNXAAAAAAAAQBeAgAA'
    'AAFERERERERERERERERERERERERERERERERERERERERERAAAAAAA/////wFAnAAAAAAAACJRICk0Ecc49JLUa73qjqzz'
    'QTT1F/Jf3bjhM23Gv93Ffmk8AAAAAAEBK0CcAAAAAAAAIlEgKTQRxzj0ktRrveqOrPNBNPUX8l/duOEzbca/3cV+aTwh'
    'Fp/whzIofcoGI0PPQ/dj6oTc1ANIod1vkJVr6wxZwzuUGQC4aI3xVgAAgAEAAIAAAACAAAAAAAAAAAABFyCf8IcyKH3K'
    'BiNDz0P3Y+qE3NQDSKHdb5CVa+sMWcM7lAABAF4CAAAAAVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVVAAAA'
    'AAD/////AWDqAAAAAAAAIlEgO4KysqkYUxXab4DaXwbQRA2KXhRX+pM4fC2RnIbsh4YAAAAAAQErYOoAAAAAAAAiUSA7'
    'grKyqRhTFdpvgNpfBtBEDYpeFFf6kzh8LZGchuyHhgEDBAAAAAAhFlU1XKg8lz8dl84OOEPIXXiQWvFrTcUxvEiOVyEt'
    'IwEWGQBzxdoKVgAAgAEAAIAAAACAAAAAAAAAAAABFyBVNVyoPJc/HZfODjhDyF14kFrxa03FMbxIjlchLSMBFgETQOhJ'
    '6g88W1OdCUcP3S60j45UwZxVDD1rZks+Ryi3OpffCGUUXSFBD5M5zz07uHgWuD5ef3WfBY9ThCHHMV70r8MAAA=='
)

# Passport's Taproot signatures have random nonces, so only their form is checked here.
MULTISIG_FIRST_PSBT = (
    'cHNidP8BAHsCAAAAAk1oN9alh7c8YXi/mKDvA7RCAIKbWZNNjL+ItmZRMYmdAAAAAAD/////u11s9yqStbksPGrQEl3b'
    'iqogAPxZ6ftsmW0bjhdr8hcAAAAAAP////8BuIIBAAAAAAAWABQ9oKR+hY1VFQMorVCszfwtT9sNXAAAAAAAAQBeAgAA'
    'AAF3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3dwAAAAAA/////wFAnAAAAAAAACIAID5uOjm1SdiqsuPDLwHv'
    'BXDRt9FwVw1Pq1nFWIL8d54VAAAAAAEBK0CcAAAAAAAAIgAgPm46ObVJ2Kqy48MvAe8FcNG30XBXDU+rWcVYgvx3nhUi'
    'AgMLkO0uhrrX8qT+l2m7QX17qcqhEkgH2/s2Lfvutl5+AUgwRQIhALYE0M65igPTzw7lM3Mw3I2kd+kYvGkdNPi+YP5N'
    'dUcuAiB7AmagjWNEdgFQ2zL74A0YV09Vx61WUmyj1cqVOES7rwEBAwQBAAAAAQVHUiEDC5DtLoa61/Kk/pdpu0F9e6nK'
    'oRJIB9v7Ni377rZefgEhA6qTtqcO0hZYry+vzHNEzMW/8HA82HK9nZ8Ggl4C8hRcUq4iBgMLkO0uhrrX8qT+l2m7QX17'
    'qcqhEkgH2/s2Lfvutl5+ARxzxdoKMAAAgAEAAIAAAACAAgAAgAAAAAAAAAAAIgYDqpO2pw7SFlivL6/Mc0TMxb/wcDzY'
    'cr2dnwaCXgLyFFwcuGiN8TAAAIABAACAAAAAgAIAAIAAAAAAAAAAAAABAF4CAAAAAYiIiIiIiIiIiIiIiIiIiIiIiIiI'
    'iIiIiIiIiIiIiIiIAAAAAAD/////AWDqAAAAAAAAIgAgJiV2c+wOu51NvVohlhZFWm3K2THzOe3jt+T33YteXCsAAAAA'
    'AQErYOoAAAAAAAAiACAmJXZz7A67nU29WiGWFkVabcrZMfM57eO35Pfdi15cKwEFR1IhAo9DY89LkXlnRGmOzk/PH8zt'
    'S6Q51C34LPpDlMPZFTm+IQNolXLiiw/tqdaYHAI32eXe2/7BbecUP2gKAu1dFZ91h1KuIgYDaJVy4osP7anWmBwCN9nl'
    '3tv+wW3nFD9oCgLtXRWfdYccc8XaCjAAAIABAACAAAAAgAIAAIAAAAAAAQAAACIGAo9DY89LkXlnRGmOzk/PH8ztS6Q5'
    '1C34LPpDlMPZFTm+HLhojfEwAACAAQAAgAAAAIACAACAAAAAAAEAAAAAAA=='
)
MULTISIG_FIRST_SIG = unhexlify(
    '30450221009d4ccb44c47177f97c062b5084e51e845bc1f2612914c32bbe3081fc7a36267c02204e0d25ddf5e248'
    '8e1517fd2c69bf6d7f8a7cfa3b32753ee7def3b5287724786401'
)
MULTISIG_RESCAN_PSBT = (
    'cHNidP8BAHsCAAAAAk1oN9alh7c8YXi/mKDvA7RCAIKbWZNNjL+ItmZRMYmdAAAAAAD/////u11s9yqStbksPGrQEl3b'
    'iqogAPxZ6ftsmW0bjhdr8hcAAAAAAP////8BuIIBAAAAAAAWABQ9oKR+hY1VFQMorVCszfwtT9sNXAAAAAAAAQBeAgAA'
    'AAF3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3dwAAAAAA/////wFAnAAAAAAAACIAID5uOjm1SdiqsuPDLwHv'
    'BXDRt9FwVw1Pq1nFWIL8d54VAAAAAAEBK0CcAAAAAAAAIgAgPm46ObVJ2Kqy48MvAe8FcNG30XBXDU+rWcVYgvx3nhUi'
    'AgMLkO0uhrrX8qT+l2m7QX17qcqhEkgH2/s2Lfvutl5+AUgwRQIhALYE0M65igPTzw7lM3Mw3I2kd+kYvGkdNPi+YP5N'
    'dUcuAiB7AmagjWNEdgFQ2zL74A0YV09Vx61WUmyj1cqVOES7rwEBAwQBAAAAAQVHUiEDC5DtLoa61/Kk/pdpu0F9e6nK'
    'oRJIB9v7Ni377rZefgEhA6qTtqcO0hZYry+vzHNEzMW/8HA82HK9nZ8Ggl4C8hRcUq4iBgMLkO0uhrrX8qT+l2m7QX17'
    'qcqhEkgH2/s2Lfvutl5+ARxzxdoKMAAAgAEAAIAAAACAAgAAgAAAAAAAAAAAIgYDqpO2pw7SFlivL6/Mc0TMxb/wcDzY'
    'cr2dnwaCXgLyFFwcuGiN8TAAAIABAACAAAAAgAIAAIAAAAAAAAAAAAABAF4CAAAAAYiIiIiIiIiIiIiIiIiIiIiIiIiI'
    'iIiIiIiIiIiIiIiIAAAAAAD/////AWDqAAAAAAAAIgAgJiV2c+wOu51NvVohlhZFWm3K2THzOe3jt+T33YteXCsAAAAA'
    'AQErYOoAAAAAAAAiACAmJXZz7A67nU29WiGWFkVabcrZMfM57eO35Pfdi15cKyICA2iVcuKLD+2p1pgcAjfZ5d7b/sFt'
    '5xQ/aAoC7V0Vn3WHSDBFAiEAnUzLRMRxd/l8BitQhOUehFvB8mEpFMMrvjCB/Ho2JnwCIE4NJd314kiOFRf9LGm/bX+K'
    'fPo7MnU+597ztSh3JHhkAQEDBAEAAAABBUdSIQKPQ2PPS5F5Z0Rpjs5Pzx/M7UukOdQt+Cz6Q5TD2RU5viEDaJVy4osP'
    '7anWmBwCN9nl3tv+wW3nFD9oCgLtXRWfdYdSriIGA2iVcuKLD+2p1pgcAjfZ5d7b/sFt5xQ/aAoC7V0Vn3WHHHPF2gow'
    'AACAAQAAgAAAAIACAACAAAAAAAEAAAAiBgKPQ2PPS5F5Z0Rpjs5Pzx/M7UukOdQt+Cz6Q5TD2RU5vhy4aI3xMAAAgAEA'
    'AIAAAACAAgAAgAAAAAABAAAAAAA='
)
MULTISIG_PUBKEY = unhexlify('03689572e28b0feda9d6981c0237d9e5dedbfec16de7143f680a02ed5d159f7587')
# The 2-of-2 wallet, as the registered wallet Passport would find for these inputs.
MULTISIG_XPUBS = (
    (int.from_bytes(XFP, 'little'), "m/48'/1'/0'/2'",
     'tpubDFH9dgzveyD8zTbPUFuLrGmCydNvxehyNdUXKJAQN8x4aZ4j6UZqGfnqFrD4NqyaTVGKbvEW54tsvPTK2UoSbCC1PJY8iCNiwTL3RWZEheQ'),
    (int.from_bytes(unhexlify('b8688df1'), 'little'), "m/48'/1'/0'/2'",
     'tpubDEfobrrtptRTbKf4gysDhoabneABDTAcdj3Vbn4XwPsLE2pmqpizSPRG6zHsbAMuiSgWmWPsYCLHTKTPpyrGJ5rAoTpKoQNZcxodiPf2tSJ'),
)
MULTISIG_WALLET_CASES = ('multisig-first', 'multisig-rescan')
TAPROOT = 'taproot'

# The PSBT, Passport's signature, and the review's warnings.
CASES = {
    'p2wpkh': (P2WPKH_PSBT, P2WPKH_SIG, []),
    'p2pkh': (P2PKH_PSBT, P2PKH_SIG, []),
    'p2sh-p2wpkh': (P2SH_P2WPKH_PSBT, P2SH_P2WPKH_SIG, []),
    'p2tr': (P2TR_PSBT, P2TR_SIG, []),
    'signed': (SIGNED_PSBT, P2WPKH_SIG, ['Partially Signed Already']),
    'no-derivation': (NO_DERIVATION_PSBT, P2WPKH_SIG, []),
    # Passport can't vouch for the amount of an input it doesn't sign.
    'changed-xfp': (CHANGED_XFP_PSBT, CHANGED_XFP_SIG, ['Unverified Fee']),
    'changed-xfp-only': (CHANGED_XFP_ONLY_PSBT, None, None),
    'multisig-signed': (MULTISIG_SIGNED_PSBT, None, ['Already Signed']),
    # Passport's own signature isn't another party's.
    'rescan-p2wpkh': (RESCAN_P2WPKH_PSBT, None, ['Already Signed']),
    'first-p2tr': (FIRST_P2TR_PSBT, TAPROOT, []),
    'rescan-p2tr': (RESCAN_P2TR_PSBT, None, ['Already Signed']),
    # "Already Signed" only once Passport has nothing left to sign.
    'multisig-first': (MULTISIG_FIRST_PSBT, (MULTISIG_PUBKEY, MULTISIG_FIRST_SIG), []),
    'multisig-rescan': (MULTISIG_RESCAN_PSBT, None, ['Already Signed']),
}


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
    psbt_base64, signature, warnings = CASES[CASE]
    raw = a2b_base64(psbt_base64)
    parsed = psbtObject.read_psbt(BytesIO(raw))
    if CASE in MULTISIG_WALLET_CASES:
        parsed.active_multisig = MultisigWallet('Vault', (2, 2), MULTISIG_XPUBS, -1, addr_fmt=AF_P2WSH,
                                                chain_type='TBTC')
    await parsed.validate()
    parsed.consider_inputs()
    if warnings is None:
        # No key here is Passport's, so there is nothing to review.
        try:
            parsed.consider_keys()
        except IncorrectActiveKey:
            return
        raise AssertionError('No error for a PSBT without a key of ours')
    parsed.consider_keys()
    parsed.consider_outputs()
    assert [label for label, _ in parsed.warnings] == warnings, parsed.warnings
    # Every input counts toward the fee, Passport's or not.
    assert parsed.calculate_fee() == 1000

    signed = []

    async def on_signed(error_msg, error_code):
        signed.append((error_msg, error_code))

    await sign_psbt_task(on_signed, parsed)
    assert signed == [(None, None)], signed

    out = BytesIO()
    parsed.serialize(out)
    before = maps(raw)
    after = maps(out.getvalue())
    assert len(after) == len(before)
    for index, (old, new) in enumerate(zip(before, after)):
        if signature and index == 2:
            # Passport's input, after the global map and the first input.
            added = fields(new) - fields(old)
            assert fields(old) < fields(new)
            if signature == TAPROOT:
                (key, value), = [item for item in added if item[0] == bytes([PSBT_IN_TAP_KEY_SIG])]
                assert len(value) == 64
                added.remove((key, value))
                assert added == {field(PSBT_IN_SIGHASH_TYPE, pack('<I', SIGHASH_DEFAULT))}
            else:
                pubkey, signature = signature if isinstance(signature, tuple) else (PUBKEY, signature)
                assert added == {field(PSBT_IN_SIGHASH_TYPE, pack('<I', SIGHASH_ALL)),
                                 field(PSBT_IN_PARTIAL_SIG, signature, pubkey)}
        else:
            assert new == old, index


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
