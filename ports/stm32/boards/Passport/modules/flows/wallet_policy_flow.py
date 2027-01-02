# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

import gc

from flows import Flow, SaveToMicroSDFlow


def _save_error(error, text):
    from errors import Error
    from ext_settings import SETTINGS_FULL
    return SETTINGS_FULL if error is Error.USER_SETTINGS_FULL else text


def _decode_policy(data):
    import chains
    import stash
    from policy_transport import decode_policy_transport

    gc.collect()
    chain = chains.current_chain()
    with stash.SensitiveValues() as sv:
        def derive_node(path):
            node = sv.node.clone()
            for element in path:
                node.derive(element)
            return node

        policy = decode_policy_transport(data, chain, sv.get_xfp(), derive_node)
    gc.collect()
    return policy


def _verify_current_seed(policy, chain):
    """Re-prove the complete registered xpub before an address response."""
    import stash
    with stash.SensitiveValues() as sv:
        def derive_node(path):
            node = sv.node.clone()
            for element in path:
                node.derive(element)
            return node

        policy.verify_owned_key(chain, derive_node)


class ImportWalletPolicyFlow(Flow):
    question = 'Register {}?'

    def __init__(self, policy):
        self.policy = policy
        self.error = None
        self.key_names = list(policy.key_names)
        # Liana's unspendable key, which has no origin, isn't a signer to name.
        self.external_key_indexes = tuple(
            index for index in range(len(policy.keys))
            if index not in policy.owned_key_indexes and policy.keys[index].fingerprint is not None)
        self.key_name_position = 0
        super().__init__(initial_state=self.check_saved, name='ImportWalletPolicyFlow')

    async def check_saved(self):
        from common import settings
        from registration_mac import HELD
        from wallet_policy import WalletPolicyRegistry

        saved, state = WalletPolicyRegistry(settings).find_same(self.policy)
        if state == HELD:
            # Importing it again approves the saved policy, so it's reviewed under its own names.
            self.policy = saved
            self.goto(self.show_overview, save_curr=False)
        else:
            self.goto(self.choose_name, save_curr=False)

    async def choose_name(self):
        import microns
        from pages import TextInputPage
        from wallet_policy import MAX_POLICY_NAME_LENGTH

        result = await TextInputPage(
            title='Wallet Policy Name', initial_text=self.policy.name,
            max_length=MAX_POLICY_NAME_LENGTH, capitalize=True, left_micron=microns.Cancel,
            right_micron=microns.Checkmark).show()
        if result is None:
            self.set_result(False)
            return
        result = result.strip()
        if not result:
            return
        try:
            self.policy = self.policy.rename(result)
        except BaseException as exc:
            self.error = str(exc)
            self.goto(self.show_error)
            return
        self.key_name_position = 0
        self.goto(self.choose_key_name if self.external_key_indexes else self.show_overview)

    async def choose_key_name(self):
        import microns
        from pages import ErrorPage, TextInputPage
        from policy_display import format_fingerprint, suggested_key_name
        from wallet_policy import MAX_KEY_NAME_LENGTH

        if self.key_name_position >= len(self.external_key_indexes):
            try:
                self.policy = self.policy.name_keys(self.key_names)
            except BaseException as exc:
                self.error = str(exc)
                self.goto(self.show_error)
                return
            self.goto(self.show_overview)
            return

        key_index = self.external_key_indexes[self.key_name_position]
        key = self.policy.keys[key_index]
        initial = self.key_names[key_index] or suggested_key_name(self.policy, key_index)
        result = await TextInputPage(
            card_header={'title': 'Name Signer'},
            title='Fingerprint\n{}'.format(format_fingerprint(key.fingerprint)),
            initial_text=initial, max_length=MAX_KEY_NAME_LENGTH, capitalize=True,
            left_micron=microns.Back, right_micron=microns.Checkmark).show()
        if result is None:
            if self.key_name_position:
                self.key_name_position -= 1
            else:
                self.back()
            return
        result = result.strip()
        if not result:
            await ErrorPage('Enter a name for this signer.').show()
            return
        self.key_names[key_index] = result
        self.key_name_position += 1

    async def show_overview(self):
        from flows import SeriesOfPagesFlow
        from pages import LongTextPage
        gc.collect()
        # A spending path can go on below the fold, so each page must be read to its end, as when
        # importing a multisig wallet and when signing.
        page_args = [{
            'card_header': {'title': 'Wallet policy'},
            'text': text,
            'centered': not text.startswith('Path '),
            'require_scroll_to_end': True,
        } for text in self.policy.format_review_pages()]
        gc.collect()
        result = await SeriesOfPagesFlow(LongTextPage, page_args).run()
        if result:
            self.goto(self.choose_technical_details)
        else:
            if self.external_key_indexes:
                self.key_name_position = len(self.external_key_indexes) - 1
            if not self.back():
                self.set_result(False)

    async def choose_technical_details(self):
        import microns
        from pages import YesNoChooserPage
        result = await YesNoChooserPage(
            text='Review the raw descriptor and extended public keys?',
            yes_text='Technical details', no_text='Continue',
            initial_value=False, left_micron=microns.Back).show()
        if result is None:
            self.back()
        elif result:
            self.goto(self.show_details)
        else:
            self.goto(self.confirm_import)

    async def show_details(self):
        from pages import LongTextPage
        result = await LongTextPage(
            card_header={'title': 'Technical details'},
            text=self.policy.format_details(), centered=False).show()
        if result:
            self.goto(self.confirm_import)
        else:
            self.back()

    async def confirm_import(self):
        from pages import LongQuestionPage
        from styles.colors import HIGHLIGHT_TEXT_HEX
        from utils import escape_text, recolor
        gc.collect()
        # The last blank line keeps the checksum clear of the card's bottom edge.
        text = (self.question + '\n\n{}\n\n{}\n{}\n').format(
            recolor(HIGHLIGHT_TEXT_HEX, escape_text(self.policy.name)),
            self.policy.format_confirmation(),
            recolor(HIGHLIGHT_TEXT_HEX, 'Policy checksum'),
            recolor(HIGHLIGHT_TEXT_HEX, self.policy.descriptor_check()))
        gc.collect()
        result = await LongQuestionPage(text=text).show()
        if result:
            self.goto(self.save_policy)
        else:
            self.set_result(False)

    async def save_policy(self):
        from common import settings
        from errors import Error
        from pages import ErrorPage, SuccessPage
        from registration_mac import HELD, VERIFIED
        from tasks.wallet_policy_task import approve_wallet_policy_task, save_wallet_policy_task
        from utils import spinner_task
        from wallet_policy import WalletPolicyRegistry

        saved, state = WalletPolicyRegistry(settings).find_same(self.policy)
        task = save_wallet_policy_task
        if state == VERIFIED:
            await ErrorPage('This wallet policy is already registered.').show()
            self.set_result(False)
            return
        if saved:
            if state != HELD:
                self.goto(self.refuse)
                return
            # This import is the user's check, as at start-up: approve the saved copy in place.
            self.policy, task = saved, approve_wallet_policy_task
        error, = await spinner_task('Saving wallet policy', task, args=[self.policy])
        if error is Error.USER_SETTINGS_FULL:
            await ErrorPage('Not enough settings space to save this wallet policy.').show()
            self.set_result(False)
            return
        if error is not None:
            await ErrorPage('Unable to save wallet policy.').show()
            self.set_result(False)
            return
        from flows import AutoBackupFlow
        await AutoBackupFlow().run()
        await SuccessPage('Wallet policy registered').show()
        self.goto(self.choose_next_action)

    async def choose_next_action(self):
        import microns
        from pages import ChooserPage
        options = [
            {'label': 'Verify an address', 'value': 'verify'},
            {'label': 'Back up wallet policy', 'value': 'backup'},
        ]
        if self.external_key_indexes:
            options.append({'label': 'Label signer keys', 'value': 'name_keys'})
        options.extend([
            {'label': 'View technical details', 'value': 'details'},
            {'label': 'Finish', 'value': 'finish'},
        ])
        result = await ChooserPage(
            card_header={'title': 'Wallet registered'},
            text='Recommended next steps', options=options,
            initial_value='verify', scroll_fix=True,
            left_micron=microns.Back).show()
        if result is None or result == 'finish':
            self.set_result(True)
        elif result == 'verify':
            self.goto(self.verify_first_address)
        elif result == 'backup':
            self.goto(self.choose_backup_method)
        elif result == 'name_keys':
            self.goto(self.label_signer_keys)
        else:
            self.goto(self.view_registered_details)

    async def verify_first_address(self):
        from flows import VerifyAddressFlow
        result = await VerifyAddressFlow(
            sig_type='policy', wallet_policy=self.policy).run()
        if result:
            # Registration is complete and the receive address is verified.
            # Exit the import flow so the parent Wallet Policies menu refreshes.
            self.set_result(True)
        else:
            self.goto(self.choose_next_action, save_curr=False)

    async def choose_backup_method(self):
        import microns
        from pages import YesNoChooserPage
        result = await YesNoChooserPage(
            text='How would you like to back up this wallet policy?',
            yes_text='QR code', no_text='microSD',
            initial_value=True, left_micron=microns.Back).show()
        if result is None:
            self.goto(self.choose_next_action, save_curr=False)
        elif result:
            self.goto(self.backup_via_qr)
        else:
            self.goto(self.backup_via_microsd)

    async def backup_via_qr(self):
        await ExportWalletPolicyQRFlow(context=self.policy.registration_id).run()
        self.goto(self.choose_next_action, save_curr=False)

    async def backup_via_microsd(self):
        await ExportWalletPolicyMicroSDFlow(context=self.policy.registration_id).run()
        self.goto(self.choose_next_action, save_curr=False)

    async def label_signer_keys(self):
        result = await NameWalletPolicyKeysFlow(context=self.policy.registration_id).run()
        if result:
            from common import settings
            from wallet_policy import WalletPolicyRegistry
            self.policy = WalletPolicyRegistry(settings).get(self.policy.registration_id)
        self.goto(self.choose_next_action, save_curr=False)

    async def view_registered_details(self):
        import microns
        from pages import LongTextPage
        await LongTextPage(
            card_header={'title': 'Technical details'},
            text=self.policy.format_details(), centered=False,
            right_micron=microns.Checkmark).show()
        self.goto(self.choose_next_action, save_curr=False)

    async def show_error(self):
        from pages import ErrorPage
        await ErrorPage(self.error).show()
        self.set_result(False)

    async def refuse(self):
        from pages import ErrorPage
        await ErrorPage("This wallet policy can't be verified. Delete it and import it again from "
                        "your coordinator.").show()
        self.set_result(False)


class ReviewWalletPolicyFlow(ImportWalletPolicyFlow):
    # A policy saved before Passport checked MACs is used again once the user keeps it.
    question = 'Keep {}?'

    def __init__(self, context=None):
        from common import settings
        from registration_mac import HELD
        from wallet_policy import WalletPolicyRegistry

        policy, state = WalletPolicyRegistry(settings).find(context)
        super().__init__(policy)
        self.state = self.explain if state == HELD else self.refuse

    async def explain(self):
        from pages import InfoPage
        await InfoPage(card_header={'title': 'Check Wallet'},
                       text='Passport now checks wallet policies for changes. Make sure these details '
                            'match your coordinator before you continue.').show()
        self.goto(self.show_overview)

    async def confirm_import(self):
        from common import settings
        from pages import InfoPage
        from wallet_policy import WalletPolicyRegistry
        await super().confirm_import()
        if self.done:
            if WalletPolicyRegistry(settings).in_backups(self.policy):
                text = ("This wallet policy won't be used, and won't be in new microSD backups, until "
                        'you approve or delete it.')
            else:
                text = "This wallet policy won't be used until you approve or delete it."
            await InfoPage(text=text).show()

    async def save_policy(self):
        from common import settings
        from errors import Error
        from pages import ErrorPage, InfoPage
        from registration_mac import VERIFIED
        from tasks.wallet_policy_task import approve_wallet_policy_task
        from utils import spinner_task
        from wallet_policy import WalletPolicyRegistry

        if WalletPolicyRegistry(settings).find_same(self.policy)[1] == VERIFIED:
            # The same wallet, registered twice from differently written templates. With both
            # in use, nothing could be signed.
            await ErrorPage('This wallet policy is already registered. You can delete this copy.').show()
            self.set_result(False)
            return
        error, = await spinner_task('Saving wallet policy', approve_wallet_policy_task, args=[self.policy])
        if error is Error.USER_SETTINGS_FULL:
            await ErrorPage('Not enough settings space to save this wallet policy.').show()
        elif error is not None:
            await ErrorPage('Unable to save wallet policy.').show()
        else:
            if WalletPolicyRegistry(settings).in_backups(self.policy):
                text = 'Make a new microSD backup so it includes this wallet policy.'
            else:
                text = ("This wallet policy uses a passphrase, so microSD backups won't include it. To "
                        'keep a copy, export it from Settings > Bitcoin > Wallet Policies.')
            await InfoPage(text=text).show()
        self.set_result(error is None)


class ImportWalletPolicyFromQRFlow(Flow):
    def __init__(self):
        self.error = None
        super().__init__(initial_state=self.scan, name='ImportWalletPolicyFromQRFlow')

    async def scan(self):
        from data_codecs.qr_type import QRType
        from flows import ScanQRFlow
        from foundation import ur
        from errors import Error

        result = await ScanQRFlow(
            qr_types=[QRType.QR, QRType.UR2], ur_types=[ur.Value.BYTES],
            data_description='a wallet policy').run()
        if result is None:
            self.set_result(False)
            return
        if result in (Error.QR_TOO_LARGE, Error.PSBT_OVERSIZED):
            self.error = 'Wallet policy QR code is too large. Import it from microSD instead.'
            self.goto(self.show_error)
            return
        try:
            data = result.unwrap_bytes() if hasattr(result, 'unwrap_bytes') else result
            policy = _decode_policy(data)
        except BaseException as exc:
            self.error = str(exc) or 'Wallet Policy Import Error'
            self.goto(self.show_error)
            return
        flow = ImportWalletPolicyFlow(policy)
        # Import buffers would otherwise stay live throughout registration.
        del data, result, policy
        gc.collect()
        result = await flow.run()
        self.set_result(result)

    async def show_error(self):
        from pages import ErrorPage
        await ErrorPage(self.error).show()
        self.error = None
        self.reset(self.scan)


class ImportWalletPolicyFromMicroSDFlow(Flow):
    def __init__(self):
        self.error = None
        super().__init__(initial_state=self.choose_file,
                         name='ImportWalletPolicyFromMicroSDFlow')

    async def choose_file(self):
        from flows import FilePickerFlow
        from tasks import read_file_task
        from policy_transport import bounded_transport_read
        from utils import spinner_task

        result = await FilePickerFlow(show_folders=True).run()
        if result is None:
            self.set_result(False)
            return
        _, full_path, is_folder = result
        if is_folder:
            return
        data, error = await spinner_task(
            'Reading policy', read_file_task, args=[full_path, True, bounded_transport_read])
        if error is not None:
            self.error = 'Unable to read wallet policy file.'
            self.goto(self.show_error)
            return
        try:
            policy = _decode_policy(data)
        except BaseException as exc:
            self.error = str(exc) or 'Wallet Policy Import Error'
            self.goto(self.show_error)
            return
        flow = ImportWalletPolicyFlow(policy)
        del data, policy
        gc.collect()
        result = await flow.run()
        self.set_result(result)

    async def show_error(self):
        from pages import ErrorPage
        await ErrorPage(self.error).show()
        self.error = None
        self.reset(self.choose_file)


class ViewWalletPolicyFlow(Flow):
    def __init__(self, context=None):
        from common import settings
        from wallet_policy import WalletPolicyRegistry
        self.policy = WalletPolicyRegistry(settings).get(context)
        super().__init__(initial_state=self.show_overview, name='ViewWalletPolicyFlow')

    async def show_overview(self):
        from flows import SeriesOfPagesFlow
        from pages import ErrorPage, LongTextPage
        if self.policy is None:
            await ErrorPage('Wallet policy was not found.').show()
            self.set_result(False)
            return
        gc.collect()
        page_args = [{
            'card_header': {'title': 'Wallet policy'},
            'text': text,
            'centered': not text.startswith('Path '),
        } for text in self.policy.format_review_pages()]
        gc.collect()
        result = await SeriesOfPagesFlow(LongTextPage, page_args).run()
        if result:
            self.goto(self.choose_technical_details)
        else:
            self.set_result(False)

    async def choose_technical_details(self):
        import microns
        from pages import YesNoChooserPage
        result = await YesNoChooserPage(
            text='Review the raw descriptor and extended public keys?',
            yes_text='Technical details', no_text='Done',
            initial_value=False, left_micron=microns.Back).show()
        if result is None:
            self.back()
        elif result:
            self.goto(self.show_details)
        else:
            self.set_result(True)

    async def show_details(self):
        import microns
        from pages import LongTextPage
        result = await LongTextPage(
            card_header={'title': 'Technical details'},
            text=self.policy.format_details(), centered=False,
            right_micron=microns.Checkmark).show()
        if result:
            self.set_result(True)
        else:
            self.back()


class RenameWalletPolicyFlow(Flow):
    def __init__(self, context=None):
        from common import settings
        from wallet_policy import WalletPolicyRegistry
        self.policy = WalletPolicyRegistry(settings).get(context)
        super().__init__(initial_state=self.choose_name, name='RenameWalletPolicyFlow')

    async def choose_name(self):
        import microns
        from pages import ErrorPage, TextInputPage
        from wallet_policy import MAX_POLICY_NAME_LENGTH
        if self.policy is None:
            await ErrorPage('Wallet policy was not found.').show()
            self.set_result(False)
            return
        result = await TextInputPage(
            title='Wallet Policy Name', initial_text=self.policy.name,
            max_length=MAX_POLICY_NAME_LENGTH, capitalize=True, left_micron=microns.Cancel,
            right_micron=microns.Checkmark).show()
        if result is None:
            self.set_result(False)
            return
        result = result.strip()
        if not result:
            return
        from tasks.wallet_policy_task import rename_wallet_policy_task
        from utils import spinner_task
        error, = await spinner_task(
            'Renaming policy', rename_wallet_policy_task,
            args=[self.policy.registration_id, result])
        if error is not None:
            await ErrorPage(_save_error(error, 'Unable to rename wallet policy.')).show()
            self.set_result(False)
            return
        from flows import AutoBackupFlow
        from pages import SuccessPage
        await SuccessPage('Wallet policy renamed').show()
        await AutoBackupFlow().run()
        self.set_result(True)


class NameWalletPolicyKeysFlow(Flow):
    def __init__(self, context=None):
        from common import settings
        from wallet_policy import WalletPolicyRegistry
        self.policy = WalletPolicyRegistry(settings).get(context)
        self.key_names = list(self.policy.key_names) if self.policy else []
        self.external_key_indexes = tuple(
            index for index in range(len(self.policy.keys))
            if index not in self.policy.owned_key_indexes and
            self.policy.keys[index].fingerprint is not None) if self.policy else ()
        self.key_name_position = 0
        super().__init__(initial_state=self.choose_key_name,
                         name='NameWalletPolicyKeysFlow')

    async def choose_key_name(self):
        import microns
        from pages import ErrorPage, TextInputPage
        from policy_display import format_fingerprint, suggested_key_name
        from wallet_policy import MAX_KEY_NAME_LENGTH

        if self.policy is None:
            await ErrorPage('Wallet policy was not found.').show()
            self.set_result(False)
            return
        if not self.external_key_indexes:
            await ErrorPage('This wallet policy has no external signers.').show()
            self.set_result(False)
            return
        if self.key_name_position >= len(self.external_key_indexes):
            self.goto(self.save_key_names)
            return

        key_index = self.external_key_indexes[self.key_name_position]
        key = self.policy.keys[key_index]
        initial = self.key_names[key_index] or suggested_key_name(self.policy, key_index)
        result = await TextInputPage(
            card_header={'title': 'Name Signer'},
            title='Fingerprint\n{}'.format(format_fingerprint(key.fingerprint)),
            initial_text=initial, max_length=MAX_KEY_NAME_LENGTH, capitalize=True,
            left_micron=microns.Back, right_micron=microns.Checkmark).show()
        if result is None:
            if self.key_name_position:
                self.key_name_position -= 1
            else:
                self.set_result(False)
            return
        result = result.strip()
        if not result:
            await ErrorPage('Enter a name for this signer.').show()
            return
        self.key_names[key_index] = result
        self.key_name_position += 1

    async def save_key_names(self):
        from flows import AutoBackupFlow
        from pages import ErrorPage, SuccessPage
        from tasks.wallet_policy_task import rename_wallet_policy_keys_task
        from utils import spinner_task

        error, = await spinner_task(
            'Saving signer names', rename_wallet_policy_keys_task,
            args=[self.policy.registration_id, self.key_names])
        if error is not None:
            await ErrorPage(_save_error(error, 'Unable to save signer names.')).show()
            self.set_result(False)
            return
        await SuccessPage('Signer names saved').show()
        await AutoBackupFlow().run()
        self.set_result(True)


class DeleteWalletPolicyFlow(Flow):
    def __init__(self, context=None):
        from common import settings
        from wallet_policy import WalletPolicyRegistry
        # Also one held back or refused by its MAC.
        self.policy, _ = WalletPolicyRegistry(settings).find(context)
        super().__init__(initial_state=self.confirm, name='DeleteWalletPolicyFlow')

    async def confirm(self):
        from pages import ErrorPage, QuestionPage
        from utils import escape_text
        if self.policy is None:
            await ErrorPage('Wallet policy was not found.').show()
            self.set_result(False)
            return
        result = await QuestionPage(
            'Delete wallet policy?\n\n{}\n\nPassport will not sign it until reimported.'.format(
                escape_text(self.policy.name))).show()
        if not result:
            self.set_result(False)
            return
        from tasks.wallet_policy_task import delete_wallet_policy_task
        from utils import spinner_task
        error, = await spinner_task(
            'Deleting policy', delete_wallet_policy_task,
            args=[self.policy.registration_id])
        if error is not None:
            await ErrorPage('Unable to delete wallet policy.').show()
            self.set_result(False)
            return
        from flows import AutoBackupFlow
        from pages import SuccessPage
        await SuccessPage('Wallet policy deleted').show()
        await AutoBackupFlow().run()
        self.set_result(True)


class ExportWalletPolicyQRFlow(Flow):
    def __init__(self, context=None):
        from common import settings
        from wallet_policy import WalletPolicyRegistry
        self.policy = WalletPolicyRegistry(settings).get(context)
        super().__init__(initial_state=self.show_qr, name='ExportWalletPolicyQRFlow')

    async def show_qr(self):
        gc.collect()
        from data_codecs.qr_type import QRType
        from foundation import ur
        from pages import ErrorPage, ShowQRPage
        from policy_transport import encode_policy_transport
        if self.policy is None:
            await ErrorPage('Wallet policy was not found.').show()
            self.set_result(False)
            return
        gc.collect()
        data = encode_policy_transport(self.policy).encode('utf-8')
        gc.collect()
        # The UR value borrows data, so retain it until the QR page closes.
        page = ShowQRPage(qr_type=QRType.UR2, qr_data=ur.new_bytes(data))
        gc.collect()
        await page.show()
        self.set_result(True)


class ExportWalletPolicyMicroSDFlow(SaveToMicroSDFlow):
    def __init__(self, context=None):
        from common import settings
        from policy_transport import encode_policy_transport
        from public_constants import DIR_WALLET_CONFIGS
        from utils import get_folder_path
        from wallet_policy import WalletPolicyRegistry
        policy = WalletPolicyRegistry(settings).get(context)
        if policy is None:
            raise ValueError('Wallet policy was not found')
        safe_name = ''.join(ch if ('0' <= ch <= '9' or 'a' <= ch <= 'z' or
                                   'A' <= ch <= 'Z' or ch in '-_') else '_'
                            for ch in policy.name)
        super().__init__(
            filename='{}-policy.json'.format(safe_name),
            path=get_folder_path(DIR_WALLET_CONFIGS),
            data=encode_policy_transport(policy), success_text='wallet policy')


class VerifyWalletPolicyAddressFlow(Flow):
    def __init__(self, context=None):
        self.registration_id = context
        super().__init__(initial_state=self.verify, name='VerifyWalletPolicyAddressFlow')

    async def verify(self):
        from common import settings
        from flows import VerifyAddressFlow
        from pages import ErrorPage
        from wallet_policy import WalletPolicyRegistry

        policy = WalletPolicyRegistry(settings).get(self.registration_id)
        if policy is None:
            await ErrorPage('Wallet policy was not found.').show()
            self.set_result(False)
            return
        self.set_result(await VerifyAddressFlow(sig_type='policy', wallet_policy=policy).run())


class VerifyWalletPolicyRequestFlow(Flow):
    """Derive a bound Liana address request and return a confirmation QR."""

    def __init__(self, context=None):
        self.registration_id = context
        self.request = None
        self.policy = None
        self.address = None
        self.error = None
        super().__init__(initial_state=self.scan, name='VerifyWalletPolicyRequestFlow')

    async def scan(self):
        import chains
        from common import settings
        from data_codecs.qr_type import QRType
        from flows import ScanQRFlow
        from foundation import ur
        from policy_transport import decode_address_request
        from wallet_policy import WalletPolicyRegistry

        result = await ScanQRFlow(
            qr_types=[QRType.UR2], ur_types=[ur.Value.BYTES],
            data_description='a Liana address request').run()
        if result is None:
            self.set_result(False)
            return
        try:
            data = result.unwrap_bytes() if hasattr(result, 'unwrap_bytes') else result
            self.request, self.policy, self.address = decode_address_request(
                data, chains.current_chain(), WalletPolicyRegistry(settings),
                self.registration_id)
            _verify_current_seed(self.policy, chains.current_chain())
        except BaseException as exc:
            self.error = str(exc) or 'Address Verification Error'
            self.goto(self.show_error)
            return
        self.goto(self.confirm)

    async def confirm(self):
        import microns
        from pages import LongQuestionPage
        from public_constants import MARGIN_FOR_ADDRESSES
        from styles.colors import HIGHLIGHT_TEXT_HEX
        from utils import escape_text, recolor, stylize_address
        branch = 'Receive' if self.request['branch'] == 0 else 'Change'
        text = '{}\n\n{} address ##{}\n\nPolicy checksum\n{}\n\n{}'.format(
            escape_text(self.policy.name), branch, self.request['index'],
            recolor(HIGHLIGHT_TEXT_HEX, self.policy.descriptor_check()),
            stylize_address(self.address))
        result = await LongQuestionPage(
            card_header={'title': 'Verify Liana Address'}, text=text,
            left_micron=microns.Back, margins=MARGIN_FOR_ADDRESSES).show()
        if result:
            self.goto(self.show_response)
        else:
            self.back()

    async def show_response(self):
        from common import settings
        from data_codecs.qr_type import QRType
        from foundation import ur
        from pages import ShowQRPage
        from policy_transport import encode_address_response
        from utils import xfp2str
        data = encode_address_response(
            self.request, self.address,
            xfp2str(settings.get('xfp')).lower()).encode('utf-8')
        await ShowQRPage(
            qr_type=QRType.UR2, qr_data=ur.new_bytes(data),
            caption='Scan this verified address in Liana').show()
        self.set_result(True)

    async def show_error(self):
        from pages import ErrorPage
        await ErrorPage(self.error).show()
        self.error = None
        self.reset(self.scan)
