# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# main_flow.py - Flow class to track position in a menu

from flows import Flow


async def review_registrations():
    # At every start, and when a passphrase is applied: each multisig wallet or wallet policy
    # whose MAC doesn't match. The user keeps or holds back one saved without a MAC, and sees
    # one that changed refused. Only those that the menus list for the active wallet: without
    # its passphrase, nothing shows that a passphrase wallet exists.
    from common import settings
    from registration_mac import VERIFIED
    from utils import xfp2str

    try:
        xfp = settings.get('xfp')
        if settings.get('multisig'):
            from flows import ReviewMultisigWalletFlow
            from multisig_wallet import MultisigWallet
            for ms, state in MultisigWallet.list_states():
                if state != VERIFIED and xfp in ms.xfp_paths:
                    await ReviewMultisigWalletFlow(ms.storage_idx).run()

        if settings.get('wallet_policies'):
            from flows.wallet_policy_flow import ReviewWalletPolicyFlow
            from wallet_policy import WalletPolicyRegistry
            for policy, state in WalletPolicyRegistry(settings).list_states(xfp2str(xfp).lower()):
                if state != VERIFIED:
                    await ReviewWalletPolicyFlow(policy.registration_id).run()
    except Exception as e:
        print('Registrations not reviewed: {}'.format(e))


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

        await review_registrations()

        # Create initial cards by calling ui.update_cards()
        common.ui.update_cards(is_init=True)

        async def start_main_task():
            common.ui.start_card_task(card_idx=common.ui.active_card_idx)

        start_task(start_main_task())

        await self.wait_to_die()
