# SPDX-FileCopyrightText: © 2023 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# SPDX-FileCopyrightText: 2018 Coinkite, Inc. <coldcardwallet.com>
# SPDX-License-Identifier: GPL-3.0-only
#
# (c) Copyright 2018 by Coinkite Inc. This file is part of Coldcard <coldcardwallet.com>
# and is covered by GPLv3 license found in COPYING.
#
# address_explorer_flow.py - View addresses related to the current account

from flows import Flow


class AddressExplorerFlow(Flow):
    NAV_VALS = {
        'up': -10,
        'down': 10,
        'left': -1,
        'right': 1,
    }

    def __init__(self):
        from common import ui

        super().__init__(initial_state=self.choose_sig_type, name='AddressExplorerFlow')
        self.account = ui.get_active_account()
        self.acct_num = self.account.get('acct_num')
        self.sig_type = None
        self.multisig_wallet = None
        self.wallet_policy = None
        self.is_multisig = False
        self.addr_type = None
        self.deriv_path = None
        self.is_change = None
        self.index = 0
        # The chain of addresses being browsed, and what it was made for.
        self.addresses = None
        self.addresses_for = None

    async def choose_sig_type(self):
        from pages import SinglesigMultisigChooserPage
        from multisig_wallet import MultisigWallet
        from common import settings
        from utils import xfp2str
        from wallet_policy import WalletPolicyRegistry
        import microns

        xfp = settings.get('xfp')
        multisigs = MultisigWallet.get_by_xfp(xfp)
        policies = list(WalletPolicyRegistry(settings).iter_policies(xfp2str(xfp).lower()))

        if len(multisigs) == 0 and len(policies) == 0:
            self.sig_type = 'single-sig'
            self.goto(self.choose_addr_type, save_curr=False)  # Skipping this state
            return

        result = await SinglesigMultisigChooserPage(
            initial_value=self.sig_type,
            multisigs=multisigs,
            policies=policies,
            left_micron=microns.Back).show()

        if result is None:
            self.set_result(False)
            return

        (self.sig_type, selected_wallet) = result
        if self.sig_type == 'policy':
            self.wallet_policy = selected_wallet
            self.multisig_wallet = None
        else:
            self.multisig_wallet = selected_wallet
            self.wallet_policy = None
        self.is_multisig = self.sig_type == 'multisig'
        if self.sig_type == 'single-sig':
            self.goto(self.choose_addr_type)
            return

        self.goto(self.choose_change)

    async def choose_addr_type(self):
        from pages import AddressTypeChooserPage
        from wallets.utils import get_deriv_path_from_addr_type_and_acct
        import microns

        result = await AddressTypeChooserPage(left_micron=microns.Back).show()

        if not result:
            if not self.back():
                self.set_result(False)
            return

        self.addr_type = result
        self.deriv_path = get_deriv_path_from_addr_type_and_acct(self.addr_type, self.acct_num, self.is_multisig)
        self.goto(self.choose_change)

    async def choose_change(self):
        from pages import YesNoChooserPage
        import microns

        result = await YesNoChooserPage(text="Explore receive or change addresses?",
                                        yes_text="Receive",
                                        no_text="Change",
                                        left_micron=microns.Back).show()

        if result is None:
            self.back()
            return

        self.is_change = not result
        self.goto(self.prepare)

    async def prepare(self):
        from common import settings
        import chains
        from utils import get_next_addr
        from pages import LongTextPage, ErrorPage
        from flows import SeriesOfPagesFlow
        import microns

        text1 = '''\nUse the directional pad to navigate addresses\n
Up: -10
Down: +10
Left: -1
Right: +1'''

        result = await LongTextPage(text=text1, centered=True).show()

        if not result:
            self.back()
            return

        messages = [{'text': 'Passport cannot know if displayed addresses have been used',
                     'left_micron': microns.Back,
                     'right_micron': microns.Forward},
                    {'text': 'Connect Passport with a wallet, like Envoy, to avoid reusing addresses',
                     'left_micron': microns.Back}]

        result2 = await SeriesOfPagesFlow(ErrorPage, messages).run()

        if not result2:
            return

        self.xfp = settings.get('xfp')
        self.chain = chains.current_chain()
        if self.wallet_policy:
            self.index = 0
        else:
            self.index = get_next_addr(self.acct_num,
                                       self.addr_type,
                                       self.xfp,
                                       self.chain.b44_cointype,
                                       self.is_change)

        self.goto(self.explore)

    async def explore(self):
        from utils import stylize_address, AddressChain
        from pages import ShowQRPage, AddressExplorerPage
        import microns
        from public_constants import MARGIN_FOR_ADDRESSES

        try:
            if self.wallet_policy:
                self.address = self.wallet_policy.derive(
                    1 if self.is_change else 0, self.index, self.chain).address
            else:
                # Derived once per chain, so stepping between addresses doesn't read
                # the seed or derive from the master key each time.
                wanted = (self.is_multisig, self.multisig_wallet, self.is_change, self.deriv_path, self.addr_type)
                if self.addresses_for != wanted:
                    self.addresses = AddressChain(self.chain, *wanted)
                    self.addresses_for = wanted
                self.address = self.addresses.address(self.index)
        except Exception as e:
            # TODO: make error page
            self.set_result(False)
            return

        import qalog
        qalog.log_heap('address {}'.format(self.index))

        nice_address = stylize_address(self.address)

        msg = '''{} Address {}

{}'''.format('Change' if self.is_change else 'Receive',
             self.index,
             nice_address)

        while True:
            result = await AddressExplorerPage(msg,
                                               left_micron=microns.Back,
                                               right_micron=microns.ScanQR,
                                               margins=MARGIN_FOR_ADDRESSES).show()

            if not result:
                self.back()
                return
            elif result is True:
                await ShowQRPage(qr_data=self.address,
                                 left_micron=None,
                                 right_micron=microns.Checkmark).show()
            else:
                self.index = max(0, self.index + self.NAV_VALS[result])
                break
