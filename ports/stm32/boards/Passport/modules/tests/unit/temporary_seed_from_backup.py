# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Apply a temporary seed from an encrypted microSD backup, and check that only the
# temporary seed changes and that it doesn't survive a restart.

import os

import backup_reader
import chains
import common
import compat7z
import stash
import trezorcrypto
import uasyncio as asyncio
from constants import BACKUP_FILE_HEADER
from errors import Error
from ext_settings import ExtSettings
from foundation import secp256k1
from tasks.get_seed_words_task import get_seed_words_task
from tasks.restore_backup_task import apply_temporary_seed_from_backup_task
from ubinascii import hexlify as b2a_hex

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


def write_backup(secret, password, xprv=None):
    # The lines Passport writes, with settings that a temporary seed must not apply.
    lines = (
        'chain = "BTC"',
        'xprv = "%s"' % (xprv or BTC.serialize_private(node_of(secret))),
        'raw_secret = "%s"' % b2a_hex(secret).rstrip(b'0').decode(),
        'setting.xfp = 286331153',
        'setting.units = "sats"',
        'setting.multisig = []',
    )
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
        # Of the main seed's settings, only the units and network carry over.
        assert settings.get('units') == 'btc' and settings.get('multisig') is None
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

    # A wrong code, and a backup whose secret doesn't match its xprv, change nothing.
    write_backup(cases[0][1], CODE, xprv=BTC.serialize_private(xprv_node))
    for password, error in (('0000-0000-0000-0000-0000', Error.INVALID_BACKUP_CODE),
                            (SIX_WORDS, Error.INVALID_BACKUP_CODE),
                            (CODE, Error.CORRUPT_BACKUP_FILE)):
        settings.enter_temporary_mode()
        assert apply(password) == [error]
        assert settings.temporary_overrides == {}
        assert settings.temporary_settings == dict(settings.default_values(), units='btc')
        assert_main_unchanged()
        settings.exit_temporary_mode()
finally:
    common.sf, common.settings, common.pa, compat7z.urandom, backup_reader.CardSlot = original
    try:
        os.remove(PATH)
    except OSError:
        pass

return_value.write(b'OK')
