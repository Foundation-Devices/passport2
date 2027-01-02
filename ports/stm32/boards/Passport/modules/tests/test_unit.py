# SPDX-FileCopyrightText: © 2021 Foundation Devices, Inc. <hello@foundation.xyz>
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Run unit tests in the Unix MP build.

import pytest
from fixtures.simulator import *


@pytest.fixture
def test(exec_file):
    def doit(file, **values):
        return exec_file('unit/' + file, values)

    return doit


@pytest.mark.both_screens
def test_screen(exec_file, request):
    # The simulator keeps the screen it was last built for until `just simulator/clean`.
    screen = exec_file('unit/screen.py').decode()
    assert screen == request.config.getoption('screen')


def test_error_codes(test):
    assert test('error_codes.py') == b'OK'


def test_ecdsa_bindings(test):
    assert test('ecdsa_bindings.py') == b'OK'


def test_bitcoin_core_export(test):
    assert test('bitcoin_core_export.py') == b'OK'


def test_ext_settings(test):
    assert test('ext_settings.py') == b'OK'


def test_ext_settings_load(test):
    assert test('ext_settings_load.py') == b'OK'


def test_flash_cache_key(test):
    assert test('flash_cache_key.py') == b'OK'


def test_erase_saved_amounts(test):
    assert test('erase_saved_amounts.py') == b'OK'


def test_spi_flash(test):
    assert test('spi_flash.py') == b'OK'


def test_simulator_hardware(test):
    assert test('simulator_hardware.py') == b'OK'


def test_backup_verification(test):
    assert test('backup_verification.py') == b'OK'


def test_verify_backup_fragmented_heap(test):
    assert test('verify_backup_fragmented_heap.py') == b'OK'


def test_backup_picker_path(test):
    assert test('backup_picker_path.py') == b'OK'


def test_backup_password_entry(test):
    assert test('backup_password_entry.py') == b'OK'


def test_predictive_text_letters(test):
    assert test('predictive_text_letters.py') == b'OK'


def test_pin_entry_brick_warning(test):
    assert test('pin_entry_brick_warning.py') == b'OK'


def test_verify_pin_attempts_read(test):
    assert test('verify_pin_attempts_read.py') == b'OK'


def test_passphrase_length(test):
    assert test('passphrase_length.py') == b'OK'


def test_saved_passphrases_flow(test):
    assert test('saved_passphrases_flow.py') == b'OK'


def test_t9_space(test):
    assert test('t9_space.py') == b'OK'


# One key at a time, then keys faster than the field scrolls. Each speed is its own
# command, since the simulator fixture gives a command 5 seconds.
@pytest.mark.parametrize('gap', (500, 50, 150))
def test_text_input_delete(test, gap):
    assert test('text_input_delete.py', GAP=gap) == b'OK'


def test_text_input_capitalize(test):
    assert test('text_input_capitalize.py') == b'OK'


def test_crypto_api_surface(test):
    assert test('crypto_api_surface.py') == b'OK'


def test_firmware_pubkey(test):
    assert test('firmware_pubkey.py') == b'OK'


def test_psbt_sighash(test):
    assert test('psbt_sighash.py') == b'OK'


def test_bip39_prefix_matching(test):
    assert test('bip39_prefix_matching.py') == b'OK'


def test_seed_word_repeats(test):
    assert test('seed_word_repeats.py') == b'OK'


def test_restore_seed_repeat_warning(test):
    assert test('restore_seed_repeat_warning.py') == b'OK'


def test_seed_setup_wipes(test):
    assert test('seed_setup_wipes.py') == b'OK'


def test_stash_decode_wipes(test):
    assert test('stash_decode_wipes.py') == b'OK'


def test_hdnode_blank(test):
    assert test('hdnode_blank.py') == b'OK'


def test_bip32_public_keys(test):
    assert test('bip32_public_keys.py') == b'OK'


def test_psbt_unsigned_txn(test):
    assert test('psbt_unsigned_txn.py') == b'OK'


def test_ur_derived_key(test):
    assert test('ur_derived_key.py') == b'OK'


def test_ur_view_lifetime(test):
    assert test('ur_view_lifetime.py') == b'OK'


def test_ur_message_limit(test):
    assert test('ur_message_limit.py') == b'OK'


def test_ur_foreign_frame(test):
    assert test('ur_foreign_frame.py') == b'OK'


def test_multisig_qr_import(test):
    assert test('multisig_qr_import.py') == b'OK'


def test_binding_argument_checks(test):
    assert test('binding_argument_checks.py') == b'OK'


def test_psbt_multisig_approval(test):
    assert test('psbt_multisig_approval.py') == b'OK'


def test_one_of_n_warning(test):
    assert test('one_of_n_warning.py') == b'OK'


def test_seedqr_codec(test):
    assert test('seedqr_codec.py') == b'OK'


# The all-zero BIP39 vectors and 0x7f, for 12 and 24 words.
@pytest.mark.parametrize('entropy', ('00' * 16, '00' * 32, '7f' * 16, '7f' * 32))
def test_seedqr_scan(test, entropy):
    assert test('seedqr_scan.py', ENTROPY=entropy) == b'OK'


def test_seedqr_zoom(test):
    assert test('seedqr_zoom.py') == b'OK'


def test_animated_qr_size(test):
    assert test('animated_qr_size.py') == b'OK'


def test_qr_page_fragmented_heap(test):
    assert test('qr_page_fragmented_heap.py') == b'OK'


def test_seedqr_zoom_page(test):
    assert test('seedqr_zoom_page.py') == b'OK'


@pytest.mark.both_screens
def test_seedqr_zoom_hint(test):
    assert test('seedqr_zoom_hint.py') == b'OK'


def test_multisig_save_task(test):
    assert test('multisig_save_task.py') == b'OK'


def test_settings_full(test):
    assert test('settings_full.py') == b'OK'


def test_wallet_policy_settings_full(test):
    assert test('wallet_policy_settings_full.py') == b'OK'


def test_account_limit(test):
    assert test('account_limit.py') == b'OK'


def test_multisig_candidates(test):
    assert test('multisig_candidates.py') == b'OK'


def test_registration_mac(test):
    assert test('registration_mac.py') == b'OK'


def test_wallet_policies_fragmented_heap(test):
    assert test('wallet_policies_fragmented_heap.py') == b'OK'


def test_registration_review(test):
    assert test('registration_review.py') == b'OK'


def test_registration_reimport(test):
    assert test('registration_reimport.py') == b'OK'


def test_psbt_require_existing(test):
    assert test('psbt_require_existing.py') == b'OK'


def test_ui(test):
    assert test('ui.py') == b'OK'


def test_battery_level_refresh(test):
    assert test('battery_level_refresh.py') == b'OK'


def test_card_header_icons(test):
    assert test('card_header_icons.py') == b'OK'


def test_page_dots(test):
    assert test('page_dots.py') == b'OK'


def test_blockstream(test):
    assert test('blockstream.py') == b'OK'


def test_sign_psbt(test):
    assert test('sign_psbt.py') == b'OK'


def test_sign_psbt_flows(test):
    assert test('sign_psbt_flows.py') == b'OK'


def test_sign_psbt_scan_save(test):
    assert test('sign_psbt_scan_save.py') == b'OK'


def test_load_transaction_flow(test):
    assert test('load_transaction_flow.py') == b'OK'


def test_psbt_copy_fragmented_heap(test):
    assert test('psbt_copy_fragmented_heap.py') == b'OK'


def test_transaction_review(test):
    assert test('transaction_review.py') == b'OK'


@pytest.mark.both_screens
@pytest.mark.parametrize('case', ('model', 'page', 'long-page', 'longest-page', 'flow'))
def test_signing_overview(test, case):
    assert test('signing_overview.py', CASE=case) == b'OK'


@pytest.mark.parametrize('case', ('single-sig', 'multisig', 'policy', 'every-output'))
def test_signing_overview_parity(test, case):
    assert test('signing_overview_parity.py', CASE=case) == b'OK'


def test_recolor_wrap(test):
    assert test('recolor_wrap.py') == b'OK'


def test_policy_details_checksum(test):
    assert test('policy_details_checksum.py') == b'OK'


def test_passphrase_page(test):
    assert test('passphrase_page.py') == b'OK'


def test_escaped_names(test):
    assert test('escaped_names.py') == b'OK'


def test_account_names(test):
    assert test('account_names.py') == b'OK'


@pytest.mark.both_screens
def test_address_layout(test):
    assert test('address_layout.py') == b'OK'


def test_op_return_rendering(test):
    assert test('op_return_rendering.py') == b'OK'


def test_op_return_fragmented_heap(test):
    assert test('op_return_fragmented_heap.py') == b'OK'


def test_op_return_burn_warning(test):
    assert test('op_return_burn_warning.py') == b'OK'


def test_message_display(test):
    assert test('message_display.py') == b'OK'


def test_electrum_message_validation(test):
    assert test('electrum_message_validation.py') == b'OK'


def test_foundation(test):
    assert test('foundation.py') == b'OK'


def test_psbt_amounts(test):
    assert test('psbt_amounts.py') == b'OK'


def test_psbt_unknown_globals(test):
    assert test('psbt_unknown_globals.py') == b'OK'


def test_psbt_versions(test):
    assert test('psbt_versions.py') == b'OK'


def test_psbt_duplicate_keys(test):
    assert test('psbt_duplicate_keys.py') == b'OK'


def test_psbt_input_limit(test):
    assert test('psbt_input_limit.py') == b'OK'


def test_psbt_input_records(test):
    assert test('psbt_input_records.py') == b'OK'


def test_status_page_layout(test):
    assert test('status_page_layout.py') == b'OK'


def test_long_text_page_layout(test):
    assert test('long_text_page_layout.py') == b'OK'


@pytest.mark.both_screens
def test_chooser_page_text(test):
    assert test('chooser_page_text.py') == b'OK'


@pytest.mark.both_screens
def test_chooser_page_margins(test):
    assert test('chooser_page_margins.py') == b'OK'


@pytest.mark.both_screens
def test_chooser_page_scroll(test):
    assert test('chooser_page_scroll.py') == b'OK'


def test_scrollbar_fade(test):
    assert test('scrollbar_fade.py') == b'OK'


@pytest.mark.both_screens
def test_review_page_card_header(test):
    assert test('review_page_card_header.py') == b'OK'


@pytest.mark.both_screens
def test_review_page_too_long(test):
    assert test('review_page_too_long.py') == b'OK'


def test_scroll_arrow(test):
    assert test('scroll_arrow.py') == b'OK'


def test_t9_delete(test):
    assert test('t9_delete.py') == b'OK'


@pytest.mark.both_screens
def test_symbol_picker(test):
    assert test('symbol_picker.py') == b'OK'


def test_text_input_full(test):
    assert test('text_input_full.py') == b'OK'


def test_text_input_hold(test):
    assert test('text_input_hold.py') == b'OK'


def test_lvgl_redraw_heap(test):
    assert test('lvgl_redraw_heap.py') == b'OK'


def test_fatal_error_fragmented_heap(test):
    assert test('fatal_error_fragmented_heap.py') == b'OK'


def test_select_keys(test):
    assert test('select_keys.py') == b'OK'


def test_psbt_finalize_progress(test):
    assert test('psbt_finalize_progress.py') == b'OK'


def test_psbt_given_signatures(test):
    assert test('psbt_given_signatures.py') == b'OK'


# One command per case: the simulator fixture gives a command 5 seconds.
@pytest.mark.parametrize('case', ('p2wpkh', 'p2pkh', 'p2sh-p2wpkh', 'p2tr', 'signed', 'no-derivation',
                                  'changed-xfp', 'changed-xfp-only', 'multisig-signed', 'rescan-p2wpkh',
                                  'first-p2tr', 'rescan-p2tr', 'multisig-first', 'multisig-rescan'))
def test_psbt_other_wallet_single_key(test, case):
    assert test('psbt_other_wallet_single_key.py', CASE=case) == b'OK'


@pytest.mark.parametrize('case', ('registered', 'far-change', 'not-registered'))
def test_psbt_signed_change(test, case):
    assert test('psbt_signed_change.py', CASE=case) == b'OK'


def test_psbt_other_wallet_taproot_input(test):
    assert test('psbt_other_wallet_taproot_input.py') == b'OK'


def test_psbt_other_wallet_sighash(test):
    assert test('psbt_other_wallet_sighash.py') == b'OK'


def test_psbt_other_wallet_sighash_unsigned(test):
    assert test('psbt_other_wallet_sighash_unsigned.py') == b'OK'


def test_multisig_cosigner_cache(test):
    assert test('multisig_cosigner_cache.py') == b'OK'


def test_multisig_change_suffix(test):
    assert test('multisig_change_suffix.py') == b'OK'


def test_address_chain(test):
    assert test('address_chain.py') == b'OK'


def test_multisig_xpub_validation(test):
    assert test('multisig_xpub_validation.py') == b'OK'


def test_multisig_depth_one_xfp(test):
    assert test('multisig_depth_one_xfp.py') == b'OK'


def test_multisig_network(test):
    assert test('multisig_network.py') == b'OK'


def test_multisig_missing_xfp(test):
    assert test('multisig_missing_xfp.py') == b'OK'


def test_multisig_descriptor_import(test):
    assert test('multisig_descriptor_import.py') == b'OK'


def test_multisig_import_comments(test):
    assert test('multisig_import_comments.py') == b'OK'


def test_multisig_import_names(test):
    assert test('multisig_import_names.py') == b'OK'


def test_multisig_details_fragmented_heap(test):
    assert test('multisig_details_fragmented_heap.py') == b'OK'


def test_casa_pairing(test):
    assert test('casa_pairing.py') == b'OK'


def test_extended_public_key(test):
    assert test('extended_public_key.py') == b'OK'


def test_multisig_backup_records(test):
    assert test('multisig_backup_records.py') == b'OK'


def test_psbt_fee(test):
    assert test('psbt_fee.py') == b'OK'


def test_psbt_input_binding(test):
    assert test('psbt_input_binding.py') == b'OK'


def test_psbt_timelock_warnings(test):
    assert test('psbt_timelock_warnings.py') == b'OK'


def test_psbt_history(test):
    assert test('psbt_history.py') == b'OK'


def test_unchained(test):
    assert test('unchained.py') == b'OK'


def test_restore_backup(test):
    assert test('restore_backup.py') == b'OK'


def test_temporary_seed_from_backup(test):
    assert test('temporary_seed_from_backup.py') == b'OK'


def test_backup_buffers(test):
    assert test('backup_buffers.py') == b'OK'


def test_backup_passphrase_session(test):
    assert test('backup_passphrase_session.py') == b'OK'


def test_passphrase_without_words(test):
    assert test('passphrase_without_words.py') == b'OK'


def test_passphrase_units_network(test):
    assert test('passphrase_units_network.py') == b'OK'


def test_backup_privacy_restore(test):
    assert test('backup_privacy_restore.py') == b'OK'


@pytest.mark.both_screens
def test_backup_privacy_page(test):
    assert test('backup_privacy_page.py') == b'OK'


def test_bip322(test):
    assert test('bip322.py') == b'OK'


def test_bip322_request(test):
    assert test('bip322_request.py') == b'OK'


def test_psbt_change_validation(test):
    assert test('psbt_change_validation.py') == b'OK'


def test_single_line_message(test):
    assert test('single_line_message.py') == b'OK'


def test_microsd_message_length(test):
    assert test('microsd_message_length.py') == b'OK'


def test_scv_challenge(test):
    assert test('scv_challenge.py') == b'OK'


def test_onboarding_saved_progress(test):
    assert test('onboarding_saved_progress.py') == b'OK'


def test_multisig_distinct_cosigners(test):
    assert test('multisig_distinct_cosigners.py') == b'OK'


def test_xpub_on_curve(test):
    assert test('xpub_on_curve.py') == b'OK'


def test_camera_capture_redraw(test):
    assert test('camera_capture_redraw.py') == b'OK'


def test_file_picker_layout(test):
    assert test('file_picker_layout.py') == b'OK'


def test_seed_stretch_progress(test):
    assert test('seed_stretch_progress.py') == b'OK'


def test_insert_microsd_page(test):
    assert test('insert_microsd_page.py') == b'OK'


def test_file_picker_card_change(test):
    assert test('file_picker_card_change.py') == b'OK'


def test_keypad_key_colors(test):
    assert test('keypad_key_colors.py') == b'OK'


@pytest.mark.both_screens
def test_keypad_layout(test):
    assert test('keypad_layout.py') == b'OK'


def test_progress_page_full(test):
    assert test('progress_page_full.py') == b'OK'


def test_spinner_task_errors(test):
    assert test('spinner_task_errors.py') == b'OK'


def test_hidden_keys_per_wallet(test):
    assert test('hidden_keys_per_wallet.py') == b'OK'


def test_derived_key_fingerprint(test):
    assert test('derived_key_fingerprint.py') == b'OK'
