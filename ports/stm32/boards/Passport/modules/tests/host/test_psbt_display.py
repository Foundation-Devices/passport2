# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

import os
import sys

import pytest


MODULES = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
if MODULES not in sys.path:
    sys.path.insert(0, MODULES)

from psbt_display import (  # noqa: E402
    TOO_LARGE, format_psbt_error, format_signed_psbt_message, format_utc_time, timelock_warnings)

CHECK_FAILED = ("Passport couldn't check this transaction, so it's not safe to sign. "
                'Create a new one in your software wallet and try again.')


@pytest.mark.parametrize('technical, friendly', [
    ('Missing redeem/witness script for output #1',
     'This transaction is missing details Passport needs to check your change. '
     'Export it again from your software wallet.'),
    ('Missing redeem/witness script for input #0',
     'This transaction is missing details Passport needs to check the coins being spent. '
     'Export it again from your software wallet.'),
    ('Need witness script for input #0',
     'This transaction is missing details Passport needs to check the coins being spent. '
     'Export it again from your software wallet.'),
    ('Unknown registered wallet policy for input #0',
     "This transaction uses a wallet policy that isn't on Passport yet. "
     'Export the policy from your software wallet, import it on Passport, then try again.'),
    ('Taproot script-path signing is not supported without a registered wallet policy',
     "This transaction uses a wallet policy that isn't on Passport yet. "
     'Export the policy from your software wallet, import it on Passport, then try again.'),
    ('Unknown multisig wallet',
     "This transaction uses a multisig wallet that isn't on Passport yet. "
     'Export the wallet from your software wallet, import it on Passport, then try again.'),
    # Under Require Existing.
    ('XPUBs in PSBT do not match any existing wallet as required by multisig policy',
     "This transaction uses a multisig wallet that isn't on Passport yet. "
     'Export the wallet from your software wallet, import it on Passport, then try again.'),
    ('My XFP not involved',
     "This transaction lists a multisig wallet that doesn't include this Passport. "
     "Check your software wallet's setup, then export the transaction again."),
    ("Input #1 is on another network: key path m/84'/0'/0'/0/3 is not for Testnet.",
     'This transaction is for a different network from the one Passport is set to. '
     'Check the network in Settings > Bitcoin > Network, then try again.'),
    ("Output #2 is on another network: key path m/84'/1'/0'/1/3 is not for Mainnet.",
     'This transaction is for a different network from the one Passport is set to. '
     'Check the network in Settings > Bitcoin > Network, then try again.'),
    ("('Unknown payment script', \"b'ja'\")",
     "This transaction has an output that Passport can't show, so it can't be signed."),
    ('Wallet policy change output does not match: script mismatch',
     "The change in this transaction doesn't go back to your wallet. Don't sign it. "
     "Check your software wallet's setup, then create the transaction again."),
    ('Input #0: PSBT scripts and derivations do not match the registered policy',
     "This transaction doesn't match the wallet policy or key on this Passport. Don't sign it. "
     'Make sure the policy is the same in your software wallet and on Passport, then create the transaction again.'),
    ('Cannot mix registered wallet policy and single-sig inputs',
     'This transaction spends coins from more than one wallet. '
     'Create a new transaction that spends from one wallet only, then try again.'),
    ('Cannot mix multisig and single-sig inputs',
     'This transaction spends coins from more than one wallet. '
     'Create a new transaction that spends from one wallet only, then try again.'),
    ('Invalid PSBT: bad magic',
     "Passport couldn't read this transaction. Create a new one in your software wallet and try again."),
    ('Transaction is already fully signed.',
     'This transaction is already fully signed. Check its status in your software wallet.'),
    # Anything else, signing's own message included.
    ('Duplicate input #1', CHECK_FAILED),
    ('Invalid PSBT.', CHECK_FAILED),
])
def test_a_check_failure_explains_itself_and_keeps_the_message_as_details(technical, friendly):
    assert format_psbt_error(technical) == (friendly, technical)


@pytest.mark.parametrize('message', [
    'This multisig wallet needs your approval. Open the wallet and select Check Wallet, then try again.',
    "This multisig wallet can't be verified. Delete it and import it again from your coordinator.",
    'This multisig wallet is saved for Mainnet. Passport is set to Testnet.\n\n'
    'Check the network in Settings > Bitcoin > Network.',
    'This multisig wallet is saved for Testnet. Passport is set to Mainnet.\n\n'
    'Check the network in Settings > Bitcoin > Network.',
], ids=['held', 'refused', 'saved for Mainnet', 'saved for Testnet'])
def test_a_held_back_or_refused_multisig_wallet_only_says_what_to_do(message):
    assert format_psbt_error(message) == (message, None)


def test_running_out_of_memory_suggests_a_restart_with_the_memory_error_as_details():
    assert TOO_LARGE == ('Passport ran out of memory. Restart Passport and try again. '
                         "If that doesn't help, spend fewer coins using coin control "
                         "or use a shorter OP_RETURN message.")
    assert format_psbt_error('Transaction is too complex: memory allocation failed, allocating 4096 bytes') == (
        TOO_LARGE, 'memory allocation failed, allocating 4096 bytes')
    # Signing names no memory error.
    assert format_psbt_error('Transaction is too complex.') == (TOO_LARGE, None)


def test_a_partly_signed_psbt_goes_back_to_the_software_wallet_for_more_signatures():
    assert format_signed_psbt_message('/sd/transactions/payment-part.psbt') == (
        'Signed file\n'
        '/sd/transactions/payment-part.psbt\n'
        '\n'
        'Next step\n'
        'Open this file in your software wallet to add any remaining signatures and send the transaction.')


def test_a_complete_psbt_names_the_ready_to_send_copy_and_its_transaction_id():
    assert format_signed_psbt_message('/sd/transactions/payment-signed.psbt',
                                      '/sd/transactions/payment-final.txn', 'abc123') == (
        'Signed file\n'
        '/sd/transactions/payment-signed.psbt\n'
        '\n'
        'Next step\n'
        'Open this file in your software wallet to send the transaction.\n'
        '\n'
        'Passport also saved a ready-to-send copy:\n'
        '/sd/transactions/payment-final.txn\n'
        '\n'
        'Transaction ID\n'
        'abc123')


# Sequences a normal wallet sets: final, final with locktime, and RBF.
FINAL = 0xffffffff
LOCKTIME_ENABLED = 0xfffffffe
RBF = 0xfffffffd
# A relative lock of 144 blocks, and of 169 units of 512 seconds (about a day).
BLOCKS_144 = 144
ABOUT_A_DAY = (1 << 22) | 169
DISABLED_LOCK = (1 << 31) | 144


def test_normal_wallet_timelocks_are_not_flagged():
    # Anti-fee-sniping sets the current block height, which Passport can't tell from a future one.
    assert timelock_warnings(2, 925000, [RBF, RBF]) == []
    assert timelock_warnings(2, 0, [FINAL, LOCKTIME_ENABLED, RBF]) == []
    assert timelock_warnings(1, 0, [0]) == []


def test_lock_to_a_date_is_flagged_with_the_date():
    warnings = timelock_warnings(2, 1798761600, [FINAL, RBF])
    assert warnings == [('Timelock', "This transaction can't be confirmed until after 2027-01-01 00:00 UTC.")]


def test_lock_to_a_date_is_ignored_when_every_input_is_final():
    assert timelock_warnings(2, 1798761600, [FINAL, FINAL]) == []


def test_relative_locks_are_listed_per_input():
    warnings = timelock_warnings(2, 0, [RBF, BLOCKS_144, ABOUT_A_DAY, 1])
    assert len(warnings) == 1
    title, text = warnings[0]
    assert title == 'Relative Timelock'
    assert text.endswith('\n\nInput 2: 144 blocks\nInput 3: about 1 day\nInput 4: 1 block')
    assert 'Input 1' not in text


def test_relative_locks_need_version_2_and_a_non_zero_value():
    assert timelock_warnings(1, 0, [BLOCKS_144, ABOUT_A_DAY]) == []
    assert timelock_warnings(2, 0, [0, 1 << 22, DISABLED_LOCK]) == []


def test_both_kinds_of_lock_are_flagged_together():
    titles = [title for title, _ in timelock_warnings(2, 1798761600, [BLOCKS_144])]
    assert titles == ['Timelock', 'Relative Timelock']


def test_utc_time_matches_the_standard_library():
    import datetime
    for timestamp in (500000000, 951782400, 951868799, 1798761600, 4102444800, 4107542400, 0xffffffff):
        expected = datetime.datetime.fromtimestamp(timestamp, datetime.timezone.utc).strftime('%Y-%m-%d %H:%M')
        assert format_utc_time(timestamp) == expected
