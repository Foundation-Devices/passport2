# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# SPDX-FileCopyrightText: 2018 Coinkite, Inc. <coldcardwallet.com>
# SPDX-License-Identifier: GPL-3.0-only
#
# (c) Copyright 2018 by Coinkite Inc. This file is part of Coldcard <coldcardwallet.com>
# and is covered by GPLv3 license found in COPYING.
#
# restore_backup_task.py - Task for restoring Passport from a microSD backup file.

import chains
import stash
import ujson

from backup_reader import read_backup_file
from ubinascii import unhexlify as a2b_hex
from errors import Error
from pincodes import SE_SECRET_LEN
from public_constants import MUSIG_ASK, MUSIG_REQUIRE

# With the extensions ("ext."), all that a restore takes from a backup's settings. The rest belongs to the
# Passport it was made on, or protects this one: Auto-Shutdown and Security Words keep the values set here.
RESTORABLE_BACKUP_SETTINGS = (
    'accounts', 'backup_privacy', 'derived_keys', 'device_name', 'last_qr_brightness', 'last_qr_size_idx',
    'multisig', 'multisig_policy', 'next_addrs', 'screen_brightness', 'signing_overview', 'units',
    'wallet_policies')

# What a temporary seed takes from its backup, with the extensions ("ext."): the wallet's own
# settings. The Passport's (DEVICE_SETTINGS) must stay out, since they're saved to flash even
# while a temporary seed is active.
TEMPORARY_BACKUP_SETTINGS = ('accounts', 'derived_keys', 'multisig', 'multisig_policy', 'next_addrs',
                             'units', 'wallet_policies')


def restore_settings_from_backup(vals, settings):
    for k in vals:
        if not k.startswith('setting.'):
            continue

        setting_key = k[8:]
        if setting_key not in RESTORABLE_BACKUP_SETTINGS and not setting_key.startswith('ext.'):
            continue

        # Skip Verification has to be chosen on this Passport.
        if setting_key == 'multisig_policy' and vals[k] not in (MUSIG_ASK, MUSIG_REQUIRE):
            continue

        settings.set(setting_key, vals[k])


def load_temporary_settings_from_backup(vals, settings):
    # The units in use carry over to a temporary seed, but a backup without any uses the default.
    settings.remove('units')
    for k in vals:
        if not k.startswith('setting.'):
            continue

        setting_key = k[8:]
        # Skip Verification has to be chosen on this Passport.
        if setting_key == 'multisig_policy' and vals[k] not in (MUSIG_ASK, MUSIG_REQUIRE):
            continue

        if setting_key in TEMPORARY_BACKUP_SETTINGS or setting_key.startswith('ext.'):
            settings.set(setting_key, vals[k])


def check_backup_registrations(raw, node, vals):
    # Checks the multisig wallets and wallet policies in vals against the backup's seed, and
    # adds their MACs. Raises if the wallet policies can't be used.
    def derive_backup_node(path):
        child = node.clone()
        for element in path:
            child.derive(element)
        return child

    # Wallet policies are security-critical and cannot be restored as
    # opaque settings.  Validate their identity, xpub encodings, network,
    # and declared Passport-owned key against the backup's root node before
    # changing the Secure Element secret.
    policy_records = vals.get('setting.wallet_policies', [])
    if policy_records:
        from utils import xfp2str
        from wallet_policy import validate_backup_policy_records
        expected_fingerprint = xfp2str(node.my_fingerprint()).lower()

        vals['setting.wallet_policies'] = validate_backup_policy_records(
            policy_records, expected_fingerprint, derive_backup_node,
            chains.get_chain)
    elif not isinstance(policy_records, list):
        raise ValueError('wallet_policies')

    # Multisig configs are checked too, but one that fails is dropped
    # rather than failing the restore, since it can be imported again.
    if 'setting.multisig' in vals:
        from multisig_wallet import validate_backup_multisig_records
        vals['setting.multisig'] = validate_backup_multisig_records(
            vals['setting.multisig'], node.my_fingerprint(), derive_backup_node)

    # A backup is trusted like the seed in it, so its registrations get their MAC
    # from the restored seed (see registration_mac.py).
    from registration_mac import RegistrationKey
    with RegistrationKey(raw) as key:
        if 'setting.multisig' in vals:
            from multisig_wallet import MultisigWallet
            vals['setting.multisig'] = [key.sign(MultisigWallet.deserialize(record))
                                        for record in vals['setting.multisig']]
        if policy_records:
            from wallet_policy import MiniscriptPolicy
            vals['setting.wallet_policies'] = [key.sign(MiniscriptPolicy.deserialize(record))
                                               for record in vals['setting.wallet_policies']]


def read_backup_secret(decryption_password, backup_file_path):
    contents, error = read_backup_file(decryption_password, backup_file_path)
    if error is not None:
        return None, error

    vals = {}
    try:
        for line in contents.decode().split('\n'):
            if not line:
                continue
            if line[0] == '#':
                continue

            try:
                k, v = line.split(' = ', 1)
                # print("%s = %s" % (k, v))

                vals[k] = ujson.loads(v)
            except MemoryError:
                # The line may be fine: skipping it would lose a setting.
                raise
            except BaseException:
                # print("Unable to decode line: %r" % line)
                # Keep going to give user the best chance to restore
                pass
    except MemoryError:
        return None, Error.OUT_OF_MEMORY_ERROR
    finally:
        stash.blank_object(contents)

    try:
        chain = chains.get_chain(vals.get('chain', 'BTC'))

        raw = bytearray(SE_SECRET_LEN)
        rs = vals.pop('raw_secret')
        if len(rs) % 2:
            rs += '0'
        x = a2b_hex(rs)
        raw[0:len(x)] = x

        # Check that we can decode this right (might be different firmware)
        _opmode, bits, node = stash.SecretStash.decode(raw)
        stash.blank_object(bits)

        # Verify against the xprv value (if we have it)
        if node and ('xprv' not in vals or chain.serialize_private(node) == vals['xprv']):
            return (raw, chain, node, vals), None
    except MemoryError:
        return None, Error.OUT_OF_MEMORY_ERROR
    except Exception:
        pass
    return None, Error.CORRUPT_BACKUP_FILE


def registrations_error(exc):
    # A backup isn't corrupt because Passport ran out of memory checking it.
    return Error.OUT_OF_MEMORY_ERROR if isinstance(exc, MemoryError) else Error.CORRUPT_BACKUP_FILE


# Test image only: the first restore runs out of memory before the settings have the seed, the
# second right after. Later ones work.
test_failures = [False, True]


async def apply_temporary_seed_from_backup_task(on_done, decryption_password, backup_file_path):
    # Like a restore, but into the temporary settings only: nothing is saved.
    from common import settings

    backup, error = read_backup_secret(decryption_password, backup_file_path)
    if error is not None:
        await on_done(error)
        return
    raw, chain, node, vals = backup

    try:
        check_backup_registrations(raw, node, vals)
    except Exception as exc:
        stash.blank_object(raw)
        await on_done(registrations_error(exc))
        return
    finally:
        stash.blank_object(node)

    try:
        from settings_migration import migrate_old_settings

        # The settings own the seed from here, and wipe it when it's cleared.
        fail_after = test_failures.pop(0) if test_failures else None
        if fail_after is False:
            raise MemoryError()
        settings.set_volatile('temporary_seed', raw)
        if fail_after:
            raise MemoryError()
        load_temporary_settings_from_backup(vals, settings)
        with stash.SensitiveValues() as sv:
            sv.chain = chain
            sv.capture_xpub(save=True)
        migrate_old_settings()
    except MemoryError:
        # The flow leaves temporary mode, which clears what was applied. Wipe the seed here, since
        # the settings may not have taken it.
        stash.blank_object(raw)
        error = Error.OUT_OF_MEMORY_ERROR

    await on_done(error)


async def restore_backup_task(on_done, decryption_password, backup_file_path):
    backup, error = read_backup_secret(decryption_password, backup_file_path)
    if error is not None:
        await on_done(error)
        return
    raw, chain, node, vals = backup

    try:
        await _restore_backup(on_done, raw, chain, node, vals)
    finally:
        # The secure element keeps its own copy of the secret.
        stash.blank_object(node)
        stash.blank_object(raw)


async def _restore_backup(on_done, raw, chain, node, vals):
    from common import pa, settings

    try:
        check_backup_registrations(raw, node, vals)
    except Exception as exc:
        await on_done(registrations_error(exc))
        return

    # Set the secret into the Secure Element
    pa.change(new_secret=raw)

    # Force the right chain and update XFP & XPUB
    await pa.new_main_secret(raw, chain)

    # Finally, restore the settings
    restore_settings_from_backup(vals, settings)

    # This would be true in the old backup, but false for this new device
    settings.set('backup_quiz', False)

    # Wallet identity metadata is derived from the restored secret, never trusted from the backup.
    with stash.SensitiveValues(raw) as sv:
        sv.chain = chain
        sv.capture_xpub(save=True)

    # Success!
    await on_done(None)
