# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# settings_migration.py - Name the wallet in settings from before 2.3.0


def migrate_old_settings():
    # Accounts, next addresses and enabled extensions from before 2.3.0 don't say which
    # wallet they belong to, so they become the current one's. Returns True if anything
    # changed, for the caller to save.
    from common import settings
    from extensions.extensions import supported_extensions
    from utils import get_accounts, xfp2str

    changed = False

    # Update old next_addrs keys to include the coin type and xfp
    next_addrs = settings.get('next_addrs', {})
    xfp = settings.get('xfp')
    string_xfp = xfp2str(xfp)
    for key in list(next_addrs):
        if "." not in key:  # new key format uses periods to prepend coin type and xfp
            next_addrs["0.{}.".format(string_xfp) + key] = next_addrs.pop(key)
            changed = True

    # Update account settings to include the default xfp
    accounts = get_accounts()
    for account in accounts:
        if account.get('xfp', None) is None:
            account['xfp'] = xfp
            changed = True

    # Update old extensions keys to include the xfp
    for extension in supported_extensions:
        old_key = 'ext.{}.{}'.format(extension['name'], 'enabled')
        if settings.get(old_key):
            settings.remove(old_key)
            settings.set(old_key + ".{}".format(string_xfp), True)
            changed = True

    if changed:
        settings.set('next_addrs', next_addrs)
        settings.set('accounts', accounts)
    return changed
