# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

import ast
import builtins
import inspect
import os
import re
import sys
import types

import pytest


MODULES = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
if MODULES not in sys.path:
    sys.path.insert(0, MODULES)

if not hasattr(builtins, 'const'):
    builtins.const = lambda value: value
sys.modules.setdefault('public_constants', types.SimpleNamespace(
    AF_P2SH=8, AF_P2WSH=14, AF_P2WSH_P2SH=26))

from descriptor import append_checksum  # noqa: E402
import policy_display  # noqa: E402
from policy_display import compatible_path_indexes, describe_timelock  # noqa: E402
from wallet_policy import MiniscriptPolicy  # noqa: E402


XPUB = ('xpub6Br37sWxruYfT8ASpCjVHKGwgdnYFEn98DwiN76i2oyY6fgH1LAPmmDcF46x'
        'jxJr22gw4jmVjTE2E3URMnRPEPYyo1zoPSUba563ESMXCeb')


def without_recolor(text):
    """Remove LVGL recolor delimiters while preserving escaped hashes."""
    output = []
    position = 0
    colored = False
    while position < len(text):
        if not colored:
            marker = re.match(r'#[0-9a-fA-F]{6} ', text[position:])
            if marker:
                position += len(marker.group(0))
                colored = True
                continue
        elif text[position] == '#':
            if position + 1 < len(text) and text[position + 1] == '#':
                output.append('##')
                position += 2
                continue
            position += 1
            colored = False
            continue
        output.append(text[position])
        position += 1
    return ''.join(output)


def plain_review_pages(policy):
    return tuple(without_recolor(page) for page in policy.format_review_pages())


def key_info(index, purpose=48):
    fingerprint = '{:08x}'.format(0x6738736c + index)
    suffix = '123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz'[index]
    return "[{}/{}'/0'/0'/2']{}{}".format(
        fingerprint, purpose, XPUB[:-1], suffix)


def test_liana_inheritance_is_explained_as_two_alternative_spend_paths():
    policy = MiniscriptPolicy(
        'Liana Test', 'TBTC',
        'wsh(or_d(pk(@0/**),and_v(v:pkh(@1/**),older(52596))))',
        (key_info(0), key_info(1)), (0,))

    pages = plain_review_pages(policy)
    review = '\n'.join(pages)
    assert 'Simple inheritance' in pages[0]
    assert '2 ways to spend' in pages[0]
    assert pages[0].startswith('Policy Name\nLiana Test\n\nSimple inheritance')
    assert 'Script Type\nNative SegWit (P2WSH)' in pages[0]
    assert 'Spend with Passport' in review
    assert 'Passport can authorize spending by itself' in review
    assert 'No recovery delay is required' in review
    assert '6738 736C' in review
    assert 'Spend with the recovery key' in review
    assert ('Recovery key can spend by itself\nabout 1 year\n'
            'after each coin confirms' in review)
    assert 'Passport can still spend by itself after the recovery key becomes available' in review
    assert '52,596 blocks' in review
    assert '6738 736D' in review
    assert 'How the recovery delay works' in review
    assert 'matches the seed currently loaded on Passport' in review
    assert 'restarts its timer' in review
    assert pages[-1].startswith('Back up this policy')
    assert 'Your seed recovers this Passport key, not the policy' in pages[-1]
    assert pages[-1].endswith('Keep a separate copy.')
    assert ('Recovery 6738 736D\ncan spend by itself about 1 year after each coin confirms'
            in policy.format_confirmation())


def test_review_highlights_only_short_verification_fields():
    policy = MiniscriptPolicy(
        'Liana Test', 'TBTC',
        'wsh(or_d(pk(@0/**),and_v(v:pkh(@1/**),older(52596))))',
        (key_info(0), key_info(1)), (0,))

    pages = policy.format_review_pages()
    overview, primary, recovery, timing = pages[:4]
    backup = pages[-1]

    assert overview.startswith('#00bdcd Policy Name#\nLiana Test')
    assert '#00bdcd Script Type#\nNative SegWit (P2WSH)' in overview
    assert '#00bdcd 2# ways to spend' in overview
    assert '#00bdcd Simple inheritance#' not in overview
    assert '#00bdcd Bitcoin Testnet#' not in overview
    assert '#00bdcd Native SegWit (P2WSH)#' not in overview

    assert '#00bdcd ' not in primary
    assert '#00bdcd about 1 year#' in recovery
    assert '#00bdcd Exact delay#\n52,596 blocks' in recovery
    assert '#00bdcd 52,596 blocks#' not in recovery
    assert '#00bdcd ' not in timing
    assert '#00bdcd ' not in backup

    review = '\n'.join(pages)
    assert '#00bdcd Passport can authorize spending by itself.#' not in review
    assert '#00bdcd Your seed recovers this Passport key, not the policy.#' not in review


def test_local_signer_name_is_used_and_escaped_without_changing_policy_semantics():
    policy = MiniscriptPolicy(
        'Liana Test', 'TBTC',
        'wsh(or_d(pk(@0/**),and_v(v:pkh(@1/**),older(52596))))',
        (key_info(0), key_info(1)), (0,), ('', 'Family ## Vault'))

    review = '\n'.join(plain_review_pages(policy))
    assert 'Family #### Vault can spend by itself' in review
    assert '6738 736D' in review


def test_simple_policy_signing_review_states_exact_passport_authority():
    policy = MiniscriptPolicy(
        'Liana Test', 'TBTC',
        'wsh(or_d(pk(@0/**),and_v(v:pkh(@1/**),older(52596))))',
        (key_info(0), key_info(1)), (0,), ('', 'Recovery key'))
    signing = '\n'.join(policy.format_signing_pages())
    assert 'Signing path' in signing
    assert 'Wallet\nLiana Test' in signing
    assert 'Passport is authorizing this transaction with its own key' in signing
    assert 'No recovery delay is required' in signing
    assert 'Passport key\n6738 736C' in signing
    assert 'The recovery key is not being used' in signing


def test_signing_review_names_the_paths_without_passport():
    note = 'This wallet can also be spent without this Passport:\n'
    either = MiniscriptPolicy(
        'Either', 'BTC', 'wsh(or_i(pk(@0/**),pk(@1/**)))', (key_info(0), key_info(1)), (0,))
    for compatible in (None, (0, 1)):
        page, = either.format_signing_pages(compatible)
        assert 'This Passport will sign:\nSpend now (1-of-1): required' in page
        assert page.endswith('\n\n' + note + 'Spend now (1-of-1)')

    # Also when this transaction can't use them: their keys can spend its change later.
    recovery = MiniscriptPolicy(
        'Recovery', 'BTC', 'wsh(or_d(pk(@0/**),and_v(v:pkh(@1/**),older(52596))))',
        (key_info(0), key_info(1)), (0,))
    for compatible in (None, (0,), (0, 1)):
        page, = recovery.format_signing_pages(compatible)
        assert page.endswith('\n\n' + note + 'After about 1 year (1-of-1)')
    # With no usable path, the page says only that.
    page, = recovery.format_signing_pages(())
    assert note not in page

    # A path Passport is part of isn't one of them, even if others can complete it.
    shared = MiniscriptPolicy(
        'Shared', 'BTC', 'wsh(multi(1,@0/**,@1/**))', (key_info(0), key_info(1)), (0,))
    assert note not in '\n'.join(shared.format_signing_pages())


def test_canonical_full_descriptor_and_short_check_are_available_for_comparison():
    policy = MiniscriptPolicy(
        'Check', 'BTC', 'wsh(pk(@0/**))', (key_info(0),), (0,))
    expected = append_checksum('wsh(pk({}/**))'.format(key_info(0)))
    assert policy.full_descriptor() == expected
    assert policy.descriptor_check() == expected[-8:].upper()
    details = '\n'.join(policy.format_details())
    # Escaped for the recoloured label, which draws '##' as the checksum's '#'.
    assert expected.replace('#', '##') in details
    assert 'Internal policy ID' in details


def test_threshold_tree_does_not_expand_combinations_and_flags_passport_bypass():
    policy = MiniscriptPolicy(
        'Team Recovery', 'BTC',
        'wsh(or_d(multi(2,@0/**,@1/**,@2/**),'
        'and_v(v:pk(@3/**),older(1008))))',
        tuple(key_info(index) for index in range(4)), (0,))
    review = '\n'.join(plain_review_pages(policy))
    assert 'Custom wallet policy' in review
    assert 'Any 2 of 3 keys must sign' in review
    assert 'This Passport\n6738 736C' in review
    assert 'Key 2\n6738 736D' in review
    assert 'Available after\nabout 1 week' in review
    assert 'Key 4\n6738 736F' in review
    assert 'Recovery key\n6738 736F' not in review
    # The other two primary keys can satisfy the 2-of-3 without Passport.
    assert review.count('This Passport is optional.') == 1
    assert review.count('This Passport is not used.') == 1
    assert 'Spend now (2-of-3)\nOptional' in review
    assert 'After about 1 week (1-of-1)\nNot used' in review


def test_maximum_key_threshold_stays_linear_and_names_every_signer():
    key_count = 15
    template = 'wsh(multi(8,{}))'.format(','.join(
        '@{}/**'.format(index) for index in range(key_count)))
    policy = MiniscriptPolicy(
        'Maximum Signers', 'BTC', template,
        tuple(key_info(index) for index in range(key_count)), (0,))

    pages = plain_review_pages(policy)
    review = '\n'.join(pages)
    assert 'Any 8 of 15 keys must sign' in review
    for index in range(key_count):
        assert '{:04X} {:04X}'.format(
            (0x6738736c + index) >> 16,
            (0x6738736c + index) & 0xffff) in review
    # The review lists each signer once; it never enumerates C(15, 8) paths.
    assert len(review) < 1600
    assert 'This Passport is optional.' in review


def test_threshold_conditions_are_rendered_without_opaque_miniscript():
    policy = MiniscriptPolicy(
        'Condition Threshold', 'BTC',
        'wsh(thresh(2,pk(@0/**),s:pk(@1/**),a:pk(@2/**)))',
        tuple(key_info(index) for index in range(3)), (0,))
    review = '\n'.join(plain_review_pages(policy))
    assert 'Any 2 of 3 keys must sign' in review
    assert 'Advanced condition' not in review


def test_liana_multisig_shows_immediate_path_first_with_compact_key_blocks():
    policy = MiniscriptPolicy(
        'Liana Multisig', 'TBTC',
        'wsh(or_i('
        'and_v(v:thresh(2,pkh(@0/<2;3>/*),a:pkh(@1/<2;3>/*),'
        'a:pkh(@2/<0;1>/*)),older(52596)),'
        'and_v(v:pk(@0/<0;1>/*),pk(@1/<0;1>/*))))',
        tuple(key_info(index) for index in range(3)), (0,),
        ('', 'HOT KEY', 'BACKUP PASSPORT'))

    pages = plain_review_pages(policy)
    immediate = pages[1]
    delayed = pages[2]

    assert immediate.startswith('Spend now')
    assert 'Both keys must sign' in immediate
    assert 'This Passport\n6738 736C' in immediate
    assert 'HOT KEY\n6738 736D' in immediate

    assert delayed.startswith('Delayed spending')
    assert 'Available after\nabout 1 year' in delayed
    assert 'Exact delay\n52,596 blocks' in delayed
    assert 'Any 2 of 3 keys must sign' in delayed
    assert 'BACKUP PASSPORT\n6738 736E' in delayed
    assert 'All of' not in delayed
    assert 'conditions' not in delayed
    assert '- This Passport -' not in delayed
    assert '- HOT KEY -' not in delayed
    assert '- BACKUP PASSPORT -' not in delayed
    assert 'Wait about' not in delayed
    assert 'This path does not require Passport' not in delayed
    assert 'This Passport is optional.' in delayed

    passport_role = pages[3]
    assert passport_role == (
        'This Passport\n\nSpend now (2-of-2)\nMust sign\n\n'
        'After about 1 year (2-of-3)\nOptional')
    # These labels are built without CPython-only str.capitalize(), which is
    # unavailable in Passport's MicroPython runtime.
    tree = ast.parse(inspect.getsource(policy_display))
    assert not any(isinstance(node, ast.Call) and
                   isinstance(node.func, ast.Attribute) and
                   node.func.attr == 'capitalize' for node in ast.walk(tree))

    signing = policy.format_signing_pages()[0]
    assert signing.startswith('Wallet\nLiana Multisig')
    assert ('This Passport will sign:\nSpend now (2-of-2): required\n'
            'After about 1 year (2-of-3): optional') in signing
    assert 'Key: 6738 736C' in signing
    assert 'Your wallet app chooses which valid option completes the transaction.' in signing
    assert 'reviewed paths' not in signing
    assert 'wallet coordinator' not in signing

    # The final sequence used by ordinary RBF transactions disables BIP68, so
    # the 52,596-block recovery branch cannot finalize this transaction.
    immediate_only = compatible_path_indexes(
        policy, tx_version=2, lock_time=0, sequence=0xfffffffd)
    assert immediate_only == (0,)
    selected = policy.format_signing_pages(immediate_only)[0]
    assert 'Spend now (2-of-2)' in selected
    assert 'Both keys must sign' in selected
    assert 'This Passport\n6738 736C' in selected
    assert 'HOT KEY\n6738 736D' in selected
    assert 'After about 1 year' not in selected
    assert 'optional' not in selected

    # A version-2 transaction with a matching height sequence leaves both the
    # immediate and delayed branches available until witness finalization.
    assert compatible_path_indexes(
        policy, tx_version=2, lock_time=0, sequence=52596) == (0, 1)
    assert compatible_path_indexes(
        policy, tx_version=1, lock_time=0, sequence=52596) == (0,)


def test_multisig_path_uses_teal_only_for_short_section_labels():
    policy = MiniscriptPolicy(
        'Liana Multisig', 'TBTC',
        'wsh(or_i('
        'and_v(v:thresh(2,pkh(@0/<2;3>/*),a:pkh(@1/<2;3>/*),'
        'a:pkh(@2/<0;1>/*)),older(52596)),'
        'and_v(v:pk(@0/<0;1>/*),pk(@1/<0;1>/*))))',
        tuple(key_info(index) for index in range(3)), (0,),
        ('', 'HOT KEY', 'BACKUP PASSPORT'))

    pages = policy.format_review_pages()
    immediate = pages[1]
    delayed = pages[2]

    assert immediate.startswith('#00bdcd Spend now#\n\nBoth keys must sign')
    assert '#00bdcd Both keys must sign#' not in immediate
    assert '#00bdcd This Passport#' not in immediate
    assert '#00bdcd 6738 736C#' not in immediate
    assert '#00bdcd HOT KEY#' not in immediate
    assert '#00bdcd 6738 736D#' not in immediate

    assert '#00bdcd Delayed spending#' not in delayed
    assert 'Available after\n#00bdcd about 1 year#' in delayed
    assert '#00bdcd Exact delay#' in delayed
    assert '#00bdcd 52,596 blocks#' not in delayed
    assert '#00bdcd Any 2 of 3 keys must sign#' not in delayed
    assert '#00bdcd BACKUP PASSPORT#' not in delayed
    assert delayed.count('#00bdcd ') == 2


def test_conditional_policy_is_rendered_structurally_without_false_simplification():
    policy = MiniscriptPolicy(
        'Conditional', 'BTC',
        'wsh(andor(pk(@0/**),pk(@1/**),pk(@2/**)))',
        tuple(key_info(index) for index in range(3)), (0,))
    review = '\n'.join(plain_review_pages(policy))
    assert 'Conditional path' in review
    assert '\n  If\n' in review
    assert '\n  Then also\n' in review
    assert '\n  Otherwise\n' in review
    assert 'Review the conditional branches carefully' in review


def test_height_and_time_locks_get_human_and_exact_descriptions():
    short, exact, detail = describe_timelock('older', 52596)
    assert short == 'about 1 year'
    assert exact == '52,596 blocks'
    assert 'each coin confirms' in detail

    short, exact, detail = describe_timelock('older', (1 << 22) | 1182)
    assert short == 'about 1 week'
    assert exact == '605,184 seconds'
    assert 'each coin confirms' in detail

    assert describe_timelock('after', 840000)[:2] == (
        'block 840,000', 'absolute block height')
    assert describe_timelock('after', 1700000000)[:2] == (
        '2023-11-14 UTC', 'Unix timestamp 1,700,000,000')

    assert 'encoded as older(65537)' in describe_timelock('older', 65537)[1]


@pytest.mark.parametrize(('blocks', 'short', 'exact'), (
    (1, 'about 10 minutes', '1 block'),
    (6, 'about 1 hour', '6 blocks'),
    (144, 'about 1 day', '144 blocks'),
    (1008, 'about 1 week', '1,008 blocks'),
    (26298, 'about 6 months', '26,298 blocks'),
    (52596, 'about 1 year', '52,596 blocks'),
    (65535, 'about 1 year 3 months', '65,535 blocks'),
))
def test_relative_block_delays_scale_from_one_block_to_consensus_maximum(
        blocks, short, exact):
    assert describe_timelock('older', blocks)[:2] == (short, exact)


def test_time_based_relative_delay_and_absolute_date_are_unambiguous():
    assert describe_timelock('older', (1 << 22) | 1)[:2] == (
        'about 8 minutes', '512 seconds')
    assert describe_timelock('older', (1 << 22) | 65535)[:2] == (
        'about 1 year 1 month', '33,553,920 seconds')
    assert describe_timelock('after', 1798761600)[:2] == (
        '2027-01-01 UTC', 'Unix timestamp 1,798,761,600')


@pytest.mark.parametrize('epoch_offset', (0, 946684800))
@pytest.mark.parametrize('timestamp, expected', (
    (500000000, '1985-11-05 UTC'),
    (946684799, '1999-12-31 UTC'),
    (946684800, '2000-01-01 UTC'),
    (951782400, '2000-02-29 UTC'),
    (1709251200, '2024-03-01 UTC'),
    (1798761600, '2027-01-01 UTC'),
    (2147483647, '2038-01-19 UTC'),
))
def test_absolute_dates_are_independent_of_runtime_epoch(
        monkeypatch, epoch_offset, timestamp, expected):
    import time

    def gmtime(seconds):
        # Model STM32's unsigned seconds since 2000 as well as the host epoch.
        if epoch_offset and seconds < 0:
            raise OverflowError('unsigned time_t')
        return time.gmtime(seconds + epoch_offset)

    monkeypatch.setitem(sys.modules, 'utime', types.SimpleNamespace(gmtime=gmtime))
    assert describe_timelock('after', timestamp)[0] == expected


def test_absolute_path_compatibility_requires_matching_locktime_and_sequence():
    policy = MiniscriptPolicy(
        'Absolute Recovery', 'BTC',
        'wsh(or_i(pk(@0/**),and_v(v:pk(@1/**),after(840000))))',
        (key_info(0), key_info(1)), (0,))

    # The immediate path remains possible in every case. The absolute path is
    # excluded until nLockTime reaches its height and an input is non-final.
    assert compatible_path_indexes(policy, 2, 839999, 0xfffffffe) == (0,)
    assert compatible_path_indexes(policy, 2, 840000, 0xffffffff) == (0,)
    assert compatible_path_indexes(policy, 2, 840000, 0xfffffffe) == (0, 1)
    # A timestamp locktime cannot satisfy a block-height policy.
    assert compatible_path_indexes(policy, 2, 1700000000, 0xfffffffe) == (0,)


def test_relative_path_compatibility_rejects_unit_and_value_mismatches():
    policy = MiniscriptPolicy(
        'Relative Recovery', 'BTC',
        'wsh(or_i(pk(@0/**),and_v(v:pk(@1/**),older(1008))))',
        (key_info(0), key_info(1)), (0,))

    assert compatible_path_indexes(policy, 2, 0, 1007) == (0,)
    assert compatible_path_indexes(policy, 2, 0, 1008) == (0, 1)
    assert compatible_path_indexes(policy, 2, 0, (1 << 22) | 1008) == (0,)


@pytest.mark.parametrize('lock', ['older(10)', 'after(840000)'])
@pytest.mark.parametrize(('template', 'structure'), [
    ('wsh(and_v(v:pk(@0/**),or_i(pk(@1/**),and_v(v:pk(@2/**),{lock}))))',
     'Any one of'),
    ('wsh(andor(pk(@0/**),and_v(v:pk(@1/**),{lock}),pk(@2/**)))',
     'Conditional path'),
    ('wsh(thresh(2,pk(@0/**),s:pk(@1/**),sjn:and_v(v:pk(@2/**),{lock})))',
     '2 of 3 conditions'),
])
def test_nested_timing_remains_structural_in_registration_and_signing(template, structure, lock):
    policy = MiniscriptPolicy(
        'Conditional timing', 'BTC', template.format(lock=lock),
        tuple(key_info(index) for index in range(3)), (0,))

    # A valid authorization remains available without executing the optional lock.
    compatible = compatible_path_indexes(policy, 2, 0, 0xffffffff)
    assert compatible == (0,)
    review = '\n'.join(plain_review_pages(policy))
    signing = '\n'.join(without_recolor(page) for page in policy.format_signing_pages(compatible))
    for text in (review, signing):
        assert 'Conditional timing' in text
        assert 'Timing depends on the branch used.' in text
        assert structure in text
        assert ('10 blocks' if lock.startswith('older') else '840,000') in text
        assert 'Available after' not in text
        assert 'Delayed spending' not in text
        assert 'Spend now' not in text
    assert 'This Passport will sign:\nConditional timing:' in signing


def test_unconditional_lock_still_filters_a_path_with_nested_optional_timing():
    policy = MiniscriptPolicy(
        'Mixed timing', 'BTC',
        'wsh(and_v(v:older(5),and_v(v:pk(@0/**),'
        'or_i(pk(@1/**),and_v(v:pk(@2/**),older(10))))))',
        tuple(key_info(index) for index in range(3)), (0,))

    assert compatible_path_indexes(policy, 2, 0, 4) == ()
    assert compatible_path_indexes(policy, 2, 0, 5) == (0,)
    assert compatible_path_indexes(policy, 2, 0, 10) == (0,)
    review = '\n'.join(plain_review_pages(policy))
    assert '5 blocks' in review
    assert '10 blocks' in review
    assert 'Available after' not in review


@pytest.mark.parametrize('owned, expected', [
    (2, 'Passport not used in 1\nPassport optional in 1'),
    (0, 'Passport optional in 2'),
])
def test_confirmation_distinguishes_optional_and_absent_passport(owned, expected):
    policy = MiniscriptPolicy(
        'Recovery', 'BTC',
        'wsh(or_i(multi(1,@0/<2;3>/*,@1/<2;3>/*),and_v(v:multi(1,@0/**,@1/**,@2/**),after(1795046400))))',
        tuple(key_info(index) for index in range(3)), (owned,))
    assert policy.format_confirmation() == '2 spending paths\n' + expected


def test_confirmation_preserves_required_and_unknown_roles():
    policy = MiniscriptPolicy('Required', 'BTC', 'wsh(pk(@0/**))', (key_info(0),), (0,))
    assert policy.format_confirmation() == '1 spending path\nPassport required in 1'
    conditional = MiniscriptPolicy(
        'Conditional', 'BTC', 'wsh(andor(pk(@0/**),pk(@1/**),pk(@2/**)))',
        tuple(key_info(index) for index in range(3)), (0,))
    assert conditional.format_confirmation() == '1 spending path\nReview Passport role in 1'


def test_single_key_time_delay_keeps_encoding_in_technical_details():
    policy = MiniscriptPolicy(
        'Time delay', 'BTC', 'wsh(and_v(v:pk(@0/**),older(4194305)))',
        (key_info(0),), (0,))
    review = '\n'.join(plain_review_pages(policy))
    assert '512 seconds' in review
    assert 'x 512' not in review
    assert 'This key must sign' in review
    assert 'All 1 keys' not in review
    assert 'older(4194305): 1 x 512 = 512 seconds' in '\n'.join(policy.format_details())


REPEATED_KEY_WARNING = ('The same key appears more than once in a spending path, so fewer people may be '
                        'needed to spend than this policy suggests.')


@pytest.mark.parametrize('template,key_count,named', [
    ('wsh(multi(2,@0/<0;1>/*,@1/<0;1>/*,@1/<2;3>/*))', 2, ('Family ## Vault - 6738 736D',)),
    # In the recovery path only.
    ('wsh(or_d(pk(@0/<0;1>/*),and_v(v:multi(2,@1/<0;1>/*,@1/<2;3>/*,@2/<0;1>/*),older(10))))', 3,
     ('Family ## Vault - 6738 736D',)),
    # A different key in each path.
    ('wsh(or_d(multi(2,@0/<0;1>/*,@1/<0;1>/*,@1/<2;3>/*),'
     'and_v(v:multi(2,@2/<0;1>/*,@2/<2;3>/*),older(10))))', 3,
     ('Family ## Vault - 6738 736D', 'Bank - 6738 736E')),
    # In a threshold that two of its three conditions meet.
    ('wsh(thresh(2,pk(@0/<0;1>/*),s:pk(@1/<0;1>/*),s:pk(@1/<2;3>/*)))', 2, ('Family ## Vault - 6738 736D',)),
])
def test_review_warns_of_a_key_repeated_in_a_path(template, key_count, named):
    # Only a P2WSH policy from an earlier release has one: registering it is refused.
    policy = MiniscriptPolicy(
        'Old # wallet', 'BTC', template, tuple(key_info(index) for index in range(key_count)), (0,),
        ('', 'Family # Vault', 'Bank')[:key_count])
    assert plain_review_pages(policy)[1] == '\n'.join((
        'Warning', '', 'Old ## wallet', '', REPEATED_KEY_WARNING, '',
        'Repeated key' if len(named) == 1 else 'Repeated keys') + named)


@pytest.mark.parametrize('template,owned', [
    ('wsh(multi(2,@0/<0;1>/*,@1/<0;1>/*))', 0),
    # Once in each of several paths, as in Liana's recovery wallets.
    ('wsh(or_d(multi(2,@0/<0;1>/*,@1/<0;1>/*),and_v(v:thresh(1,pkh(@0/<2;3>/*),'
     'a:pkh(@1/<2;3>/*)),older(52596))))', 0),
    ('wsh(or_d(pk(@0/<0;1>/*),or_i(and_v(v:pkh(@1/<0;1>/*),older(144)),'
     'and_v(v:pkh(@1/<2;3>/*),after(840000)))))', 0),
    # Registering the ones below is refused, but one signature from the key is enough, as
    # the review says: either condition, either key, or either side of or_b.
    ('wsh(and_v(v:pk(@0/<0;1>/*),thresh(1,pk(@1/<0;1>/*),s:pk(@1/<2;3>/*))))', 0),
    ('wsh(thresh(1,pk(@0/<0;1>/*),s:pk(@1/<0;1>/*),s:pk(@1/<2;3>/*)))', 0),
    ('wsh(and_v(v:pk(@0/<0;1>/*),multi(1,@1/<0;1>/*,@1/<2;3>/*)))', 0),
    ('wsh(or_b(and_b(pk(@0/<0;1>/*),s:pk(@1/<0;1>/*)),s:pk(@0/<2;3>/*)))', 1),
])
def test_review_does_not_warn_of_a_key_once_in_each_path(template, owned):
    policy = MiniscriptPolicy('Recovery', 'BTC', template, (key_info(0), key_info(1)), (owned,))
    assert policy_display.format_repeated_key_warning(policy) is None
    assert REPEATED_KEY_WARNING not in '\n'.join(plain_review_pages(policy))
