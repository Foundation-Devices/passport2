# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# With Require Existing, signing a PSBT for a multisig wallet that isn't in use says
# why: the wallet isn't on Passport, or its saved copy is refused. Only the exact
# wallet, its cosigners in any order, counts as the refused one. Ask to Import gives
# the same refusal. A real PSBT goes through signing's own checks, from flash.

import chains
import common
import history
import pages
import stash
import trezorcrypto
import uasyncio as asyncio
import ustruct

import flows.import_multisig_wallet_flow as multisig_flow_module
from flows import sign_psbt_common_flow
from flows.sign_psbt_common_flow import SignPsbtCommonFlow
from multisig_wallet import MultisigWallet
from public_constants import (AF_P2SH, AF_P2WSH, MUSIG_ASK, MUSIG_REQUIRE, PSBT_GLOBAL_UNSIGNED_TX,
                              PSBT_GLOBAL_XPUB, PSBT_IN_BIP32_DERIVATION, PSBT_IN_WITNESS_SCRIPT,
                              PSBT_IN_WITNESS_UTXO, TXN_INPUT_OFFSET)
from registration_mac import RegistrationKey
from serializations import CTxOut, ser_string
from utils import str_to_keypath

UNKNOWN = ("This transaction uses a multisig wallet that isn't on Passport yet. Export the wallet from your "
           'software wallet, import it on Passport, then try again.')
REFUSED = "This multisig wallet can't be verified. Delete it and import it again from your coordinator."
NOT_EXISTING = 'XPUBs in PSBT do not match any existing wallet as required by multisig policy'
NEEDS_APPROVAL = 'This multisig wallet needs your approval. Open the wallet and select Check Wallet, then try again.'
H = 0x80000000
ACCOUNT = [48 | H, H, H, 2 | H]
DERIVATION = "m/48'/0'/0'/2'"
ROOT = trezorcrypto.bip32.from_seed(bytes(range(64)), 'secp256k1')
COSIGNER = trezorcrypto.bip32.from_seed(bytes(range(64, 128)), 'secp256k1')
BTC = chains.get_chain('BTC')
shown = []


class Seed:
    def fetch(self):
        return bytearray(range(1, 73))


class MemorySettings:
    temporary_mode = False

    def __init__(self, values):
        self.current = values

    def get(self, key, default=None):
        return self.current.get(key, default)

    def set(self, key, value):
        self.current[key] = value


class Flash:
    # The PSBT in external flash, where signing reads it.
    data = b''

    def read(self, address, buf):
        start = address - TXN_INPUT_OFFSET
        buf[:] = self.data[start:start + len(buf)] + bytes(max(0, start + len(buf) - len(self.data)))


class OwnSeed:
    # Passport's own xpub is checked against the seed.
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def derive_path(self, deriv):
        return node_at(ROOT, str_to_keypath(0, deriv)[1:])


class ErrorPage:
    def __init__(self, text=None, **_kwargs):
        shown.append(text)

    async def show(self):
        return True


async def spinner_task(_text, task, args=(), **_options):
    results = []

    async def on_done(*result):
        results.append(result)

    await task(on_done, *args)
    return results[0]


def node_at(root, path):
    node = root.clone()
    for element in path:
        node.derive(element)
    return node


def cosigner(root):
    return (root.my_fingerprint(), DERIVATION, BTC.serialize_public(node_at(root, ACCOUNT), AF_P2SH))


def field(key, value):
    return ser_string(key) + ser_string(value)


def make_psbt():
    # A 2-of-2 P2WSH spend, its cosigner listed first.
    roots = (COSIGNER, ROOT)
    keys = [node_at(root, ACCOUNT + [0, 0]).public_key() for root in roots]
    script = b'\x52' + b''.join(b'\x21' + key for key in sorted(keys)) + b'\x52\xae'
    txin = b'\x11' * 32 + ustruct.pack('<I', 0) + b'\x00' + ustruct.pack('<I', 0xfffffffd)
    txout = CTxOut(90000, b'\x00\x14' + b'\x22' * 20).serialize()
    txn = ustruct.pack('<i', 2) + b'\x01' + txin + b'\x01' + txout + ustruct.pack('<I', 0)
    data = b'psbt\xff' + field(bytes([PSBT_GLOBAL_UNSIGNED_TX]), txn)
    for root in roots:
        node = node_at(root, ACCOUNT)
        xpub = (ustruct.pack('>I', 0x0488B21E) + bytes([node.depth()]) +
                ustruct.pack('>II', node.fingerprint(), node.child_num()) + node.chain_code() + node.public_key())
        data += field(bytes([PSBT_GLOBAL_XPUB]) + xpub, ustruct.pack('<5I', root.my_fingerprint(), *ACCOUNT))
    data += b'\x00'
    spk = b'\x00\x20' + trezorcrypto.sha256(script).digest()
    data += field(bytes([PSBT_IN_WITNESS_UTXO]), CTxOut(100000, spk).serialize())
    data += field(bytes([PSBT_IN_WITNESS_SCRIPT]), script)
    for root, key in zip(roots, keys):
        origin = ustruct.pack('<7I', root.my_fingerprint(), *(ACCOUNT + [0, 0]))
        data += field(bytes([PSBT_IN_BIP32_DERIVATION]) + key, origin)
    return data + b'\x00' + b'\x00'


def save_vault(M, mac):
    # The PSBT's wallet, or a 1-of-2 one with the same keys, saved with or without a
    # MAC that doesn't match.
    vault = MultisigWallet('Vault', (M, 2), [cosigner(ROOT), cosigner(COSIGNER)], 'vault-id',
                           addr_fmt=AF_P2WSH, deriv=DERIVATION)
    with RegistrationKey() as key:
        record = key.sign(vault)
    if mac is None:
        record[3].pop('mac')
    else:
        record[3]['mac'] = mac
    common.settings.set('multisig', [record])


async def check(policy, expected):
    # Signing stops at an error page that shows this.
    common.settings.set('multisig_policy', policy)
    shown.clear()
    assert await SignPsbtCommonFlow(len(common.sf.data)).run() is None
    assert shown == [expected], shown


async def run_tests():
    common.sf.data = make_psbt()
    unknown = [UNKNOWN, 'Technical details\n\n' + NOT_EXISTING]

    # Not on Passport.
    await check(MUSIG_REQUIRE, unknown)

    # Saved and refused: the refusal, as when importing it.
    save_vault(2, '00' * 32)
    await check(MUSIG_REQUIRE, REFUSED)
    await check(MUSIG_ASK, REFUSED)

    # Saved and held back.
    save_vault(2, None)
    await check(MUSIG_REQUIRE, NEEDS_APPROVAL)

    # A refused wallet that differs is another wallet.
    save_vault(1, '00' * 32)
    await check(MUSIG_REQUIRE, unknown)


originals = (common.settings, common.pa, common.sf, stash.SensitiveValues, history.load, pages.ErrorPage,
             multisig_flow_module.ErrorPage, sign_psbt_common_flow.spinner_task)
try:
    common.settings = MemorySettings({'xfp': ROOT.my_fingerprint()})
    common.pa = Seed()
    common.sf = Flash()
    stash.SensitiveValues = OwnSeed
    # The history of spent amounts is kept in flash.
    history.load = lambda: None
    pages.ErrorPage = multisig_flow_module.ErrorPage = ErrorPage
    sign_psbt_common_flow.spinner_task = spinner_task
    asyncio.run(run_tests())
finally:
    (common.settings, common.pa, common.sf, stash.SensitiveValues, history.load, pages.ErrorPage,
     multisig_flow_module.ErrorPage, sign_psbt_common_flow.spinner_task) = originals

return_value.write(b'OK')
