# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# SPDX-FileCopyrightText: 2018 Coinkite, Inc. <coldcardwallet.com>
# SPDX-License-Identifier: GPL-3.0-only
#
# (c) Copyright 2018 by Coinkite Inc. This file is part of Coldcard <coldcardwallet.com>
# and is covered by GPLv3 license found in COPYING.
#
# sign_psbt_common_flow.py - Sign a PSBT from a microSD card

from flows import Flow
import microns
from styles.colors import HIGHLIGHT_TEXT_HEX, BLACK_HEX, COPPER_HEX, TEXT_GREY_HEX
from tasks import validate_psbt_task
import gc
from utils import b2a_hex, escape_text, spinner_task, recolor, stylize_address

# The warnings the fee's page shows.
FEE_WARNINGS = ('Big Fee', 'Huge Fee', 'Unverified Fee')


def page_parts(*parts):
    # LongTextPage parts. Adjacent texts join line by line, so a page without icons stays one
    # text. They join in one go, because a long message leaves no memory for a copy per part.
    merged = []
    texts = []
    for part in parts:
        for item in part if isinstance(part, list) else [part]:
            if isinstance(item, str):
                texts.append(item)
                continue
            if texts:
                merged.append('\n'.join(texts))
                texts = []
            merged.append(item)
    if texts:
        merged.append('\n'.join(texts))
    return merged[0] if len(merged) == 1 else merged


def render_amount(chain, value):
    text, label = chain.render_value(value)
    if label == chain.ctype_sats:
        return ('ICON_SATS', TEXT_GREY_HEX, text)
    return '{} {}'.format(text, label)


def render_op_return_message(message):
    # The review fonts only carry printable ASCII, and anything else is drawn as
    # nothing at zero width. So the text is shown only if every character can be
    # drawn, or is a line break, and one at least is visible. Otherwise its bytes
    # are shown in hex: a hidden character could change what the message says, and
    # a message the user can't see must never look like no message.
    if not message:
        return '(empty)'
    drawable = all(' ' <= char <= '~' or char == '\n' for char in message)
    if drawable and any('!' <= char <= '~' for char in message):
        return escape_text(message)
    return b2a_hex(message.encode()).decode()


def incorrect_key_advice():
    from utils import has_permanent_seed, has_temporary_seed, is_passphrase_active
    if is_passphrase_active():
        return 'A passphrase is active. Check the passphrase and try again.'
    if not has_temporary_seed():
        return 'Check the active key or passphrase and try again.'
    # Clear Temporary Seed is only offered when there is a main seed to go back to.
    if has_permanent_seed():
        return ('A temporary seed is active. If this transaction is for the main seed, '
                'clear the temporary seed and try again.')
    return 'A temporary seed is active. Check the temporary seed and try again.'


class SignPsbtCommonFlow(Flow):
    # The Signing Overview, when the setting shows it.
    overview = None

    def __init__(self, psbt_len):
        import chains
        super().__init__(initial_state=self.validate_psbt, name='SignPsbtCommonFlow')
        self.psbt = None
        self.psbt_len = psbt_len
        self.chain = chains.current_chain()
        self.header = 'Transaction Info'
        self.review_page_index = 0

    async def validate_psbt(self):
        from flows import ImportMultisigWalletFlow

        while True:
            (self.psbt, error_msg, error) = await spinner_task('Checking transaction', validate_psbt_task,
                                                               args=[self.psbt_len, self.psbt], show_progress=True)
            # print('psbt={} error_msg={} error={}'.format(self.psbt, error_msg, error))
            if error is not None:
                await self.show_psbt_error(error_msg, error)
                self.set_result(None)
                return
            if not self.psbt.multisig_import_needs_approval:
                break
            # Validation stopped before the input checks to ask about the wallet the
            # PSBT proposes. It finishes once the user accepts it.
            if not await ImportMultisigWalletFlow(self.psbt.active_multisig).run():
                self.set_result(None)
                return
            self.psbt.multisig_import_needs_approval = False

        if self.psbt.active_policy:
            self.header = 'Policy transaction'
        self.goto(self.verify_change)

    async def show_psbt_error(self, error_msg, error):
        from errors import Error
        from pages import ErrorPage
        card_header = None
        if error == Error.PSBT_INCORRECT_ACTIVE_KEY:
            # Its message already says what's wrong, and the advice what to do. The advice
            # leads, so that it shows without scrolling.
            text = '{}\n\n{}'.format(incorrect_key_advice(), escape_text(error_msg))
            card_header = {'title': 'Wrong Active Key'}
        else:
            text = self.psbt_error_text(error_msg)
        await ErrorPage(text=text, card_header=card_header).show()

    async def verify_change(self):
        from pages import ErrorPage
        from tasks import double_check_psbt_change_task

        # Prove ownership before presenting an output as change.
        if any(output.is_change for output in self.psbt.outputs):
            gc.collect()
            (error_msg, error) = await spinner_task('Checking change address',
                                                    double_check_psbt_change_task, args=[self.psbt])
            gc.collect()
            if error is not None:
                await ErrorPage(error_msg).show()
                self.set_result(None)
                return

        try:
            from common import settings
            if settings.get('signing_overview', False):
                from signing_overview import Overview
                self.overview = Overview(self.psbt)
                gc.collect()
        except Exception:
            # A summary only: the review pages show everything without it.
            pass

        self.goto(self.show_transaction_details)

    async def show_transaction_details(self):
        import common
        from animations.constants import TRANSITION_DIR_POP, TRANSITION_DIR_PUSH
        from pages import LongTextPage, ErrorPage

        try:
            while True:
                for page_index, (text, margins) in enumerate(self.review_pages()):
                    if page_index < self.review_page_index:
                        continue
                    gc.collect()
                    if text is self.overview:
                        result = await self.show_overview()
                        if self.overview is None:
                            # It failed, so the review pages count from the first again.
                            break
                    else:
                        result = await LongTextPage(
                            text=text,
                            centered=True,
                            card_header={'title': self.header},
                            margins=margins,
                            require_scroll_to_end=True,
                        ).show()
                    if result:
                        self.review_page_index += 1
                        common.page_transition_dir = TRANSITION_DIR_PUSH
                    elif result is False and self.review_page_index > 0:
                        self.review_page_index -= 1
                        common.page_transition_dir = TRANSITION_DIR_POP
                        break
                    else:
                        self.set_result(None)
                        return
                else:
                    self.review_page_index = page_index
                    self.goto(self.show_policy_authorization)
                    return

        except MemoryError as e:
            import qalog
            import sys
            from uio import StringIO
            trace = StringIO()
            sys.print_exception(e, trace)
            qalog.log('MEMORY ERROR', trace.getvalue().replace('\n', ' | '))
            qalog.log_heap('at the memory error')
            if self.overview:
                # Once more without it, from the page that didn't fit.
                self.overview = None
                self.review_page_index = max(0, self.review_page_index - 1)
                self.goto(self.show_transaction_details, save_curr=False)
                return
            from psbt_display import TOO_LARGE
            await ErrorPage(text=TOO_LARGE).show()
            self.set_result(None)

        except Exception as error:
            await ErrorPage(text=self.invalid_psbt_text(error)).show()
            self.set_result(None)

    async def show_overview(self):
        import qalog
        from utime import ticks_ms, ticks_diff
        try:
            from pages.signing_overview_page import SigningOverviewPage
            start = ticks_ms()
            page = SigningOverviewPage(self.overview, self.chain, card_header={'title': 'Overview'})
            qalog.log('TIME', 'overview built in {} ms'.format(ticks_diff(ticks_ms(), start)))
            qalog.start_timing()
            result = await page.show()
            qalog.end_timing('overview')
            page = None
            if result:
                import common
                from pages import Page
                qalog.log_heap('after the overview')
                common.ui.set_page(Page())
                qalog.log_heap('after the empty page')
            return result
        except Exception as e:
            qalog.log('OVERVIEW ERROR', repr(e))
            self.overview = None

    def review_pages(self):
        # Each page's text and side margins. A page that shows an address keeps the narrow
        # margins that fit an address four groups to a line. Other pages get the standard
        # margins, which keep their text clear of the edges and of the scrollbar.
        from public_constants import MARGIN_FOR_ADDRESSES

        if self.overview:
            yield self.overview, None

        # A suspicious change warning carries (output index, reason, path).
        suspicious = [warning[1][0] for warning in self.psbt.warnings if warning[0] == 'Suspicious Change Outputs']
        for (index, output), title in zip(self.psbt.output_iter(), self.output_titles()):
            if self.psbt.outputs[index].is_change and not self.psbt.self_send:
                continue
            long_text = len(output.scriptPubKey) > 1000
            if long_text:
                import qalog
                qalog.log_heap('before the text of {} bytes'.format(len(output.scriptPubKey)))
            page = self.render_output(title, output)
            if long_text:
                qalog.log_heap('after the text')
            yield page

        if not self.psbt.self_send:
            if not any(output.is_change for output in self.psbt.outputs):
                yield 'No change', None
            for (index, output), title in zip(self.psbt.output_iter(), self.output_titles()):
                if self.psbt.outputs[index].is_change:
                    yield self.render_change(title, output, index in suspicious), MARGIN_FOR_ADDRESSES

        fee_text = self.render_fee()
        fee_warnings = [warning for warning in self.psbt.warnings if warning[0] in FEE_WARNINGS]
        if fee_warnings:
            for warning in fee_warnings:
                yield page_parts(fee_text, '\n' + self.render_warning(warning)), None
        else:
            yield fee_text, None

        titles = {index: title for index, title in enumerate(self.output_titles()) if index in suspicious}
        warnings = [warning for warning in self.psbt.warnings if warning[0] not in FEE_WARNINGS]
        for index, warning in enumerate(warnings):
            title = recolor(HIGHLIGHT_TEXT_HEX, 'Warning {}/{}'.format(index + 1, len(warnings)))
            if warning[0] == 'Suspicious Change Outputs':
                # Laid out like an Output page: the title and a blank line, then pairs of a
                # heading and what it says, separated by blank lines. The reason belongs
                # under the change card it explains.
                output, reason, path = warning[1]
                text = '{}\n\n{}\n{}\n\nBeware of the path\n{}'.format(
                    recolor(COPPER_HEX, 'Potential Ransom Attack'), recolor(HIGHLIGHT_TEXT_HEX, titles[output]),
                    reason, path)
                yield ['{}\n'.format(title), ('ICON_WARNING', COPPER_HEX, 'Warning'), text], None
            else:
                yield '{}\n\n{}'.format(title, self.render_warning(warning)), None

    def output_titles(self):
        # Each output's page heading, in order. A warning about an output names its page.
        outputs = self.psbt.outputs
        change_count = sum(1 for output in outputs if output.is_change)
        output_number = change_number = 0
        for output in outputs:
            if self.psbt.self_send:
                output_number += 1
                yield 'Self-Send {}/{}'.format(output_number, len(outputs))
            elif output.is_change:
                change_number += 1
                yield 'Change Amount {}/{}'.format(change_number, change_count) if change_count > 1 else 'Change Amount'
            else:
                output_number += 1
                yield 'Output {}/{}'.format(output_number, len(outputs) - change_count)

    async def show_policy_authorization(self):
        policy = self.psbt.active_policy
        if policy is None:
            self.goto(self.sign_transaction, save_curr=False)
            return

        from policy_display import compatible_path_indexes, policy_paths, signed_path_indexes
        from psbt_display import input_numbers
        # Inputs, one bit each, by the spending paths Passport's signatures allow in
        # them: those whose timelocks the transaction meets. A Taproot signature is for
        # one leaf or the key path, so there only those the input's plan signs, and the
        # paths it signs but this transaction can't use.
        groups = {}
        count = len(self.psbt.inputs)
        try:
            # Listed once, and each input's leaves come from the input table: with
            # hundreds of inputs, doing both again for each one froze this page.
            all_paths = policy_paths(policy)
            for input_index, txin in self.psbt.input_iter():
                leaves = self.psbt.inputs.get_policy_leaves(input_index)
                if leaves is not None:
                    compatible = compatible_path_indexes(
                        policy, self.psbt.txn_version, self.psbt.lock_time, txin.nSequence, leaves or None, all_paths)
                    unusable = tuple(
                        index for index in signed_path_indexes(policy, leaves, all_paths) if index not in compatible)
                    paths = (compatible, unusable)
                    if paths not in groups:
                        groups[paths] = bytearray((count + 7) // 8)
                    groups[paths][input_index >> 3] |= 1 << (input_index & 7)

            if not groups:
                texts = ('Spending paths could not be checked for this transaction. '
                         'The following pages describe the full wallet policy.',) + policy.format_review_pages()
            else:
                texts = []
                for paths in sorted(groups):
                    numbers = None
                    if len(groups) > 1:
                        numbers = recolor(HIGHLIGHT_TEXT_HEX, input_numbers(groups[paths], count))
                    for text in policy.format_signing_pages(*paths):
                        texts.append('{}\n\n{}'.format(numbers, text) if numbers else text)
        except MemoryError:
            from pages import ErrorPage
            from psbt_display import TOO_LARGE
            await ErrorPage(text=TOO_LARGE).show()
            self.set_result(None)
            return

        from flows import SeriesOfPagesFlow
        from pages import LongTextPage
        page_args = [{
            'card_header': {'title': 'Policy transaction'},
            'text': text,
            'centered': True,
            'require_scroll_to_end': True,
        } for text in texts]
        result = await SeriesOfPagesFlow(LongTextPage, page_args).run()
        if result:
            self.goto(self.sign_transaction)
        else:
            self.back()

    async def sign_transaction(self):
        from tasks.sign_psbt_task import sign_psbt_task
        from utils import spinner_task
        from pages import ErrorPage, QuestionPage

        gc.collect()

        if self.psbt.active_policy:
            from utils import escape_text
            question = 'Sign with {}?'.format(
                escape_text(self.psbt.active_policy.name))
        else:
            question = 'Sign transaction?'
        result = await QuestionPage(text=question, right_micron=microns.Sign).show()
        if not result:
            should_cancel = await QuestionPage(text='Cancel this transaction?').show()
            if should_cancel:
                self.set_result(None)
            else:
                self.back()
        else:
            (error_msg, error) = await spinner_task('Signing transaction',
                                                    sign_psbt_task, args=[self.psbt], show_progress=True)
            gc.collect()
            if error is not None:
                await self.show_psbt_error(error_msg, error)
                self.set_result(None)
                return

            # print('>>>>>>>>> SIGNED!!!!!')
            self.set_result(self.psbt)
            # or in error self.set_result(None)

    def render_output(self, title, o):
        # Pretty-print a transactions output, with the side margins for its page.
        # - expects CTxOut object
        # - gives the user-visible page_parts(), and the margins for review_pages()
        #
        from public_constants import MARGIN_FOR_ADDRESSES

        title = recolor(HIGHLIGHT_TEXT_HEX, title)
        heading = '\n' + recolor(HIGHLIGHT_TEXT_HEX, 'Amount')
        val = render_amount(self.chain, o.nValue)
        dest_heading = '\n' + recolor(HIGHLIGHT_TEXT_HEX, 'Destination')
        dest = self.chain.render_address(o.scriptPubKey)

        if dest.startswith("OP_RETURN"):
            # user-defined message starts after "OP_RETURN:\n". dest must not keep a second
            # copy: a long message leaves no memory for it.
            dest = dest.split('\n', 1)[1]
            # A message is no address, so its page gets the standard margins.
            return page_parts(title, heading, val, dest_heading, 'OP_RETURN\n',
                              recolor(HIGHLIGHT_TEXT_HEX, 'Message'), render_op_return_message(dest)), None

        return page_parts(title, heading, val, dest_heading, stylize_address(dest)), MARGIN_FOR_ADDRESSES

    def render_change(self, title, o, suspicious):
        # verify_change() has derived every change output before the review.
        if suspicious:
            status = ('ICON_WARNING', COPPER_HEX, 'Suspicious')
        else:
            status = ('ICON_CHECKMARK', HIGHLIGHT_TEXT_HEX, 'Verified')
        return page_parts(recolor(HIGHLIGHT_TEXT_HEX, title), render_amount(self.chain, o.nValue), status,
                          '{}\n{}'.format(recolor(status[1], 'Change Address'),
                                          stylize_address(self.chain.render_address(o.scriptPubKey))))

    def psbt_error_text(self, error_msg):
        # Validation and signing errors name an input or output as "Input #3", which
        # LVGL would read as a colour tag, as in invalid_psbt_text() below.
        from psbt_display import format_psbt_error
        from utils import with_technical_details
        return with_technical_details(*format_psbt_error(error_msg))

    def invalid_psbt_text(self, exc):
        # Labels render with LVGL recolor on, so a literal '#' in the text opens
        # a colour tag and the characters after it are eaten as a hex code.
        # psbt.py raises plenty of messages shaped like "... for input #3", and
        # the index is the most useful part of them, so escape before display.
        message = '{}'.format(exc)
        if 'Unknown payment script' in message:
            # An output the review can't show, which is no fault in the PSBT.
            return self.psbt_error_text(message)
        return 'Invalid PSBT: {}'.format(escape_text(message))

    def render_fee(self):
        fee = self.psbt.calculate_fee()
        verified = self.psbt.fee_is_verified and fee is not None
        amount = render_amount(self.chain, fee) if verified else 'Unverified'
        parts = [recolor(HIGHLIGHT_TEXT_HEX, 'Network Fee'), amount]
        # The total is what leaves the wallet, the amount sent plus the fee, as Envoy
        # shows it. A self-send's destination can't be told from its change, so it
        # has none.
        if not self.psbt.self_send:
            if verified:
                sent = sum(output.nValue for index, output in self.psbt.output_iter()
                           if not self.psbt.outputs[index].is_change)
                total = render_amount(self.chain, sent + fee)
            else:
                total = 'Unverified'
            parts += ['\n' + recolor(HIGHLIGHT_TEXT_HEX, 'Total'), total]
        return page_parts(*parts)

    def render_warning(self, warning):
        label, message = warning
        return '{}\n{}'.format(recolor(BLACK_HEX, escape_text(label)), escape_text(message))
