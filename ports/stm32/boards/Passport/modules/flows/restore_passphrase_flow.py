# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# restore_passphrase_flow.py - Load or delete a passphrase saved to microSD

from flows import Flow


class RestorePassphraseFlow(Flow):
    def __init__(self):
        super().__init__(initial_state=self.load, name='RestorePassphraseFlow')
        self.entries = []
        self.entry = None

    def finish(self, result):
        import saved_passphrases

        saved_passphrases.wipe(self.entries)
        self.entries = []
        self.set_result(result)

    async def load(self):
        import saved_passphrases
        from files import CardMissingError
        from pages import ErrorPage, InsertMicroSDPage

        try:
            self.entries = saved_passphrases.load()
        except CardMissingError:
            # Retrying runs this state again.
            if not await InsertMicroSDPage().show():
                self.finish(False)
            return
        except ValueError:
            await ErrorPage(text=saved_passphrases.CANT_OPEN).show()
            self.finish(False)
            return
        except Exception as e:
            await ErrorPage(text='Unable to read saved passphrases.\n\n{}'.format(e)).show()
            self.finish(False)
            return

        if not self.entries:
            await ErrorPage(text='No passphrases are saved on this microSD card.').show()
            self.finish(False)
            return
        self.goto(self.choose_entry, save_curr=False)

    async def choose_entry(self):
        from pages import ChooserPage
        from utils import xfp2str

        # Labelled by fingerprint, so no part of a passphrase is ever shown.
        options = [{'label': xfp2str(entry[0]), 'value': entry} for entry in self.entries]
        self.entry = await ChooserPage(card_header={'title': 'Saved Passphrases'}, options=options).show()
        if self.entry is None:
            self.finish(False)
            return
        self.goto(self.choose_action)

    async def choose_action(self):
        from pages import ChooserPage

        options = [{'label': 'Load', 'value': self.restore},
                   {'label': 'Delete', 'value': self.delete}]
        action = await ChooserPage(options=options).show()
        if action is None:
            self.back()
            return
        self.goto(action)

    async def restore(self):
        import saved_passphrases
        from flows import ApplyPassphraseFlow

        xfp, passphrase = self.entry
        passphrase = passphrase.decode()
        # Applying a passphrase ends this card task, so the list is wiped first.
        saved_passphrases.wipe(self.entries)
        self.finish(await ApplyPassphraseFlow(passphrase=passphrase, saved_xfp=xfp).run())

    async def delete(self):
        import saved_passphrases
        from pages import ErrorPage, QuestionPage
        from utils import xfp2str

        if not await QuestionPage(text='Delete the saved passphrase for wallet {} from this microSD card?\n\n'
                                       'This cannot be undone.'.format(xfp2str(self.entry[0]))).show():
            self.back()
            return

        try:
            saved_passphrases.delete(self.entry)
        except Exception as e:
            await ErrorPage(text='Unable to delete passphrase.\n\n{}'.format(e)).show()
            self.finish(False)
            return

        self.entries.remove(self.entry)
        saved_passphrases.wipe([self.entry])
        if self.entries:
            self.reset(self.choose_entry)
        else:
            self.finish(True)
