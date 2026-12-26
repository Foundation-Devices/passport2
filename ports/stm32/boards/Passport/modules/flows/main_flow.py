# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# main_flow.py - Flow class to track position in a menu

from flows import Flow


class MainFlow(Flow):
    def __init__(self):
        super().__init__(initial_state=self.start, name='MainFlow')

    async def start(self):
        import common
        from utils import start_task, is_logged_in, has_seed, xfp2str, get_accounts
        from flows import SelectSetupModeFlow, LoginFlow, InitialSeedSetupFlow
        from extensions.extensions import supported_extensions

        await SelectSetupModeFlow().run()

        if not is_logged_in():
            await LoginFlow().run()

        if not has_seed():
            await InitialSeedSetupFlow(allow_backtrack=False).run()

        # Migrate settings from before 2.3.0. Only a start that changes something writes
        # them: each save rewrites both copies in flash, which wears it out.
        changed = False

        # Update old next_addrs keys to include the coin type and xfp
        next_addrs = common.settings.get('next_addrs', {})
        xfp = common.settings.get('xfp')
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
            if common.settings.get(old_key):
                common.settings.remove(old_key)
                common.settings.set(old_key + ".{}".format(string_xfp), True)
                changed = True

        if changed:
            common.settings.set('next_addrs', next_addrs)
            common.settings.set('accounts', accounts)
            try:
                common.settings.save()
            except Exception as e:
                # The settings stay in memory, and these migrations run again on the next start.
                print('Settings not saved: {}'.format(e))

        try:
            await self.review_registrations()
        except Exception as e:
            print('Registrations not reviewed: {}'.format(e))

        # Create initial cards by calling ui.update_cards()
        common.ui.update_cards(is_init=True)

        async def start_main_task():
            common.ui.start_card_task(card_idx=common.ui.active_card_idx)

        start_task(start_main_task())

        await self.wait_to_die()

    async def review_registrations(self):
        # At every start, each multisig wallet or wallet policy whose MAC doesn't match:
        # the user keeps or holds back one saved without a MAC, and sees one that changed
        # refused.
        from common import settings
        from registration_mac import VERIFIED

        if settings.get('multisig'):
            from flows import ReviewMultisigWalletFlow
            from multisig_wallet import MultisigWallet
            for ms, state in MultisigWallet.list_states():
                if state != VERIFIED:
                    await ReviewMultisigWalletFlow(ms.storage_idx).run()

        if settings.get('wallet_policies'):
            from flows.wallet_policy_flow import ReviewWalletPolicyFlow
            from wallet_policy import WalletPolicyRegistry
            for policy, state in WalletPolicyRegistry(settings).list_states():
                if state != VERIFIED:
                    await ReviewWalletPolicyFlow(policy.registration_id).run()
