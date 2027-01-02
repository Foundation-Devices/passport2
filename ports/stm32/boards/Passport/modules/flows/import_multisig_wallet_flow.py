# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# import_multisig_wallet_flow.py - Show user details of a wallet to be imported, then save if accepted

from flows import Flow
from pages import LongTextPage, ErrorPage


class ImportMultisigWalletFlow(Flow):
    question = 'Import new multisig wallet?'

    def __init__(self, ms):
        super().__init__(initial_state=self.show_overview, name='ImportMultisigWalletFlow')
        self.ms = ms

    async def show_overview(self):
        from registration_mac import HELD, REFUSED

        saved, state = self.ms.find_unverified()
        if state == REFUSED:
            self.goto(self.refuse)
            return
        if state == HELD:
            # This import is the user's check, as at start-up: saving approves the saved copy.
            ms = self.ms
            ms.storage_idx, ms.name, ms.id, ms.my_deriv = saved.storage_idx, saved.name, saved.id, saved.my_deriv
            self.question = 'Approve this saved multisig wallet?'

        msg, is_dup = self.ms.format_overview()

        if is_dup:
            await ErrorPage(text="Duplicate multisig wallet will not be imported.").show()
            self.set_result(False)
            return

        await LongTextPage(card_header={'title': 'Confirm Import'}, text=msg, centered=True, left_micron=None,
                           require_scroll_to_end=True).show()

        self.goto(self.verify_first_address if self.ms.first_address else self.show_details)

    async def verify_first_address(self):
        # A BSMS file gives the wallet's first receive address, and import already checked it
        # against the keys. Every cosigner shows the address it calculates: if they all
        # match, they all hold the same wallet.
        from pages import LongQuestionPage
        from public_constants import MARGIN_FOR_ADDRESSES
        from utils import stylize_address

        text = '{}\n\nCheck that every cosigner shows the same address.'.format(
            stylize_address(self.ms.first_address))
        if await LongQuestionPage(card_header={'title': 'Verify First Address'}, text=text,
                                  margins=MARGIN_FOR_ADDRESSES).show():
            self.goto(self.show_details)
        else:
            self.set_result(False)

    async def show_details(self):
        from utils import escape_text

        msg = self.ms.format_details()

        result = await LongTextPage(card_header={'title': escape_text(self.ms.name)}, text=msg, centered=True,
                                    require_scroll_to_end=True).show()

        if not result:
            self.back()
            return

        self.goto(self.confirm_import)

    async def confirm_import(self):
        from pages import QuestionPage

        result = await QuestionPage(self.question).show()

        if not result:
            self.set_result(False)
            return

        self.goto(self.import_wallet)

    async def import_wallet(self):
        from utils import spinner_task
        from errors import Error
        from tasks import save_multisig_wallet_task

        # User confirmed the import, so save
        (error,) = await spinner_task('Saving multisig wallet', save_multisig_wallet_task, args=[self.ms])
        if not error:
            self.set_result(True)
        elif error is Error.USER_SETTINGS_FULL:
            await ErrorPage(text='Out of space in user settings. Too many multisig configs?').show()
            self.set_result(False)
        else:
            await ErrorPage(text='Unable to save multisig config.').show()
            self.set_result(False)

    async def refuse(self):
        from multisig_wallet import CANT_VERIFY
        await ErrorPage(text=CANT_VERIFY).show()
        self.set_result(False)


class ReviewMultisigWalletFlow(ImportMultisigWalletFlow):
    # A wallet saved before Passport checked MACs is used again once the user keeps it.
    def __init__(self, context=None):
        from multisig_wallet import MultisigWallet
        from registration_mac import HELD

        ms, state = MultisigWallet.get_state_by_idx(context)
        super().__init__(ms)
        self.state = self.explain if state == HELD else self.refuse

    async def explain(self):
        from pages import InfoPage

        await InfoPage(card_header={'title': 'Check Wallet'},
                       text='Passport now checks multisig wallets for changes. Make sure these details '
                            'match your coordinator before you continue.').show()
        self.goto(self.show_overview)

    async def show_overview(self):
        msg, _ = self.ms.format_overview(importing=False)
        await LongTextPage(card_header={'title': 'Check Wallet'}, text=msg, centered=True, left_micron=None,
                           require_scroll_to_end=True).show()
        self.goto(self.show_details)

    async def confirm_import(self):
        from pages import InfoPage, QuestionPage

        if await QuestionPage('Keep this multisig wallet?').show():
            self.goto(self.import_wallet)
            return
        if self.ms.in_backups():
            text = ("This wallet won't be used, and won't be in new microSD backups, until you "
                    "approve or delete it.")
        else:
            text = "This wallet won't be used until you approve or delete it."
        await InfoPage(text=text).show()
        self.set_result(False)

    async def import_wallet(self):
        from pages import InfoPage

        await super().import_wallet()
        if self.result:
            if self.ms.in_backups():
                text = 'Make a new microSD backup so it includes this wallet.'
            else:
                text = ("This wallet uses a passphrase, so microSD backups won't include it. To keep a "
                        'copy, export it from Settings > Bitcoin > Multisig.')
            await InfoPage(text=text).show()
