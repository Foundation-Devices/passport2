# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# apply_passphrase_flow.py - Ask user to enter a passphrase, then apply it.

from flows import Flow


class ApplyPassphraseFlow(Flow):
    def __init__(self, passphrase=None, saved_xfp=None):
        import stash

        # Caller wants to set this passphrase
        self.attempted = False
        self.prev_passphrase = stash.get_passphrase()
        self.passphrase = passphrase
        # A passphrase loaded from microSD must give the fingerprint saved with it.
        self.saved_xfp = saved_xfp
        self.msg = 'Apply'
        if self.passphrase is not None:
            if len(self.passphrase) == 0:
                super().__init__(initial_state=self.clear_passphrase, name='ApplyPassphraseFlow')
            else:
                super().__init__(initial_state=self.apply_passphrase, name='ApplyPassphraseFlow')
        else:
            super().__init__(initial_state=self.explainer, name='ApplyPassphraseFlow')

    def check_attempt(self):
        if self.attempted:
            self.passphrase = self.prev_passphrase
            self.msg = 'Clear' if len(self.passphrase) == 0 else 'Revert'
            self.goto(self.apply_passphrase)
        else:
            self.set_result(False)

    async def explainer(self):
        from pages import InfoPage
        import microns

        text = '''Type with care. All passphrases are valid.\n
Passport clears your passphrase when you shut down. You can save an encrypted copy to microSD to restore it later.'''
        result = await InfoPage(text=text,
                                left_micron=microns.Back).show()

        if not result:
            self.set_result(False)
            return

        self.goto(self.enter_passphrase)

    async def enter_passphrase(self):
        from pages import TextInputPage
        from constants import MAX_PASSPHRASE_LENGTH

        # No digit for a held key: an accidental hold would change the passphrase, and open another wallet
        passphrase = await TextInputPage(card_header={'title': 'Enter Passphrase'},
                                         initial_text=self.passphrase or '',
                                         max_length=MAX_PASSPHRASE_LENGTH,
                                         hold_digits=False).show()

        # Exit text input, means we want to go back, and no need to prompt for reverting to no passphrase
        if passphrase is None or (len(passphrase) == 0 and passphrase == self.prev_passphrase):
            self.check_attempt()
            return

        # Clear passphrase, previous passphrase is in use
        if len(passphrase) == 0:
            self.goto(self.clear_passphrase)
            return

        # Revert passphrase to entered field, no need to check xfp
        if passphrase == self.prev_passphrase:
            self.check_attempt()
            return

        self.msg = 'Apply'
        self.passphrase = passphrase
        self.goto(self.apply_passphrase)

    async def clear_passphrase(self):
        from pages import QuestionPage
        result = await QuestionPage(text='Clear the active passphrase?').show()

        if not result:
            if not self.back():
                self.set_result(False)
            return

        self.msg = 'Clear'
        self.passphrase = ''
        self.goto(self.apply_passphrase)

    async def apply_passphrase(self):
        from utils import spinner_task
        from errors import Error
        from tasks import apply_passphrase_task
        from pages import ErrorPage

        (error,) = await spinner_task("{}ing passphrase".format(self.msg),
                                      apply_passphrase_task,
                                      args=[self.passphrase])

        if error is not None:
            if error is Error.NOT_BIP39_MODE:
                await ErrorPage(text="This seed was imported without seed words, so it can't use a passphrase.").show()
            else:
                await ErrorPage(text='Unable to {} passphrase.'.format(self.msg.lower())).show()
            self.set_result(False)
            return

        self.goto(self.confirm_xfp if self.saved_xfp is None else self.check_saved_xfp)

    async def confirm_xfp(self):
        import common
        from utils import xfp2str
        from pages import QuestionPage, SuccessPage

        xfp = common.settings.get('xfp', '---')

        # Make a success page
        if len(self.passphrase) == 0 or self.passphrase == self.prev_passphrase:
            await SuccessPage(
                text='Passphrase {}ed.\n\nFingerprint:\n\n{}'.format(
                    self.msg.lower(),  # this is either 'revert' or 'clear' at this point
                    xfp2str(xfp))
            ).show()
            self.goto(self.finish)
            return

        self.attempted = True
        result = await QuestionPage(
            text='Passphrase applied.\n\nFingerprint correct?\n\n{}'.format(xfp2str(xfp))
        ).show()

        if result is False:
            self.goto(self.enter_passphrase)
            return

        self.goto(self.offer_save)

    async def check_saved_xfp(self):
        import common
        from utils import spinner_task, xfp2str
        from tasks import apply_passphrase_task
        from pages import ErrorPage, SuccessPage

        xfp = common.settings.get('xfp')
        if xfp == self.saved_xfp:
            await SuccessPage(text='Passphrase loaded.\n\nFingerprint: {}'.format(xfp2str(xfp))).show()
        else:
            (error,) = await spinner_task('Clearing passphrase', apply_passphrase_task, args=[''])
            if error is None:
                text = "The wallet fingerprint doesn't match the saved fingerprint ({}).\n\nNo passphrase is active."
            else:
                text = 'Fingerprint mismatch.\nExpected: {}\n\nRestart Passport to clear the passphrase.'
            await ErrorPage(text=text.format(xfp2str(self.saved_xfp))).show()
        self.goto(self.finish)

    async def offer_save(self):
        from pages import LongQuestionPage

        result = await LongQuestionPage(
            text='Save this passphrase to microSD?\n\n'
                 'Your passphrase will be encrypted. '
                 'Anyone with your seed phrase and this original card can restore it.\n\n'
                 'Keep a separate backup in case the card is lost or damaged.').show()
        self.goto(self.save if result else self.finish)

    async def save(self):
        import common
        import saved_passphrases
        from files import CardMissingError
        from pages import ErrorPage, InsertMicroSDPage, SuccessPage

        try:
            saved = saved_passphrases.save(common.settings.get('xfp'), self.passphrase)
        except CardMissingError:
            # Retrying runs this state again.
            if not await InsertMicroSDPage().show():
                self.goto(self.finish)
            return
        except ValueError:
            await ErrorPage(text=saved_passphrases.CANT_OPEN).show()
            self.goto(self.finish)
            return
        except Exception as e:
            await ErrorPage(text='Unable to save passphrase.\n\n{}'.format(e)).show()
            self.goto(self.finish)
            return

        if saved:
            await SuccessPage(text='Passphrase saved to microSD.').show()
        else:
            await ErrorPage(text='This microSD card already holds {} saved passphrases. '
                                 'Delete one to save another.'.format(saved_passphrases.MAX_ENTRIES)).show()
        self.goto(self.finish)

    async def finish(self):
        import common
        import stash
        from flows import review_registrations
        from utils import start_task

        # The start only asks about the main wallet's registrations.
        if stash.get_passphrase() not in ('', self.prev_passphrase):
            await review_registrations()

        common.ui.update_cards(stay_on_last_card=True)

        async def start_main_task():
            common.ui.start_card_task(card_idx=common.ui.active_card_idx)

        start_task(start_main_task())

        await self.wait_to_die()

        self.set_result(True)
