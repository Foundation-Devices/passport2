# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# SPDX-FileCopyrightText: 2018 Coinkite, Inc. <coldcardwallet.com>
# SPDX-License-Identifier: GPL-3.0-only
#
# (c) Copyright 2018 by Coinkite Inc. This file is part of Coldcard <coldcardwallet.com>
# and is covered by GPLv3 license found in COPYING.
#
# export.py - Functions for exporting data from Passport.


import chains
import stash
import trezorcrypto
import ujson
from constants import BACKUP_FILE_HEADER
from ubinascii import hexlify as b2a_hex
from uio import StringIO
from utils import xfp2str


def ms_has_master_xfp(xpubs, master_xfp):
    for xpub in xpubs:
        xfp = xpub[0]
        # print('ms_has_master_xfp: xfp={} master_xfp={}'.format(xfp, master_xfp))
        if xfp == master_xfp:
            # print('Including this one')
            return True

    # print('EXCLUDING this one')
    return False


def without_passphrase_details(key, value, xfp):
    """Leave out of a setting what names a passphrase wallet: any wallet but the backup's own, xfp.

    Returns None if the whole setting belongs to one. Records from before 2.3.0 may name no
    wallet, and are kept.
    """
    if key in ('accounts', 'derived_keys'):
        return [record for record in value if record.get('xfp') in (None, xfp)]

    if key == 'next_addrs':
        # Keys are "<coin type>.<xfp>.<account>/<address type>", where the xfp is a number, or
        # hex if main_flow.py added it to an older key.
        own = (str(xfp), xfp2str(xfp))
        return {addr: index for addr, index in value.items()
                if '.' not in addr or addr.split('.')[1] in own}

    if key.startswith('ext.'):
        # "ext.<name>.<property>.<xfp>"
        parts = key.split('.')
        if len(parts) > 3 and parts[3] != xfp2str(xfp):
            return None

    return value


def render_backup_contents():
    # simple text format:
    #   key = value
    # or #comments
    # but value is JSON
    from common import settings, pa, system
    from utils import get_month_str
    from utime import localtime

    rv = StringIO()

    def COMMENT(val=None):
        if val:
            rv.write('\n# %s\n' % val)
        else:
            rv.write('\n')

    def ADD(key, val):
        rv.write('%s = %s\n' % (key, ujson.dumps(val)))

    rv.write(BACKUP_FILE_HEADER)

    chain = chains.current_chain()

    COMMENT('Private Key Details: ' + chain.name)

    with stash.SensitiveValues(for_backup=True) as sv:

        if sv.mode == 'words':
            ADD('mnemonic', trezorcrypto.bip39.from_data(sv.raw))

        if sv.mode == 'master':
            ADD('bip32_master_key', b2a_hex(sv.raw))

        ADD('chain', chain.ctype)
        xfp = sv.get_xfp()
        ADD('xfp', xfp2str(xfp))
        ADD('xprv', chain.serialize_private(sv.node))
        ADD('xpub', chain.serialize_public(sv.node))

        # BTW: everything is really a duplicate of this value
        ADD('raw_secret', b2a_hex(sv.secret).rstrip(b'0'))

    COMMENT('Firmware Version (informational):')
    (fw_version, _, _, _, fw_date) = system.get_software_info()

    ADD('fw_version', fw_version)
    ADD('fw_date', fw_date)

    COMMENT('User Preferences:')

    # Settings > Advanced > Backup Privacy
    exclude_details = settings.get('backup_privacy', False)

    settings_dict = None
    if settings.temporary_mode:
        settings_dict = settings.temporary_settings
    else:
        settings_dict = settings.current
    for k, v in sorted(settings_dict.items()):
        # print('render handling key "{}"'.format(k))
        if k[0] == '_':
            continue        # debug stuff in simulator
        if k == 'xpub':
            continue        # redundant, and wrong if bip39pw
        if k == 'xfp':
            continue         # redundant, and wrong if bip39pw

        if exclude_details:
            v = without_passphrase_details(k, v, xfp)
            if v is None:
                continue

        # Only registrations whose MAC matches: a restore adds the MAC again, so it
        # mustn't approve one that was changed or never checked.
        if k == 'multisig':
            # Only backup multisig entries that have the master XFP - plausible deniability in your backups
            # "Passphrase wallets? I don't have any passphrase wallets!"
            from multisig_wallet import MultisigWallet
            v = [ms.serialize() for ms in MultisigWallet.iter_wallets() if ms_has_master_xfp(ms.xpubs, xfp)]
        elif k == 'wallet_policies':
            # As with legacy multisig, exclude policies belonging to a
            # passphrase wallet from the base wallet's plausible-deniability
            # backup.
            from wallet_policy import WalletPolicyRegistry
            v = [policy.serialize() for policy in
                 WalletPolicyRegistry(settings).iter_policies(xfp2str(xfp).lower())]

        ADD('setting.' + k, v)

    rv.write('\n# EOF\n')

    return rv.getvalue()
