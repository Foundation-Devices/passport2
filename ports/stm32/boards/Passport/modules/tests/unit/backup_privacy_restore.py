# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Backup Privacy stays on after a restore: a passphrase wallet's account and derived key,
# created again on the restored Passport, are left out of its next backup too.

import common
import export
import stash
import uasyncio as asyncio

import backup_reader as reader_module
from ext_settings import ExtSettings
from public_constants import AF_P2WPKH
from tasks.restore_backup_task import restore_backup_task
from tasks.save_new_account_task import save_new_account_task
from tasks.save_new_derived_key_task import save_new_derived_key_task
from utils import get_accounts, get_derived_keys, save_next_addr, xfp2str

# abandon ... about
SECRET = stash.SecretStash.encode(seed_bits=bytes(16))
PASSPHRASE = 'hidden'
BASE_XFP = stash.SecretStash.decode(SECRET)[2].my_fingerprint()
HIDDEN_XFP = stash.SecretStash.decode(SECRET, PASSPHRASE)[2].my_fingerprint()


class Settings(ExtSettings):
    def __init__(self):
        super().__init__(slots=[], slot_size=8192)

    def save(self, permanent=False):
        # There's no flash here.
        pass


class MockPa:
    def __init__(self, secret=None):
        self.secret = secret

    def is_secret_blank(self):
        return self.secret is None

    def fetch(self):
        return bytearray(self.secret)

    def change(self, new_secret=None):
        self.secret = bytes(new_secret)

    async def new_main_secret(self, raw, chain):
        pass


class MockSystem:
    def get_software_info(self):
        return ('v2.5.0', None, None, None, None)


class MockCardSlot:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class MockFile:
    def close(self):
        pass


class MockBuilder:
    contents = None

    def read_file(self, fd, password, maxsize, progress_fcn=None):
        # compat7z decrypts into a bytearray.
        return ('backup.txt', bytearray(self.contents))


class MockCompat7z:
    Builder = MockBuilder

    @staticmethod
    def check_file_headers(fd):
        pass


def run(task, *args):
    results = []

    async def on_done(error):
        results.append(error)

    asyncio.run(task(on_done, *args))
    assert results == [None], results


def enter_passphrase(passphrase):
    stash.set_passphrase(passphrase)
    with stash.SensitiveValues() as sv:
        sv.capture_xpub()


def create_details(name, xfp):
    # As the New Account and New Key flows, and showing an address, save them.
    assert common.settings.get('xfp') == xfp
    run(save_new_account_task, 1, name)
    run(save_new_derived_key_task, 0, name + ' key', 0, xfp)
    save_next_addr(1, AF_P2WPKH, 5, xfp, 0, False)
    common.settings.set('ext.casa.enabled.' + xfp2str(xfp), True)


def names():
    return ([account['name'] for account in get_accounts() if account['acct_num']],
            [key['name'] for key in get_derived_keys()])


def check_backup():
    text = export.render_backup_contents()
    assert 'setting.backup_privacy = true' in text
    # The main wallet's are kept, and nothing names the passphrase wallet.
    for kept in ('"Everyday"', '"Everyday key"', '0.%d.1/' % BASE_XFP, 'ext.casa.enabled.' + xfp2str(BASE_XFP)):
        assert kept in text, kept
    for left_out in ('Vacation', str(HIDDEN_XFP), xfp2str(HIDDEN_XFP)):
        assert left_out not in text, left_out
    return text


reader_module.open = lambda path, mode: MockFile()
originals = (common.settings, common.pa, common.system, reader_module.compat7z, reader_module.CardSlot)
try:
    common.system = MockSystem()
    reader_module.compat7z = MockCompat7z
    reader_module.CardSlot = MockCardSlot

    common.settings = Settings()
    common.pa = MockPa(SECRET)
    enter_passphrase('')
    create_details('Everyday', BASE_XFP)
    enter_passphrase(PASSPHRASE)
    create_details('Vacation', HIDDEN_XFP)
    common.settings.set('backup_privacy', True)
    MockBuilder.contents = check_backup().encode()

    # Restore it on an empty Passport.
    common.settings = Settings()
    common.pa = MockPa()
    assert not common.settings.get('backup_privacy', False)
    run(restore_backup_task, 'password', '/sd/backup.7z')
    assert common.pa.secret == bytes(SECRET)
    assert common.settings.get('backup_privacy') is True
    assert common.settings.get('xfp') == BASE_XFP
    check_backup()

    enter_passphrase(PASSPHRASE)
    create_details('Vacation', HIDDEN_XFP)
    saved = [sorted(item) for item in names()]
    assert saved == [['Everyday', 'Vacation'], ['Everyday key', 'Vacation key']], saved
    # During the passphrase session, and after it.
    check_backup()
    enter_passphrase('')
    check_backup()
finally:
    (common.settings, common.pa, common.system, reader_module.compat7z, reader_module.CardSlot) = originals
    del reader_module.open

return_value.write(b'OK')
