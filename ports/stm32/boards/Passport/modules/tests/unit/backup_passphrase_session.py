# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A backup holds the seed without its passphrase, so a backup made during a
# passphrase session keeps the base wallet's multisig wallets and wallet policies,
# and none of the passphrase wallet's.

import chains
import common
import export
import stash
import trezorcrypto
import ujson

from ext_settings import ExtSettings
from multisig_wallet import MultisigWallet
from public_constants import AF_P2SH, AF_P2WSH
from registration_mac import RegistrationKey
from utils import xfp2str
from wallet_policy import MiniscriptPolicy, WalletPolicyRegistry

# abandon ... about
SECRET = stash.SecretStash.encode(seed_bits=bytes(16))
PASSPHRASE = 'hidden'
DERIVATION = "m/48'/0'/0'/2'"
MULTISIG_PATH = (0x80000000 | 48, 0x80000000, 0x80000000, 0x80000000 | 2)
POLICY_PATH = (0x80000000 | 84, 0x80000000, 0x80000000)
BTC = chains.get_chain('BTC')

BASE = stash.SecretStash.decode(SECRET)[2]
HIDDEN = stash.SecretStash.decode(SECRET, PASSPHRASE)[2]
COSIGNER = trezorcrypto.bip32.from_seed(bytes(range(64)), 'secp256k1')


class Seed:
    def is_secret_blank(self):
        return False

    def fetch(self):
        return bytearray(SECRET)


class MockSystem:
    def get_software_info(self):
        return ('v2.5.0', None, None, None, None)


def node_at(root, path):
    node = root.clone()
    for element in path:
        node.derive(element)
    return node


def wallet(name, root):
    keys = [(r.my_fingerprint(), DERIVATION, BTC.serialize_public(node_at(r, MULTISIG_PATH), AF_P2SH))
            for r in (root, COSIGNER)]
    return MultisigWallet(name, (2, 2), keys, name, addr_fmt=AF_P2WSH, deriv=DERIVATION)


def policy(name, root):
    xpub = BTC.serialize_public(node_at(root, POLICY_PATH))
    key = "[%s/84'/0'/0']%s" % (xfp2str(root.my_fingerprint()).lower(), xpub)
    return MiniscriptPolicy(name, 'BTC', 'wsh(pk(@0/**))', (key,), (0,))


def value(text, key):
    for line in text.split('\n'):
        if line.startswith(key + ' = '):
            return ujson.loads(line.split(' = ', 1)[1])
    return None


originals = (common.settings, common.pa, common.system)
try:
    common.pa = Seed()
    common.system = MockSystem()
    settings = ExtSettings(slots=[], slot_size=8192)
    common.settings = settings

    with RegistrationKey(SECRET) as key:
        settings.set('multisig', [key.sign(wallet('Base', BASE)), key.sign(wallet('Hidden', HIDDEN))])
    registry = WalletPolicyRegistry(settings)
    registry.save(policy('Base policy', BASE))
    registry.save(policy('Hidden policy', HIDDEN))

    stash.set_passphrase(PASSPHRASE)
    with stash.SensitiveValues() as sv:
        sv.capture_xpub()
    assert settings.get('xfp') == HIDDEN.my_fingerprint()

    text = export.render_backup_contents()
    assert value(text, 'xfp') == xfp2str(BASE.my_fingerprint())
    assert [record[0] for record in value(text, 'setting.multisig')] == ['Base']
    assert [record['n'] for record in value(text, 'setting.wallet_policies')] == ['Base policy']
finally:
    common.settings, common.pa, common.system = originals

return_value.write(b'OK')
