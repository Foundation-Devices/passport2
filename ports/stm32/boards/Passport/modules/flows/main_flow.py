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
        from utils import start_task, is_logged_in, has_seed
        from flows import SelectSetupModeFlow, LoginFlow, InitialSeedSetupFlow
        from settings_migration import migrate_old_settings

        await SelectSetupModeFlow().run()

        if not is_logged_in():
            await LoginFlow().run()

        if not has_seed():
            await InitialSeedSetupFlow(allow_backtrack=False).run()

        # Only a start that changes something writes the settings: each save rewrites both
        # copies in flash, which wears it out.
        if migrate_old_settings():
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
