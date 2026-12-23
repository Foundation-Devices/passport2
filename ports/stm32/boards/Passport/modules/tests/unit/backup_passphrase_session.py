# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A backup holds the seed without its passphrase, so a backup made during a
# passphrase session keeps the base wallet's multisig wallets and wallet policies,
# and none of the passphrase wallet's. It keeps every wallet's accounts and derived
# keys, unless Backup Privacy is on: then it keeps only the base wallet's.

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


def details(xfp, name):
    # What Passport saves for one wallet as it's used.
    return ({'name': name, 'acct_num': 1, 'xfp': xfp},
            {'name': name + ' key', 'index': 0, 'tn': 0, 'xfp': xfp, 'hidden': False},
            '0.%d.1/8' % xfp,
            'ext.casa.enabled.' + xfp2str(xfp))


def check_details(text, kept, left_out):
    # Every record of the wallets in kept, and nothing that names one in left_out.
    assert value(text, 'setting.accounts') == [LEGACY_ACCOUNT] + [item[0] for item in kept]
    assert value(text, 'setting.derived_keys') == [item[1] for item in kept]
    addrs = {'84_0': 3, '0.%s.0/8' % xfp2str(BASE.my_fingerprint()): 4}
    addrs.update({item[2]: 5 for item in kept})
    assert value(text, 'setting.next_addrs') == addrs
    for item in kept:
        assert value(text, 'setting.' + item[3]) is True
    for item in left_out:
        assert value(text, 'setting.' + item[3]) is None
        xfp = item[0]['xfp']
        assert item[0]['name'] not in text and str(xfp) not in text and xfp2str(xfp) not in text


# Saved before accounts named their wallet.
LEGACY_ACCOUNT = {'name': 'Old', 'acct_num': 2}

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

    base = details(BASE.my_fingerprint(), 'Everyday')
    hidden = details(HIDDEN.my_fingerprint(), 'Vacation')
    settings.set('accounts', [LEGACY_ACCOUNT, base[0], hidden[0]])
    settings.set('derived_keys', [base[1], hidden[1]])
    settings.set('next_addrs', {'84_0': 3, '0.%s.0/8' % xfp2str(BASE.my_fingerprint()): 4,
                                base[2]: 5, hidden[2]: 5})
    settings.set(base[3], True)
    settings.set(hidden[3], True)

    stash.set_passphrase(PASSPHRASE)
    with stash.SensitiveValues() as sv:
        sv.capture_xpub()
    assert settings.get('xfp') == HIDDEN.my_fingerprint()

    text = export.render_backup_contents()
    assert value(text, 'xfp') == xfp2str(BASE.my_fingerprint())
    assert [record[0] for record in value(text, 'setting.multisig')] == ['Base']
    assert [record['n'] for record in value(text, 'setting.wallet_policies')] == ['Base policy']
    check_details(text, [base, hidden], [])

    # The setting, during the passphrase session and after it.
    settings.set('backup_privacy', True)
    before = {key: ujson.dumps(val) for key, val in settings.current.items()}
    text = export.render_backup_contents()
    check_details(text, [base], [hidden])
    # Only the backup leaves them out.
    assert {key: ujson.dumps(val) for key, val in settings.current.items()} == before

    stash.set_passphrase('')
    with stash.SensitiveValues() as sv:
        sv.capture_xpub()
    assert settings.get('xfp') == BASE.my_fingerprint()
    check_details(export.render_backup_contents(), [base], [hidden])

    settings.set('backup_privacy', False)
    check_details(export.render_backup_contents(), [base, hidden], [])
finally:
    common.settings, common.pa, common.system = originals

return_value.write(b'OK')
