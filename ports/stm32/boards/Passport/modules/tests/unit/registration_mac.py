# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Multisig wallets and wallet policies are used, and backed up, only when their MAC
# keyed from the seed matches. Checked with MicroPython's crypto, and the settings
# store for a temporary seed.

import chains
import common
import export
import stash
import trezorcrypto
import uasyncio as asyncio
import ujson

from ext_settings import ExtSettings
from multisig_wallet import MultisigWallet
from public_constants import AF_P2SH, AF_P2WSH
from registration_mac import HELD, REFUSED, VERIFIED, RegistrationKey
from tasks.save_multisig_wallet_task import save_multisig_wallet_task
from utils import xfp2str
from wallet_policy import MiniscriptPolicy, WalletPolicyRegistry

SECRET = bytes(range(1, 73))
TEMPORARY_SECRET = bytes(range(73, 145))
DERIVATION = "m/48'/0'/0'/2'"


class Fields:
    mac = None

    def mac_fields(self):
        return ['multisig', 2, 2, 14, 'BTC', 0x11111111, DERIVATION, 'xpub-a', 0x22222222, DERIVATION, 'xpub-b']

    def serialize(self):
        return self.mac


# The MAC the host tests compute with CPython for the same fields.
with RegistrationKey(SECRET) as key:
    assert key.sign(Fields()) == '8d1b2cfd5e2edbfc78367b0ad14f96584da75acd329a43c35398289239926324'
    derived = key.key
assert derived == bytes(32)
assert key.key is None


class Seed:
    def __init__(self):
        self.fetched = []

    def fetch(self):
        secret = bytearray(SECRET)
        self.fetched.append(secret)
        return secret


def node_at(root, path):
    node = root.clone()
    for element in path:
        node.derive(element)
    return node


ROOT = trezorcrypto.bip32.from_seed(bytes(range(64)), 'secp256k1')
COSIGNER = trezorcrypto.bip32.from_seed(bytes(range(64, 128)), 'secp256k1')
OTHER = trezorcrypto.bip32.from_seed(bytes(range(128, 192)), 'secp256k1')
MY_XFP = ROOT.my_fingerprint()
MULTISIG_PATH = (0x80000000 | 48, 0x80000000, 0x80000000, 0x80000000 | 2)
POLICY_PATH = (0x80000000 | 84, 0x80000000, 0x80000000)
BTC = chains.get_chain('BTC')


def multisig_key(root):
    return (root.my_fingerprint(), DERIVATION, BTC.serialize_public(node_at(root, MULTISIG_PATH), AF_P2SH))


def wallet(name, cosigner):
    return MultisigWallet(name, (2, 2), [multisig_key(ROOT), multisig_key(cosigner)], name,
                          addr_fmt=AF_P2WSH, deriv=DERIVATION)


def policy_key(root):
    return "[%s/84'/0'/0']%s" % (xfp2str(root.my_fingerprint()).lower(),
                                 BTC.serialize_public(node_at(root, POLICY_PATH)))


def names(items):
    return [item.name for item in items]


async def save(ms):
    results = []

    async def on_done(error):
        results.append(error)

    await save_multisig_wallet_task(on_done, ms)
    assert results == [None]


class MockFlash:
    def __init__(self, size):
        self.data = bytearray(b'\xff' * size)

    def read(self, address, buf):
        buf[:] = self.data[address:address + len(buf)]

    def write(self, address, buf):
        for i in range(len(buf)):
            self.data[address + i] &= buf[i]

    def wait_done(self):
        pass

    def is_busy(self):
        return False

    def sector_erase(self, address):
        self.data[address:address + 4096] = b'\xff' * 4096


SLOT_SIZE = 8192
SLOTS = range(SLOT_SIZE, SLOT_SIZE * 3, SLOT_SIZE)


class MemorySettings:
    temporary_mode = False

    def __init__(self):
        self.current = {}

    def get(self, key, default=None):
        return self.current.get(key, default)

    def set(self, key, value):
        self.current[key] = value

    def check_room(self, key, value, spare):
        pass

    def save(self):
        pass


class BackupValues:
    # What render_backup_contents() reads from the seed.
    mode = None
    node = ROOT
    secret = SECRET

    def __init__(self, **_kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def get_xfp(self):
        return MY_XFP


class MockSystem:
    def get_software_info(self):
        return ('v2.5.0', None, None, None, None)


def exported(text, key):
    for line in text.split('\n'):
        if line.startswith('setting.%s = ' % key):
            return ujson.loads(line.split(' = ', 1)[1])
    return None


originals = (common.settings, common.pa, common.sf, common.system, stash.SensitiveValues)
try:
    seed = Seed()
    common.pa = seed
    settings = MemorySettings()
    common.settings = settings
    settings.set('xfp', MY_XFP)

    # The key comes from the Secure Element's secret, wiped once it's derived.
    asyncio.run(save(wallet('Kept', COSIGNER)))
    asyncio.run(save(wallet('Held', OTHER)))
    asyncio.run(save(wallet('Changed', OTHER)))
    assert seed.fetched and all(not any(secret) for secret in seed.fetched)

    records = settings.get('multisig')
    held = records[1]
    held[3].pop('mac')
    # Someone who can rewrite the flash puts their own key in place of a cosigner's.
    changed = records[2]
    changed[2][1] = (changed[2][1][0], records[0][2][1][1])
    settings.set('multisig', records)
    assert [state for _, state in MultisigWallet.list_states()] == [VERIFIED, HELD, REFUSED]
    assert names(MultisigWallet.iter_wallets()) == ['Kept']

    registry = WalletPolicyRegistry(settings)
    registry.save(MiniscriptPolicy('Kept policy', 'BTC', 'wsh(pk(@0/**))', (policy_key(ROOT),), (0,)))
    registry.save(MiniscriptPolicy('Held policy', 'BTC', 'wsh(or_d(pk(@0/**),and_v(v:pk(@1/**),older(65535))))',
                                   (policy_key(ROOT), policy_key(COSIGNER)), (0,)))
    policies = settings.get('wallet_policies')
    policies[1].pop('mac')
    settings.set('wallet_policies', policies)
    assert names(registry.iter_policies()) == ['Kept policy']

    # A backup holds only the registrations whose MAC matches: restoring adds the MAC again.
    stash.SensitiveValues = BackupValues
    common.system = MockSystem()
    text = export.render_backup_contents()
    stash.SensitiveValues = originals[4]
    assert [record[0] for record in exported(text, 'multisig')] == ['Kept']
    assert [record['n'] for record in exported(text, 'wallet_policies')] == ['Kept policy']

    # A temporary seed's registrations have its own MAC and stay in memory.
    common.sf = MockFlash(SLOT_SIZE * 3)
    settings = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
    common.settings = settings
    settings.set('multisig', [records[0]])
    flash = bytes(common.sf.data)
    fetches = len(seed.fetched)
    temporary_seed = bytearray(TEMPORARY_SECRET)
    settings.enter_temporary_mode()
    settings.set_volatile('temporary_seed', temporary_seed)
    assert MultisigWallet.list_states() == []
    settings.set('multisig', [list(records[0])])
    assert [state for _, state in MultisigWallet.list_states()] == [REFUSED]
    settings.set('multisig', [])
    asyncio.run(save(MultisigWallet('Temporary', (2, 2), [multisig_key(COSIGNER), multisig_key(OTHER)], 't',
                                    addr_fmt=AF_P2WSH, deriv=DERIVATION)))
    assert names(MultisigWallet.iter_wallets()) == ['Temporary']
    assert len(seed.fetched) == fetches
    assert temporary_seed == TEMPORARY_SECRET
    assert common.sf.data == flash

    settings.exit_temporary_mode()
    assert names(MultisigWallet.iter_wallets()) == ['Kept']
finally:
    common.settings, common.pa, common.sf, common.system, stash.SensitiveValues = originals

return_value.write(b'OK')
