# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Apply a temporary seed and its wallet settings from an encrypted microSD backup, and check
# that nothing is saved: clearing the temporary seed or a restart brings the main wallet back.

import os

import backup_reader
import chains
import common
import compat7z
import settings_migration
import stash
import trezorcrypto
import uasyncio as asyncio
import ujson
from constants import BACKUP_FILE_HEADER
from errors import Error
from ext_settings import ExtSettings
from foundation import secp256k1
from multisig_wallet import MultisigWallet
from public_constants import AF_P2SH, AF_P2WPKH, AF_P2WSH, MUSIG_ASK, MUSIG_REQUIRE, MUSIG_SKIP
from registration_mac import VERIFIED
from tasks.get_seed_words_task import get_seed_words_task
from tasks.restore_backup_task import apply_temporary_seed_from_backup_task
from ubinascii import hexlify as b2a_hex
from utils import get_accounts, get_derived_keys, get_next_addr, is_extension_enabled, xfp2str
from wallet_policy import MiniscriptPolicy, WalletPolicyRegistry

PATH = 'temporary-seed-backup.7z'
CODE = '1111-2222-3333-4444-5555'
SIX_WORDS = 'able acid also apex aqua arch'
BTC = chains.get_chain('BTC')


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


class CardSlot:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class MockPa:
    def __init__(self):
        self.calls = []

    def change(self, new_secret=None):
        self.calls.append('change')

    async def new_main_secret(self, raw, chain=None):
        self.calls.append('new_main_secret')

    def fetch(self):
        self.calls.append('fetch')


def node_of(secret):
    return stash.SecretStash.decode(secret)[2]


def account_xpub(root, path, addr_type=None):
    node = root.clone()
    for element in path:
        node.derive(0x80000000 | element)
    return BTC.serialize_public(node, addr_type) if addr_type else BTC.serialize_public(node)


def policy_of(secret):
    root = node_of(secret)
    return MiniscriptPolicy('Single', 'BTC', 'wsh(pk(@0/**))', (
        "[%s/84'/0'/0']%s" % (xfp2str(root.my_fingerprint()).lower(), account_xpub(root, (84, 0, 0))),), (0,))


def wallet_settings(secret):
    # What a Passport in use has in its backup.
    root = node_of(secret)
    xfp = root.my_fingerprint()
    cosigner = node_of(stash.SecretStash.encode(seed_bits=bytes(range(40, 56))))
    deriv = "m/48'/0'/0'/2'"
    keys = [(node.my_fingerprint(), deriv, account_xpub(node, (48, 0, 0, 2), AF_P2SH)) for node in (root, cosigner)]
    return {
        'accounts': [{'name': 'Savings', 'acct_num': 1, 'xfp': xfp}, {'name': 'Everyday', 'acct_num': 0, 'xfp': xfp}],
        'derived_keys': [{'name': 'Child', 'tn': 0, 'index': 3, 'xfp': xfp}],
        'ext.casa.enabled.' + xfp2str(xfp): True,
        'multisig': [MultisigWallet('Vault', (1, 2), keys, 1, addr_fmt=AF_P2WSH, deriv=deriv).serialize()],
        'multisig_policy': MUSIG_ASK,
        'next_addrs': {'0.%d.1/%d' % (xfp, AF_P2WPKH): 7},
        'units': 'sats',
        'wallet_policies': [policy_of(secret).serialize()],
        # Wrong, and must come from the seed instead.
        'xfp': 0x11111111,
        'xpub': 'not this one',
        'root_xfp': 0x22222222,
        # The Passport's own. These would be saved to flash.
        'device_name': 'Other Passport',
        'pin_prefix_hash': 'ab' * 32,
        'screen_brightness': 5,
        'terms_ok': 1,
        # Neither the wallet's nor kept.
        'backup_quiz': True,
        'setup_mode': 'manual_done',
    }


def write_backup(secret, password, xprv=None, chain='BTC', settings=None):
    # The lines Passport writes.
    lines = [
        'chain = "%s"' % chain,
        'xprv = "%s"' % (xprv or chains.get_chain(chain).serialize_private(node_of(secret))),
        'raw_secret = "%s"' % b2a_hex(secret).rstrip(b'0').decode(),
    ]
    for key, value in (wallet_settings(secret) if settings is None else settings).items():
        lines.append('setting.%s = %s' % (key, ujson.dumps(value)))
    builder = compat7z.Builder(password=password)
    builder.add_data((BACKUP_FILE_HEADER + '\n'.join(lines) + '\n').encode())
    prefix, footer = builder.save('passport-backup.txt')
    with open(PATH, 'wb') as f:
        f.write(prefix)
        f.write(builder.body)
        f.write(footer)


def apply(password):
    results = []

    async def on_done(error):
        results.append(error)

    asyncio.run(apply_temporary_seed_from_backup_task(on_done, password, PATH))
    return results


def seed_words():
    results = []

    async def on_done(words, error):
        results.append((words, error))

    asyncio.run(get_seed_words_task(on_done))
    return results


def signature(root):
    # Signs with the key at m/84'/0'/0'/0/0 below root.
    node = root.clone()
    for element in (0x80000054, 0x80000000, 0x80000000, 0, 0):
        node.derive(element)
    return secp256k1.sign_ecdsa(bytes(32), node.private_key())


main_secret = stash.SecretStash.encode(seed_bits=bytes(range(32)))
MAIN_XFP = node_of(main_secret).my_fingerprint()
SLOT_SIZE = 512
SLOT_START = 4096
FLASH_SIZE = SLOT_START + (SLOT_SIZE * 2)
SLOTS = range(SLOT_START, FLASH_SIZE, SLOT_SIZE)

original = (common.sf, common.settings, common.pa, compat7z.urandom, backup_reader.CardSlot)
try:
    common.sf = MockFlash(FLASH_SIZE)
    common.pa = pa = MockPa()
    compat7z.urandom = lambda length: bytes(range(length))
    backup_reader.CardSlot = CardSlot

    common.settings = settings = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
    settings.set('xfp', MAIN_XFP)
    settings.set('units', 'btc')
    settings.set('device_name', 'Mine')
    settings.save()
    main_settings = dict(settings.current)
    main_flash = bytes(common.sf.data)

    def assert_main_unchanged():
        assert pa.calls == []
        assert settings.current == main_settings
        assert bytes(common.sf.data) == main_flash

    xprv_node = node_of(stash.SecretStash.encode(seed_bits=bytes(range(16, 32))))
    cases = (
        # The abandon seed: its raw_secret is a single hex digit once the zeros are stripped.
        ('words', stash.SecretStash.encode(seed_bits=bytes(16)), SIX_WORDS),
        ('words', main_secret, CODE),
        ('master', stash.SecretStash.encode(master_secret=bytes(range(64))), CODE),
        ('xprv', stash.SecretStash.encode(xprv=xprv_node), CODE),
    )
    for mode, secret, password in cases:
        write_backup(secret, password)
        settings.enter_temporary_mode()
        assert apply(password) == [None]

        assert settings.get('temporary_seed') == secret
        xfp = node_of(secret).my_fingerprint()
        assert settings.get('xfp') == xfp
        assert settings.get('words') == (mode == 'words')
        # The flow tells the user when the backup holds the seed already on Passport.
        assert (settings.get('xfp') == settings.current.get('xfp')) == (secret == main_secret)

        # The wallet is as it was on the Passport that made the backup.
        assert [account['name'] for account in get_accounts()] == ['Everyday', 'Savings']
        assert [key['name'] for key in get_derived_keys()] == ['Child']
        assert get_next_addr(1, AF_P2WPKH, xfp, 0, False) == 7
        assert is_extension_enabled('casa') and not is_extension_enabled('postmix')
        assert settings.get('units') == 'sats' and settings.get('chain') == 'BTC'
        assert settings.get('multisig_policy') == MUSIG_ASK
        # Its multisig wallet and wallet policy can be used without a review.
        assert [(ms.name, state) for ms, state in MultisigWallet.list_states()] == [('Vault', VERIFIED)]
        assert [(policy.policy_id, state) for policy, state in WalletPolicyRegistry(settings).list_states()] == \
            [(policy_of(secret).policy_id, VERIFIED)]

        # This Passport's settings, and every saved one, are still its own.
        assert settings.get('device_name') == 'Mine' and settings.get('screen_brightness') is None
        assert settings.get('backup_quiz') is None and settings.get('setup_mode') is None
        assert_main_unchanged()

        # Changing the wallet's settings now doesn't save them either.
        settings.set('units', 'btc')
        settings.set('accounts', [])
        settings.save()
        assert_main_unchanged()

        # Afterwards it still signs and shows its words: nothing wiped the secret the
        # settings keep.
        with stash.SensitiveValues() as sv:
            assert signature(sv.node) == signature(node_of(secret))
        if mode == 'words':
            bits = stash.SecretStash.decode(secret)[1]
            assert seed_words() == [(trezorcrypto.bip39.from_data(bits).split(), None)]

        # A restart loads only what was saved, so the temporary seed is gone.
        restarted = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
        restarted.load()
        assert not restarted.temporary_mode
        assert restarted.get('temporary_seed') is None
        assert restarted.get('xfp') == MAIN_XFP and restarted.get('units') == 'btc'

        temporary_seed = settings.get('temporary_seed')
        settings.exit_temporary_mode()
        assert temporary_seed == bytearray(len(temporary_seed))
        assert settings.get('xfp') == MAIN_XFP
        assert settings.get('units') == 'btc'
        for key in ('accounts', 'derived_keys', 'multisig', 'multisig_policy', 'next_addrs', 'wallet_policies'):
            assert settings.get(key) is None, key
        assert_main_unchanged()

    # A backup from before 2.3.0, made on Testnet with the default units: its records don't
    # name their wallet, so they become the temporary seed's.
    old_secret = cases[0][1]
    write_backup(old_secret, CODE, chain='TBTC', settings={
        'accounts': [{'name': 'Old', 'acct_num': 1}],
        'ext.casa.enabled': True,
        'next_addrs': {'1/%d' % AF_P2WPKH: 4},
    })
    settings.enter_temporary_mode()
    assert apply(CODE) == [None]
    old_xfp = node_of(old_secret).my_fingerprint()
    assert get_accounts() == [{'name': 'Old', 'acct_num': 1, 'xfp': old_xfp}]
    assert settings.get('next_addrs') == {'0.%s.1/%d' % (xfp2str(old_xfp), AF_P2WPKH): 4}
    assert is_extension_enabled('casa')
    assert settings.get('chain') == 'TBTC' and settings.get('units') is None
    assert settings.get('multisig') is None and settings.get('wallet_policies') is None
    assert_main_unchanged()
    settings.exit_temporary_mode()
    assert chains.current_chain() is BTC

    # A backup can't turn the multisig checks off, even if this Passport's main wallet has.
    settings.set('multisig_policy', MUSIG_SKIP)
    for policy_value, expected in ((MUSIG_REQUIRE, MUSIG_REQUIRE), (MUSIG_SKIP, None), (99, None), ('0', None)):
        write_backup(old_secret, CODE, settings={'multisig_policy': policy_value})
        settings.enter_temporary_mode()
        assert apply(CODE) == [None]
        assert settings.get('multisig_policy') == expected, (policy_value, settings.get('multisig_policy'))
        settings.exit_temporary_mode()
        assert settings.get('multisig_policy') == MUSIG_SKIP
    settings.remove('multisig_policy')

    # Running out of memory says so and wipes the seed, whether the settings couldn't take it or
    # had it already. Leaving temporary mode, as the flow then does, brings the main wallet back.
    seeds = []
    set_volatile = settings.set_volatile
    migrate_old_settings = settings_migration.migrate_old_settings

    def out_of_memory():
        raise MemoryError()

    def fail_to_take_seed(kn, v):
        assert kn == 'temporary_seed' and v == old_secret
        seeds.append(v)
        raise MemoryError()

    def take_seed(kn, v):
        if kn == 'temporary_seed':
            assert v == old_secret
            seeds.append(v)
        set_volatile(kn, v)

    write_backup(old_secret, CODE)
    for taken in (False, True):
        settings.enter_temporary_mode()
        settings.set_volatile = take_seed if taken else fail_to_take_seed
        settings_migration.migrate_old_settings = out_of_memory
        try:
            assert apply(CODE) == [Error.OUT_OF_MEMORY_ERROR]
        finally:
            settings.set_volatile = set_volatile
            settings_migration.migrate_old_settings = migrate_old_settings
        assert len(seeds) == 1
        seed = seeds.pop()
        assert seed == bytearray(len(seed))
        assert (settings.temporary_overrides.get('temporary_seed') is seed) == taken
        settings.exit_temporary_mode()
        assert settings.get('temporary_seed') is None
        assert settings.get('xfp') == MAIN_XFP and settings.get('units') == 'btc'
        assert_main_unchanged()

    # A wrong code, a backup whose secret doesn't match its xprv, and one with another seed's
    # wallet policy change nothing.
    def assert_refused(password, error):
        settings.enter_temporary_mode()
        assert apply(password) == [error]
        assert settings.temporary_overrides == {}
        assert settings.temporary_settings == dict(settings.default_values(), units='btc')
        assert_main_unchanged()
        settings.exit_temporary_mode()

    write_backup(old_secret, CODE, xprv=BTC.serialize_private(xprv_node))
    assert_refused('0000-0000-0000-0000-0000', Error.INVALID_BACKUP_CODE)
    assert_refused(SIX_WORDS, Error.INVALID_BACKUP_CODE)
    assert_refused(CODE, Error.CORRUPT_BACKUP_FILE)
    write_backup(old_secret, CODE, settings=dict(
        wallet_settings(old_secret), wallet_policies=[policy_of(main_secret).serialize()]))
    assert_refused(CODE, Error.CORRUPT_BACKUP_FILE)
finally:
    common.sf, common.settings, common.pa, compat7z.urandom, backup_reader.CardSlot = original
    try:
        os.remove(PATH)
    except OSError:
        pass

return_value.write(b'OK')
