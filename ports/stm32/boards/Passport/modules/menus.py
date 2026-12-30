# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# menus.py - Menu configuration

import lvgl as lv
from utils import has_seed, has_temporary_seed

########################################################################################
# Menu Item Fields
########################################################################################
# field            # type          # description
########################################################################################
# icon             # string        # icon
# label            # string        # label
# submenu          # menu function # a function that returns a list of menu items
# page             # Page          # page to display
# flow             # Flow          # flow to run
# args             # dict          # list of args passed to the submenu, page, or flow
# context          # any           # a specific arg that persists into deeper menus
# card_header      # dict          # specification of the item's card header
# statusbar        # dict          # specification of the item's statusbar
# auto_card_header # boolean       # set False to manipulate card headers manually
# exit_on_success  # booolean      # exit menu if this item is selected and returns True
# initial_selected_index # int     # a submenu arg
# is_top_level     # boolean       # a submenu arg
########################################################################################


def manage_account_menu():
    from flows import (RenameAccountFlow,
                       DeleteAccountFlow,
                       ConnectWalletFlow)
    from pages import AccountDetailsPage

    return [
        {'icon': 'ICON_FOLDER', 'label': 'View Details', 'page': AccountDetailsPage},
        {'icon': 'ICON_SIGN', 'label': 'Rename', 'flow': RenameAccountFlow},
        {'icon': 'ICON_CONNECT', 'label': 'Connect Wallet', 'flow': ConnectWalletFlow,
         'statusbar': {'title': 'CONNECT'}},
        {'icon': 'ICON_CANCEL', 'label': 'Delete', 'flow': DeleteAccountFlow},
    ]


def sign_message_submenu():
    from flows import SignElectrumMessageFlow, HealthCheckMicrosdFlow

    return [
        {'icon': 'ICON_SCAN_QR', 'label': 'Sign with QR Code', 'flow': SignElectrumMessageFlow,
         'statusbar': {'title': 'SIGN MESSAGE'}},
        {'icon': 'ICON_MICROSD', 'label': 'Sign with microSD', 'flow': HealthCheckMicrosdFlow,
         'statusbar': {'title': 'SIGN MESSAGE'}, 'args': {'normal_signing': True}},
    ]


def account_tools():
    from flows import VerifyAddressFlow, AddressExplorerFlow

    return [
        {'icon': 'ICON_VERIFY_ADDRESS', 'label': 'Verify Address', 'flow': VerifyAddressFlow},
        {'icon': 'ICON_SIGN', 'label': 'Sign a Message', 'submenu': sign_message_submenu,
         'statusbar': {'title': 'SIGN MESSAGE'}},
        {'icon': 'ICON_LIST', 'label': 'Explore Addresses', 'flow': AddressExplorerFlow,
         'statusbar': {'title': 'LIST ADDRESSES'}},
    ]


def account_menu():
    from flows import SignPsbtQRFlow, SignPsbtMicroSDFlow

    return [
        {'icon': 'ICON_SCAN_QR', 'label': 'Sign with QR Code', 'flow': SignPsbtQRFlow,
         'statusbar': {'title': 'SIGN'}},
        {'icon': 'ICON_MICROSD', 'label': 'Sign with microSD', 'flow': SignPsbtMicroSDFlow,
         'statusbar': {'title': 'SIGN'}},
        {'icon': 'ICON_SETUP', 'label': 'Account Tools', 'submenu': account_tools},
        {'icon': 'ICON_FOLDER', 'label': 'Manage Account', 'submenu': manage_account_menu},
    ]


def health_check_submenu():
    from flows import HealthCheckQRFlow, HealthCheckMicrosdFlow

    return [
        {'icon': 'ICON_SCAN_QR', 'label': 'Check with QR Code', 'flow': HealthCheckQRFlow,
         'statusbar': {'title': 'SIGN'}},
        {'icon': 'ICON_MICROSD', 'label': 'Check with microSD', 'flow': HealthCheckMicrosdFlow,
         'statusbar': {'title': 'SIGN'}},
    ]


def casa_menu():
    from flows import VerifyAddressFlow, SignPsbtQRFlow, SignPsbtMicroSDFlow, ConnectWalletFlow

    return [
        {'icon': 'ICON_SCAN_QR', 'label': 'Sign with QR Code', 'flow': SignPsbtQRFlow,
         'statusbar': {'title': 'SIGN'}},
        {'icon': 'ICON_MICROSD', 'label': 'Sign with microSD', 'flow': SignPsbtMicroSDFlow,
         'statusbar': {'title': 'SIGN'}},
        {'icon': 'ICON_VERIFY_ADDRESS', 'label': 'Verify Address', 'flow': VerifyAddressFlow},
        {'icon': 'ICON_HEALTH_CHECK', 'label': 'Health Check', 'submenu': health_check_submenu,
         'args': {'context': 'Casa'}},
        {'icon': 'ICON_CONNECT', 'label': 'Connect to Casa', 'flow': ConnectWalletFlow,
         'statusbar': {'title': 'CONNECT'}, 'args': {'sw_wallet': 'Casa'}},
    ]


def theya_menu():
    from flows import VerifyAddressFlow, SignPsbtQRFlow, SignPsbtMicroSDFlow, ConnectWalletFlow

    return [
        {'icon': 'ICON_SCAN_QR', 'label': 'Sign with QR Code', 'flow': SignPsbtQRFlow,
         'statusbar': {'title': 'SIGN'}},
        {'icon': 'ICON_MICROSD', 'label': 'Sign with microSD', 'flow': SignPsbtMicroSDFlow,
         'statusbar': {'title': 'SIGN'}},
        {'icon': 'ICON_VERIFY_ADDRESS', 'label': 'Verify Address', 'flow': VerifyAddressFlow},
        {'icon': 'ICON_HEALTH_CHECK', 'label': 'Health Check', 'submenu': health_check_submenu,
         'args': {'context': 'Theya'}},
        {'icon': 'ICON_CONNECT', 'label': 'Connect to Theya', 'flow': ConnectWalletFlow,
         'statusbar': {'title': 'CONNECT'}, 'args': {'sw_wallet': 'Theya'}},
    ]


def postmix_menu():
    from flows import (
        VerifyAddressFlow,
        SignPsbtQRFlow,
        SignPsbtMicroSDFlow,
        ConnectWalletFlow,
        AddressExplorerFlow)

    return [
        {'icon': 'ICON_SCAN_QR', 'label': 'Sign with QR Code', 'flow': SignPsbtQRFlow,
         'statusbar': {'title': 'SIGN'}},
        {'icon': 'ICON_MICROSD', 'label': 'Sign with microSD', 'flow': SignPsbtMicroSDFlow,
         'statusbar': {'title': 'SIGN'}},
        {'icon': 'ICON_SETUP', 'label': 'Account Tools', 'submenu': account_tools},
        {'icon': 'ICON_CONNECT', 'label': 'Connect Wallet', 'flow': ConnectWalletFlow,
         'statusbar': {'title': 'CONNECT'}},
    ]


def plus_menu():
    from utils import is_passphrase_active, has_permanent_seed
    from flows import NewAccountFlow, ApplyPassphraseFlow, RestorePassphraseFlow, TemporarySeedFlow

    return [
        {'icon': 'ICON_ADD_ACCOUNT', 'label': 'New Account', 'flow': NewAccountFlow},
        {'icon': 'ICON_PASSPHRASE', 'label': 'Enter Passphrase', 'flow': ApplyPassphraseFlow,
         'statusbar': {'title': 'PASSPHRASE'}, 'is_visible': lambda: not is_passphrase_active()},
        {'icon': 'ICON_PASSPHRASE', 'label': 'Clear Passphrase', 'flow': ApplyPassphraseFlow,
         'args': {'passphrase': ''}, 'statusbar': {'title': 'PASSPHRASE'}, 'is_visible': is_passphrase_active},
        {'icon': 'ICON_PASSPHRASE', 'label': 'Change Passphrase', 'flow': ApplyPassphraseFlow,
         'statusbar': {'title': 'PASSPHRASE'}, 'is_visible': is_passphrase_active},
        {'icon': 'ICON_PASSPHRASE', 'label': 'Load Passphrase', 'flow': RestorePassphraseFlow,
         'statusbar': {'title': 'PASSPHRASE'}},
        {'icon': 'ICON_HOURGLASS', 'label': 'Temporary Seed', 'flow': TemporarySeedFlow,
         'statusbar': {'title': 'TEMPORARY SEED'}, 'is_visible': lambda: not has_temporary_seed()},
        {'icon': 'ICON_HOURGLASS', 'label': 'Clear Temporary Seed', 'flow': TemporarySeedFlow,
         'args': {'clear': True}, 'statusbar': {'title': 'TEMPORARY SEED'},
         'is_visible': lambda: has_temporary_seed() and has_permanent_seed()},
    ]


def device_menu():
    from flows import AboutFlow, ChangePINFlow, RenameDeviceFlow
    from pages import AutoShutdownSettingPage, BrightnessSettingPage, BatteryPage
    from utils import is_logged_in

    return [
        {'icon': 'ICON_BRIGHTNESS', 'label': 'Screen Brightness', 'page': BrightnessSettingPage},
        {'icon': 'ICON_COUNTDOWN', 'label': 'Auto-Shutdown', 'page': AutoShutdownSettingPage},
        {'icon': 'ICON_PIN', 'label': 'Change PIN', 'flow': ChangePINFlow, 'is_visible': is_logged_in},
        {'icon': 'ICON_BATTERY', 'label': 'Battery', 'page': BatteryPage},
        {'icon': 'ICON_SIGN', 'label': 'Rename Device', 'flow': RenameDeviceFlow},
        {'icon': 'ICON_INFO', 'label': 'About', 'flow': AboutFlow},
    ]


def backup_menu():
    from flows import BackupFlow, RestoreBackupFlow, VerifyBackupFlow, ViewBackupCodeFlow

    return [
        {'icon': 'ICON_BACKUP', 'label': 'Backup Now', 'flow': BackupFlow, 'is_visible': has_seed},
        {'icon': 'ICON_RETRY', 'label': 'Restore', 'flow': RestoreBackupFlow,
         'args': {'refresh_cards_when_done': True}, 'is_visible': lambda: not has_temporary_seed()},
        {'icon': 'ICON_CIRCLE_CHECK', 'label': 'Verify Backup', 'flow': VerifyBackupFlow},
        {'icon': 'ICON_PIN', 'label': 'View Backup Code', 'flow': ViewBackupCodeFlow,
            'statusbar': {'title': 'BACKUP', 'icon': 'ICON_PIN'}, 'is_visible': has_seed}
    ]


def seed_item_menu():
    from utils import toggle_key_hidden, is_key_hidden

    from flows import (
        ViewDerivedKeyDetailsFlow,
        RenameDerivedKeyFlow,
        ExportDerivedKeyFlow,
        TemporarySeedFlow)
    return [
        {'icon': 'ICON_ONE_KEY', 'label': 'View Details', 'flow': ViewDerivedKeyDetailsFlow},
        {'icon': 'ICON_SIGN', 'label': 'Rename', 'flow': RenameDerivedKeyFlow, 'auto_card_header': False},
        {'icon': 'ICON_SCAN_QR', 'label': 'Export', 'flow': ExportDerivedKeyFlow},
        {'icon': 'ICON_HOURGLASS', 'label': 'Temporary Seed', 'flow': TemporarySeedFlow,
         'is_visible': lambda: not has_temporary_seed()},
        {'icon': 'ICON_ERASE',
         'label': 'Hide Key',
         'action': lambda item, context: toggle_key_hidden(item, context),
         'is_toggle': True,
         'value': lambda context: is_key_hidden(context)},
    ]


def key_item_menu():
    from utils import toggle_key_hidden, is_key_hidden

    from flows import (
        ViewDerivedKeyDetailsFlow,
        RenameDerivedKeyFlow,
        ExportDerivedKeyFlow)
    return [
        {'icon': 'ICON_ONE_KEY', 'label': 'View Details', 'flow': ViewDerivedKeyDetailsFlow},
        {'icon': 'ICON_SIGN', 'label': 'Rename', 'flow': RenameDerivedKeyFlow, 'auto_card_header': False},
        {'icon': 'ICON_SCAN_QR', 'label': 'Export', 'flow': ExportDerivedKeyFlow},
        {'icon': 'ICON_ERASE',
         'label': 'Hide Key',
         'action': lambda item, context: toggle_key_hidden(item, context),
         'is_toggle': True,
         'value': lambda context: is_key_hidden(context)},
    ]


def new_key_menu():
    from flows import NewDerivedKeyFlow
    from derived_key import key_types

    result = []
    for key_type in key_types:
        title = key_type['title']
        icon = key_type['icon']
        result.append({'icon': icon,
                       'label': title,
                       'flow': NewDerivedKeyFlow,
                       'statusbar': {'title': title.upper(),
                                     'icon': icon},
                       'args': {'context': key_type},
                       'exit_on_success': True})
    return result


def manage_keys():
    from utils import toggle_showing_hidden_keys, are_hidden_keys_showing
    return [
        {'icon': 'ICON_TWO_KEYS',
         'label': 'Show Hidden',
         'action': lambda item, context: toggle_showing_hidden_keys(),
         'is_toggle': True,
         'value': lambda context: are_hidden_keys_showing()},
    ]


def nostr_menu():
    from utils import is_dev_build

    if is_dev_build():
        from developer import NostrDelegationFlow
        return [{'icon': 'ICON_SIGN', 'label': 'Delegate', 'flow': NostrDelegationFlow}]
    return []


def key_manager_menu():
    from utils import get_derived_keys, are_hidden_keys_showing, escape_text
    from derived_key import get_key_type_from_tn
    from common import settings

    result = []

    keys = get_derived_keys()
    xfp = settings.get('xfp')
    showing_hidden = are_hidden_keys_showing()

    for key in keys:
        if key['xfp'] == xfp and (not key['hidden'] or showing_hidden):
            key_type = get_key_type_from_tn(key.get('tn', None))

            if not key_type:
                continue

            title = "{} ({})".format(escape_text(key['name']), key['index'])

            result.append({'icon': key_type['icon'],
                           'label': title,
                           'submenu': seed_item_menu if key_type['words'] else key_item_menu,
                           'card_header': {'title': title,
                                           'right_icon': key_type['icon']},
                           'statusbar': {'title': 'KEY MANAGER'},
                           'args': {'context': key, 'dynamic': key_type.get('menu', None),
                                    'item_vertical_padding': 9},
                           'auto_card_header': False})

    result.append({'icon': 'ICON_ONE_KEY', 'label': 'New Key', 'submenu': new_key_menu})
    result.append({'icon': 'ICON_SETTINGS', 'label': 'Manage', 'submenu': manage_keys})

    return result


def bitcoin_menu():
    from flows import SetChainFlow
    from pages import UnitsSettingPage
    from utils import is_logged_in

    return [
        {'icon': 'ICON_BITCOIN', 'label': 'Units', 'page': UnitsSettingPage, 'is_visible': is_logged_in},
        {'icon': 'ICON_TWO_KEYS', 'label': 'Multisig', 'submenu': multisig_menu, 'is_visible': has_seed},
        {'icon': 'ICON_TWO_KEYS', 'label': 'Wallet Policies', 'submenu': wallet_policy_menu,
         'is_visible': has_seed},
        {'icon': 'ICON_NETWORK', 'label': 'Network', 'flow': SetChainFlow, 'statusbar': {},
         'is_visible': is_logged_in},
    ]


def update_menu():
    from flows import UpdateFirmwareFlow, ViewCurrentFirmwareFlow
    from utils import is_logged_in
    import passport

    title = 'UPDATE' + (' FIRMWARE' if passport.IS_COLOR else '')
    return [
        {'icon': 'ICON_FIRMWARE',
         'label': 'Update Firmware',
         'flow': UpdateFirmwareFlow,
         'is_visible': is_logged_in,
         'statusbar': {'title': title, 'icon': 'ICON_FIRMWARE'}},
        {'icon': 'ICON_INFO', 'label': 'Current Version', 'flow': ViewCurrentFirmwareFlow, 'statusbar': {}},
    ]


def microsd_menu():
    from flows import FormatMicroSDFlow, ListFilesFlow, ExportSummaryFlow

    return [
        {'icon': 'ICON_MICROSD', 'label': 'Format Card', 'flow': FormatMicroSDFlow},
        {'icon': 'ICON_FILE', 'label': 'List Files', 'flow': ListFilesFlow},
        {'icon': 'ICON_INFO', 'label': 'Export Summary', 'flow': ExportSummaryFlow, 'is_visible': has_seed},
    ]


def multisig_item_menu():
    from flows import (RenameMultisigFlow, DeleteMultisigFlow, ViewMultisigDetailsFlow,
                       ExportMultisigQRFlow, ExportMultisigMicrosdFlow)

    return [
        {'icon': 'ICON_TWO_KEYS', 'label': 'View Details', 'flow': ViewMultisigDetailsFlow},
        {'icon': 'ICON_SCAN_QR', 'label': 'Export via QR', 'flow': ExportMultisigQRFlow,
         'statusbar': {'title': 'EXPORT'}},
        {'icon': 'ICON_MICROSD', 'label': 'Export via microSD', 'flow': ExportMultisigMicrosdFlow,
         'statusbar': {'title': 'EXPORT'}},
        {'icon': 'ICON_SIGN', 'label': 'Rename', 'flow': RenameMultisigFlow, 'exit_on_success': True},
        {'icon': 'ICON_CANCEL', 'label': 'Delete', 'flow': DeleteMultisigFlow, 'exit_on_success': True},
    ]


def unverified_multisig_item_menu():
    from flows import ReviewMultisigWalletFlow, DeleteMultisigFlow

    return [
        {'icon': 'ICON_TWO_KEYS', 'label': 'Check Wallet', 'flow': ReviewMultisigWalletFlow, 'exit_on_success': True},
        {'icon': 'ICON_CANCEL', 'label': 'Delete', 'flow': DeleteMultisigFlow, 'exit_on_success': True},
    ]


def multisig_menu():
    from multisig_wallet import MultisigWallet
    from pages import MultisigPolicySettingPage, ErrorPage
    from flows import ImportMultisigWalletFromMicroSDFlow, ImportMultisigWalletFromQRFlow
    from registration_mac import VERIFIED
    from utils import escape_text
    from common import settings

    xfp = settings.get('xfp')
    # Also the wallets held back or refused by their MAC, to check or delete them.
    multisigs = [(ms, state) for ms, state in MultisigWallet.list_states() if xfp in ms.xfp_paths]

    if len(multisigs) == 0:
        items = [{'icon': 'ICON_TWO_KEYS', 'label': '(None setup yet)', 'page': ErrorPage,
                  'args': {'text': "You haven't imported any multisig wallets yet."}}]
    else:
        items = []
        for ms, state in multisigs:
            nice_name = '%d/%d: %s' % (ms.M, ms.N, escape_text(ms.name))
            items.append({
                'icon': 'ICON_TWO_KEYS',
                'label': nice_name,
                'submenu': multisig_item_menu if state == VERIFIED else unverified_multisig_item_menu,
                # Adding this below causes the header to stick around after it shoudl be gone
                # Probably need MenuFlow() to pop it off after
                # 'args': {'card_header': {'title': nice_name}, 'context': ms.storage_idx}
                'args': {'context': ms.storage_idx}
            })

    items.append({'icon': 'ICON_SCAN_QR', 'label': 'Import from QR', 'flow': ImportMultisigWalletFromQRFlow,
                 'statusbar': {'title': 'IMPORT'}})
    items.append({'icon': 'ICON_MICROSD', 'label': 'Import from microSD',
                  'flow': ImportMultisigWalletFromMicroSDFlow, 'statusbar': {'title': 'IMPORT'}})
    items.append({'icon': 'ICON_SETTINGS', 'label': 'Multisig Policy', 'page': MultisigPolicySettingPage})

    return items


def wallet_policy_item_menu():
    from flows.wallet_policy_flow import (
        DeleteWalletPolicyFlow, ExportWalletPolicyMicroSDFlow,
        ExportWalletPolicyQRFlow, NameWalletPolicyKeysFlow, RenameWalletPolicyFlow,
        VerifyWalletPolicyAddressFlow, ViewWalletPolicyFlow)

    return [
        {'icon': 'ICON_TWO_KEYS', 'label': 'View Details', 'flow': ViewWalletPolicyFlow},
        {'icon': 'ICON_SCAN_QR', 'label': 'Export via QR', 'flow': ExportWalletPolicyQRFlow,
         'statusbar': {'title': 'EXPORT'}},
        {'icon': 'ICON_MICROSD', 'label': 'Export via microSD',
         'flow': ExportWalletPolicyMicroSDFlow, 'statusbar': {'title': 'EXPORT'}},
        {'icon': 'ICON_SCAN_QR', 'label': 'Verify Address',
         'flow': VerifyWalletPolicyAddressFlow, 'statusbar': {'title': 'VERIFY'}},
        {'icon': 'ICON_SIGN', 'label': 'Rename Policy', 'flow': RenameWalletPolicyFlow,
         'exit_on_success': True},
        {'icon': 'ICON_TWO_KEYS', 'label': 'Name Signers',
         'flow': NameWalletPolicyKeysFlow, 'exit_on_success': True},
        {'icon': 'ICON_CANCEL', 'label': 'Delete', 'flow': DeleteWalletPolicyFlow,
         'exit_on_success': True},
    ]


def unverified_wallet_policy_item_menu():
    from flows.wallet_policy_flow import DeleteWalletPolicyFlow, ReviewWalletPolicyFlow

    return [
        {'icon': 'ICON_TWO_KEYS', 'label': 'Check Wallet', 'flow': ReviewWalletPolicyFlow, 'exit_on_success': True},
        {'icon': 'ICON_CANCEL', 'label': 'Delete', 'flow': DeleteWalletPolicyFlow, 'exit_on_success': True},
    ]


def wallet_policy_menu():
    from common import settings
    from flows.wallet_policy_flow import (ImportWalletPolicyFromMicroSDFlow,
                                          ImportWalletPolicyFromQRFlow)
    from pages import ErrorPage
    from registration_mac import VERIFIED
    from utils import escape_text, xfp2str
    from wallet_policy import WalletPolicyRegistry

    fingerprint = xfp2str(settings.get('xfp')).lower()
    # Also the policies held back or refused by their MAC, to check or delete them.
    policies = WalletPolicyRegistry(settings).list_states(fingerprint)
    if policies:
        items = []
        for policy, state in policies:
            items.append({
                'icon': 'ICON_TWO_KEYS',
                'label': escape_text(policy.name),
                'submenu': wallet_policy_item_menu if state == VERIFIED else unverified_wallet_policy_item_menu,
                'args': {'context': policy.registration_id},
            })
    else:
        items = [{
            'icon': 'ICON_TWO_KEYS',
            'label': '(None registered)',
            'page': ErrorPage,
            'args': {'text': "You haven't registered any wallet policies yet."},
        }]
    items.append({
        'icon': 'ICON_SCAN_QR', 'label': 'Import from QR',
        'flow': ImportWalletPolicyFromQRFlow, 'statusbar': {'title': 'IMPORT'},
    })
    items.append({
        'icon': 'ICON_MICROSD', 'label': 'Import from microSD',
        'flow': ImportWalletPolicyFromMicroSDFlow, 'statusbar': {'title': 'IMPORT'},
    })
    return items


def developer_pubkey_menu():
    from utils import has_dev_pubkey
    from flows import InstallDevPubkeyFlow, ViewDevPubkeyFlow, RemoveDevPubkeyFlow

    return [
        {'icon': 'ICON_ONE_KEY', 'label': 'Install PubKey', 'flow': InstallDevPubkeyFlow,
         'is_visible': lambda: not has_dev_pubkey()},
        {'icon': 'ICON_ONE_KEY', 'label': 'View PubKey', 'flow': ViewDevPubkeyFlow,
         'is_visible': has_dev_pubkey},
        {'icon': 'ICON_CANCEL', 'label': 'Remove PubKey', 'flow': RemoveDevPubkeyFlow,
         'is_visible': has_dev_pubkey}
    ]


def backup_privacy_menu():
    from common import settings

    # export.py applies it when a backup is made.
    return [
        {'icon': 'ICON_BACKUP',
         'label': 'Exclude',
         'action': lambda item, context: settings.set('backup_privacy', not settings.get('backup_privacy', False)),
         'is_toggle': True,
         'value': lambda context: settings.get('backup_privacy', False)},
    ]


def advanced_menu():
    from flows import ViewSeedWordsFlow, ErasePassportFlow, ShowSecurityWordsSettingFlow
    from flows import ClearUTXOCacheFlow, LoadTransactionFlow
    from pages import SettingPage

    return [
        {'icon': 'ICON_SETTINGS', 'label': 'Security Words', 'flow': ShowSecurityWordsSettingFlow},
        {'icon': 'ICON_LIST', 'label': 'Signing Overview', 'page': SettingPage,
         'args': {'setting_name': 'signing_overview', 'default_value': False,
                  'text': 'Show a summary of each transaction before its details when signing.',
                  'options': [{'label': 'Show', 'value': True}, {'label': "Don't Show", 'value': False}]}},
        {'icon': 'ICON_BACKUP', 'label': 'Backup Privacy', 'submenu': backup_privacy_menu,
         'args': {'text': 'Exclude account and derived key details for passphrase wallets from future backups.\n\n'
                          "These backups won't restore those details."}},
        {'icon': 'ICON_SEED', 'label': 'View Seed Words', 'flow': ViewSeedWordsFlow, 'is_visible': has_seed,
         'statusbar': {'title': 'SEED WORDS', 'icon': 'ICON_SEED'},
         'args': {'qr_button': True}},
        {'icon': 'ICON_ONE_KEY', 'label': 'Developer PubKey', 'submenu': developer_pubkey_menu,
         'statusbar': {'title': 'DEV. PUBKEY'}},
        {'icon': 'ICON_MICROSD', 'label': 'microSD', 'submenu': microsd_menu},
        {'icon': 'ICON_FILE', 'label': 'Load Transaction', 'flow': LoadTransactionFlow},
        {'icon': 'ICON_ERASE', 'label': 'Clear Saved Input Amounts', 'flow': ClearUTXOCacheFlow,
         'statusbar': {'title': 'SAVED AMOUNTS', 'icon': 'ICON_ERASE'}},
        {'icon': 'ICON_ERASE', 'label': 'Erase Passport', 'flow': ErasePassportFlow,
         'is_visible': lambda: not has_temporary_seed()},
    ]


def developer_menu():
    import passport

    if passport.IS_DEV:
        from flows import (
            ScvFlow,
            LoginFlow,
            NewSeedFlow,
            SetInitialPINFlow,
        )
        from developer import (
            DeleteDerivedKeysFlow,
            DeveloperFunctionsFlow,
            FCCTestFlow,
            SpinDelayFlow,
        )
        from pages import StatusPage, ShowQRPage
        from data_codecs.qr_type import QRType
        from foundation import ur

        return [
            {'icon': 'ICON_ERASE', 'label': 'Factory Reset',
                'flow': DeveloperFunctionsFlow, 'args': {'fn_name': 'factory_reset'}},
            {'icon': 'ICON_RETRY', 'label': 'Spin!!!', 'flow': SpinDelayFlow, 'args': {'delay_ms': 10000}},
            {'icon': 'ICON_SETTINGS', 'label': 'Dump Settings',
                'flow': DeveloperFunctionsFlow, 'args': {'fn_name': 'dump_settings'}},
            {'icon': 'ICON_SCAN_QR', 'label': 'Show Setup QR', 'page': StatusPage, 'args': {
                'text': 'Scan the QR code above with Envoy.', 'icon': lv.LARGE_ICON_SETUP_QR}, 'card_header': {}},
            {'icon': 'ICON_SCAN_QR', 'label': 'Show Test UR', 'page': ShowQRPage, 'args': {
                'qr_type': QRType.UR2, 'qr_data': ur.new_bytes('test data' * 10)}},
            {'icon': 'ICON_SHIELD', 'label': 'Supply Chain', 'flow': ScvFlow},
            {'icon': 'ICON_ONE_KEY', 'label': 'Login', 'flow': LoginFlow},
            {'icon': 'ICON_SEED', 'label': 'New Seed', 'flow': NewSeedFlow, 'args': {'refresh_cards_when_done': True}},
            {'icon': 'ICON_ONE_KEY', 'label': 'Set PIN', 'flow': SetInitialPINFlow},
            {'icon': 'ICON_ERASE', 'label': 'Erase Child Keys', 'flow': DeleteDerivedKeysFlow},
            {'icon': 'ICON_SETTINGS', 'label': 'FCC Test', 'flow': FCCTestFlow},
            # {'icon': 'ICON_SETTINGS', 'label': 'I\'m Busy!', 'page': LongTextPage,
            #     'args': {'show_busy': True, 'message': 'Signing Transaction...'}},
            # {'icon': 'ICON_CHANGE_PIN', 'label': 'Enter PIN', 'page': PINEntryPage,
            #  'args': {'title': 'Enter Initial PIN'}},
            # {'icon': 'ICON_FOLDER', 'label': 'Rename Account', 'page': TextInputPage,
            #     'args': {'card_header': {'title': 'Rename Account', 'icon': 'ICON_ABOUT', 'right_text': '!!',
            #              'bg_color': RED, 'fg_color': FD_BLUE}}},
            # {'icon': 'ICON_SEED', 'label': 'Enter Seed', 'page': PredictiveTextInputPage},
            # {'icon': 'ICON_CHANGE_PIN', 'label': 'Enter Backup Code', 'page': BackupCodePage},
        ]
    else:
        return []


def extensions_menu():
    from extensions.extensions import supported_extensions_menu
    return supported_extensions_menu


def settings_menu():
    from utils import is_logged_in, is_dev_build

    return [
        {'icon': 'ICON_DEVICE', 'label': 'Device', 'submenu': device_menu},
        {'icon': 'ICON_BACKUP', 'label': 'Backup', 'submenu': backup_menu, 'is_visible': is_logged_in},
        {'icon': 'ICON_FIRMWARE', 'label': 'Firmware', 'submenu': update_menu},
        {'icon': 'ICON_BITCOIN', 'label': 'Bitcoin', 'submenu': bitcoin_menu, 'is_visible': is_logged_in},
        {'icon': 'ICON_ADVANCED', 'label': 'Advanced', 'submenu': advanced_menu, 'is_visible': is_logged_in},
        {'icon': 'ICON_EXTENSIONS', 'label': 'Extensions', 'submenu': extensions_menu},
        {'icon': 'ICON_ADVANCED', 'label': 'Developer', 'submenu': developer_menu, 'is_visible': is_dev_build}
    ]
