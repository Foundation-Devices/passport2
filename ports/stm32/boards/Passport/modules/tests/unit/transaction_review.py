# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

import common
import lvgl as lv
import microns
import pages
import uasyncio as asyncio
from display import Display
from flows.sign_psbt_common_flow import SignPsbtCommonFlow
from pages.long_text_page import LongTextPage
from psbt import psbtOutputProxy
from public_constants import MARGIN_FOR_ADDRESSES
from serializations import CTxOut
from styles.colors import BLACK_HEX, COPPER_HEX, HIGHLIGHT_TEXT, HIGHLIGHT_TEXT_HEX, TEXT_GREY, TEXT_GREY_HEX
from uio import BytesIO
from utils import escape_text, recolor, stylize_address


class Transaction:
    active_policy = None
    fee_is_verified = True

    def __init__(self, changes=(None, True, None, True), self_send=False, warnings=(), op_return=None):
        self.outputs = []
        for index, change in enumerate(changes):
            output = psbtOutputProxy(BytesIO(b'\x00'), index)
            if change is not None:
                output.is_change = change
            self.outputs.append(output)
        self.self_send = self_send
        self.warnings = warnings
        # The message of an OP_RETURN first output.
        self.op_return = op_return

    def output_iter(self, scripts=None):
        output = CTxOut()
        for index in range(len(self.outputs)):
            output.nValue = index + 1
            if index == 0 and self.op_return is not None:
                output.scriptPubKey = b'\x6a' + self.op_return.encode()
            else:
                output.scriptPubKey = 'destination-{}'.format(index)
            if scripts is not None and not scripts[index]:
                output.scriptPubKey = None
            yield index, output

    def calculate_fee(self):
        return 42


class Chain:
    ctype_sats = 'sats'

    def render_value(self, value):
        return str(value), 'BTC'

    def op_return_message(self, script):
        return script[1:].decode()

    def render_address(self, script):
        return script


class SatsChain(Chain):
    def render_value(self, value):
        return str(value), 'sats'


class ReviewFlow(SignPsbtCommonFlow):
    def __init__(self, transaction):
        original_settings = common.settings
        common.settings = {}
        try:
            super().__init__(0)
        finally:
            common.settings = original_settings
        self.psbt = transaction
        self.chain = Chain()
        self.state = self.show_transaction_details
        self.signed = False

    async def sign_transaction(self):
        self.signed = True
        self.set_result('signed')


class ReviewPage:
    texts = []
    margins = []
    responses = []

    def __init__(self, text, **kwargs):
        assert kwargs['require_scroll_to_end']
        self.texts.append(text)
        self.margins.append(kwargs['margins'])

    async def show(self):
        assert self.responses, 'Unexpected review page'
        return self.responses.pop(0)


class ErrorPage:
    errors = []

    def __init__(self, text):
        self.errors.append(text)

    async def show(self):
        return True


class QuestionPage:
    questions = []

    def __init__(self, text, **kwargs):
        self.questions.append(text)

    async def show(self):
        return False


def render(transaction):
    return [text for text, _ in ReviewFlow(transaction).review_pages()]


def margins(transaction):
    return [margins for _, margins in ReviewFlow(transaction).review_pages()]


def strings(page):
    # The texts of a page, and the labels of its status lines.
    return [page] if isinstance(page, str) else [part if isinstance(part, str) else part[2] for part in page]


reason = 'Address index 1000 is beyond the expected range of 0-203.'
suspicious = ('Suspicious Change Outputs', (1, reason, "m/84'/0'/0'/1/1000"))
warnings = [('Big Fee', 'Large fee'), suspicious,
            ('1-of-2 Multisig', 'Any other cosigner can spend'), ('Partially Signed Already', 'Input #1: signed'),
            ('Other #warning', '#ff0000 message#')]
transaction = Transaction(warnings=warnings)
texts = render(transaction)
destinations = [stylize_address('destination-{}'.format(index)) for index in range(4)]
assert len(texts) == 9
assert texts[0].startswith(recolor(HIGHLIGHT_TEXT_HEX, 'Output 1/2')) and destinations[0] in texts[0]
assert texts[1].startswith(recolor(HIGHLIGHT_TEXT_HEX, 'Output 2/2')) and destinations[2] in texts[1]
assert texts[2] == ['{}\n2 BTC'.format(recolor(HIGHLIGHT_TEXT_HEX, 'Change Amount 1/2')),
                    ('ICON_WARNING', COPPER_HEX, 'Suspicious'),
                    '{}\n{}'.format(recolor(COPPER_HEX, 'Change Address'), destinations[1])]
assert texts[3] == ['{}\n4 BTC'.format(recolor(HIGHLIGHT_TEXT_HEX, 'Change Amount 2/2')),
                    ('ICON_CHECKMARK', HIGHLIGHT_TEXT_HEX, 'Verified'),
                    '{}\n{}'.format(recolor(HIGHLIGHT_TEXT_HEX, 'Change Address'), destinations[3])]
assert recolor(HIGHLIGHT_TEXT_HEX, 'Network Fee') in texts[4] and '42 BTC' in texts[4]
# The two outputs that leave the wallet, 1 and 3, plus the fee.
assert '{}\n46 BTC'.format(recolor(HIGHLIGHT_TEXT_HEX, 'Total')) in texts[4]
assert recolor(BLACK_HEX, 'Big Fee') in texts[4]
assert texts[5] == [recolor(HIGHLIGHT_TEXT_HEX, 'Warning 1/4') + '\n', ('ICON_WARNING', COPPER_HEX, 'Warning'),
                    "{}\n\n{}\n{}\n\nBeware of the path\nm/84'/0'/0'/1/1000".format(
                        recolor(COPPER_HEX, 'Potential Ransom Attack'),
                        recolor(HIGHLIGHT_TEXT_HEX, 'Change Amount 1/2'), reason)]
# Pages that show an address keep the narrow margins that fit it four groups to a line.
# The others, the warnings and an OP_RETURN message among them, get the standard ones,
# clear of the scrollbar.
assert margins(transaction) == [MARGIN_FOR_ADDRESSES] * 4 + [None] * 5
assert margins(Transaction(changes=(None,))) == [MARGIN_FOR_ADDRESSES, None, None]
assert margins(Transaction(changes=(None, True), op_return='memo')) == [None, MARGIN_FOR_ADDRESSES, None]
assert recolor(BLACK_HEX, '1-of-2 Multisig') in texts[6]
assert recolor(BLACK_HEX, 'Partially Signed Already') in texts[7] and 'Input ##1' in texts[7]
assert recolor(BLACK_HEX, escape_text('Other #warning')) in texts[8] and escape_text('#ff0000 message#') in texts[8]
for index in range(1, 4):
    assert texts[5 + index].startswith(recolor(HIGHLIGHT_TEXT_HEX, 'Warning {}/4'.format(index + 1)))

# A lone change output and its warning name it without a number.
single = render(Transaction(changes=(None, True), warnings=[suspicious]))
assert single[1][:2] == ['{}\n2 BTC'.format(recolor(HIGHLIGHT_TEXT_HEX, 'Change Amount')),
                         ('ICON_WARNING', COPPER_HEX, 'Suspicious')]
assert '{}\n{}'.format(recolor(HIGHLIGHT_TEXT_HEX, 'Change Amount'), reason) in single[-1][2]


def drawn(line):
    # What LVGL draws of a line of recolored text that starts outside a colour command,
    # as one after a line break does (_lv_txt_is_cmd in lv_txt.c). '#' opens a command,
    # its colour runs to the next space, and a single '#' closes it. '##' draws one '#',
    # in a command too.
    out = ''
    state = None
    for char in line:
        if state == 'hash':
            state = 'in' if char == '#' else None
            out += char
        elif char == '#' and state is None:
            state = 'colour'
        elif char == '#' and state == 'in':
            state = 'hash'
        elif state == 'colour':
            if char == '#':
                state = None
                out += char
            elif char == ' ':
                state = 'in'
        else:
            out += char
    return out


def wraps_inside_a_command(text):
    # Whether LVGL could wrap the text at a space or line break inside a colour command.
    state = None
    for char in text:
        if state == 'hash':
            state = 'in' if char == '#' else None
        elif char == '#':
            state = {None: 'colour', 'colour': None, 'in': 'hash'}[state]
        elif state == 'colour':
            if char == ' ':
                state = 'in'
        elif char in ' \n' and state == 'in':
            return True
    return False


# A warning label too wide for one line on the device wraps at a space. A command
# spanning that wrap lost its end on the next line, where its closing '#' opened a
# new command that hid the line break and "Input #1:".
page = texts[7]
wrap = page.index(' ', page.index('Signed'))
assert drawn(page[wrap + 1:]).startswith('Already\nInput #1: signed')
assert not any(wraps_inside_a_command(text) for page in texts for text in strings(page))

# An escaped hash in a recolored label, or in a policy name on the registration prompt,
# is drawn in full, inside the colour command.
assert 'Other #warning\n#ff0000 message#' in drawn(texts[8])
for name in ('Vault #2', '#1 savings', 'a##b', '#'):
    assert drawn(recolor(HIGHLIGHT_TEXT_HEX, escape_text(name))) == name
assert all(sum(destination in '\n'.join(strings(page)) for destination in destinations) <= 1 for page in texts)
for label in ('Big Fee', 'Huge Fee', 'Unverified Fee'):
    fee_transaction = Transaction(changes=(False,), warnings=[(label, 'Fee warning')])
    fee_transaction.fee_is_verified = label != 'Unverified Fee'
    fee_page = render(fee_transaction)[-1]
    assert recolor(HIGHLIGHT_TEXT_HEX, 'Network Fee') in fee_page and recolor(BLACK_HEX, label) in fee_page
    assert ('42 BTC' in fee_page) == fee_transaction.fee_is_verified
    assert ('Unverified' in fee_page) != fee_transaction.fee_is_verified
    assert ('{}\n43 BTC'.format(recolor(HIGHLIGHT_TEXT_HEX, 'Total')) in fee_page) == fee_transaction.fee_is_verified

self_send = render(Transaction(changes=(True, True), self_send=True, warnings=[suspicious]))
assert len(self_send) == 4
assert self_send[0].startswith(recolor(HIGHLIGHT_TEXT_HEX, 'Self-Send 1/2'))
assert self_send[1].startswith(recolor(HIGHLIGHT_TEXT_HEX, 'Self-Send 2/2'))
assert destinations[0] in self_send[0] and destinations[1] in self_send[1]
assert recolor(HIGHLIGHT_TEXT_HEX, 'Network Fee') in self_send[2]
assert recolor(HIGHLIGHT_TEXT_HEX, 'Total') not in self_send[2]
assert '{}\n{}'.format(recolor(HIGHLIGHT_TEXT_HEX, 'Self-Send 2/2'), reason) in self_send[3][2]
assert len(render(Transaction(changes=(False,)))) == 3
assert render(Transaction(changes=(False,)))[1] == 'No change'

# In sats, each amount shows the sats symbol before it, in place of the word.
sats_flow = ReviewFlow(Transaction(changes=(None, True), warnings=[('Big Fee', 'Large fee')]))
sats_flow.chain = SatsChain()
sats = [text for text, _ in sats_flow.review_pages()]
assert sats[0] == ['{}\n\n{}'.format(recolor(HIGHLIGHT_TEXT_HEX, 'Output 1/1'), recolor(HIGHLIGHT_TEXT_HEX, 'Amount')),
                   ('ICON_SATS', TEXT_GREY_HEX, '1'),
                   '\n{}\n{}'.format(recolor(HIGHLIGHT_TEXT_HEX, 'Destination'), destinations[0])]
assert sats[1][:2] == [recolor(HIGHLIGHT_TEXT_HEX, 'Change Amount'), ('ICON_SATS', TEXT_GREY_HEX, '2')]
assert sats[2] == [recolor(HIGHLIGHT_TEXT_HEX, 'Network Fee'), ('ICON_SATS', TEXT_GREY_HEX, '42'),
                   '\n' + recolor(HIGHLIGHT_TEXT_HEX, 'Total'), ('ICON_SATS', TEXT_GREY_HEX, '43'),
                   '\n{}\nLarge fee'.format(recolor(BLACK_HEX, 'Big Fee'))]
assert not any('sats' in text for page in sats for text in strings(page))


async def run_flow_tests():
    original_page, original_error = pages.LongTextPage, pages.ErrorPage
    original_question = pages.QuestionPage
    pages.LongTextPage, pages.ErrorPage = ReviewPage, ErrorPage
    pages.QuestionPage = QuestionPage
    try:
        for stop in range(len(texts)):
            flow = ReviewFlow(transaction)
            ReviewPage.texts, ReviewPage.responses = [], [True] * stop + [None]
            assert await flow.run() is None
            assert not flow.signed
            assert ReviewPage.texts == texts[:stop + 1]

        for stop in range(len(texts)):
            flow = ReviewFlow(transaction)
            ReviewPage.texts = []
            ReviewPage.responses = [True] * stop + [False] * (stop + 1)
            assert await flow.run() is None
            assert not flow.signed
            assert ReviewPage.texts == texts[:stop + 1] + list(reversed(texts[:stop]))

        flow = ReviewFlow(transaction)
        ReviewPage.texts = []
        ReviewPage.responses = [True, True, False] + [True] * (len(texts) - 1)
        assert await flow.run() == 'signed'
        assert flow.signed
        assert ReviewPage.texts == texts[:3] + texts[1:]
        assert not ReviewPage.responses

        # Declining cancellation must return to review without requesting a signature.
        flow.done = False
        flow.signed = False
        await SignPsbtCommonFlow.sign_transaction(flow)
        assert QuestionPage.questions == ['Sign transaction?', 'Cancel this transaction?']
        ReviewPage.texts, ReviewPage.responses = [], [False, None]
        assert await flow.run() is None
        assert ReviewPage.texts == texts[-1:] + texts[-2:-1]
        assert not flow.signed

        for case in (Transaction(changes=(True, True), self_send=True),
                     Transaction(changes=(False,)),
                     Transaction(changes=(None,)),
                     Transaction(changes=(None, False, True), warnings=warnings),
                     Transaction(changes=(None,) * 100, warnings=warnings)):
            expected = render(case)
            flow = ReviewFlow(case)
            ReviewPage.texts, ReviewPage.margins, ReviewPage.responses = [], [], [True] * len(expected)
            assert await flow.run() == 'signed'
            assert ReviewPage.texts == expected
            assert ReviewPage.margins == margins(case)
        assert not ErrorPage.errors
    finally:
        pages.LongTextPage, pages.ErrorPage = original_page, original_error
        pages.QuestionPage = original_question


class ReviewUI:
    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        self.right_micron = micron

    def set_more_below(self, more_below):
        pass


class Keypad:
    def set_active_page(self, page):
        pass


def test_scroll_gate():
    Display()
    original_ui, original_keypad = common.ui, common.keypad
    common.ui, common.keypad = ReviewUI(), Keypad()
    parent = lv.obj(lv.scr_act())
    parent.set_size(230, 220)
    parent.set_style_pad_all(0, 0)
    parent.set_flex_flow(lv.FLEX_FLOW.COLUMN)
    group = lv.group_create()
    try:
        for text, footer, overflow in (
                ('Short text', None, False),
                ('Long warning\n' * 50, None, True),
                ('Short text', ('Trailing whitespace notice ' * 30, 'Signature explanation'), True),
                (['Short text', ('ICON_CHECKMARK', HIGHLIGHT_TEXT_HEX, 'Verified'), 'Short text'], None, False),
                (['Amount', ('ICON_SATS', TEXT_GREY_HEX, '42'), 'Short text'], None, False)):
            page = LongTextPage(text=text, footer=footer, require_scroll_to_end=True)
            page.mount(parent)
            page.attach(group)
            # As display() does, once the card has the page's header.
            page.update_review_status()
            container = page.container.lvgl_root
            if not isinstance(text, str):
                _, label = page.container.children[1].children
                assert label.lvgl_root.get_text() == text[1][2]
                assert label.lvgl_root.get_style_text_color(0).full == lv.color_hex(text[1][1]).full
            if footer is not None:
                assert page.footer.lvgl_root.get_style_text_color(0).full == HIGHLIGHT_TEXT.full
                assert not page.footer.lvgl_root.get_recolor()
                assert page.footer.lvgl_root.get_height() > 30
                assert page.footer_body.lvgl_root.get_style_text_color(0).full == TEXT_GREY.full
                assert not page.footer_body.lvgl_root.get_recolor()
            assert (container.get_scroll_bottom() > 0) == overflow
            assert (common.ui.right_micron is None) == overflow
            page.right_action(True)
            assert not page.done
            page.right_action(False)
            assert page.done != overflow
            if overflow:
                container.scroll_to_y(container.get_scroll_bottom() // 2, lv.ANIM.OFF)
                page.right_action(False)
                assert not page.done
                container.scroll_to_y(container.get_scroll_y() + container.get_scroll_bottom(), lv.ANIM.OFF)
                assert common.ui.right_micron == microns.Forward
                container.scroll_to_y(0, lv.ANIM.OFF)
                page.right_action(False)
                assert page.done and page.result is True
            page.detach()
            page.unmount()

        page = LongTextPage(text='Long warning\n' * 50)
        page.mount(parent)
        page.attach(group)
        page.right_action(False)
        assert page.done and page.result is True
        page.detach()
        page.unmount()
    finally:
        parent.delete()
        group._del()
        common.ui, common.keypad = original_ui, original_keypad


def test_text_clear_of_scrollbar():
    # Pages long enough to scroll: a ransom warning with a long path, and an output with
    # the longest standard OP_RETURN message, 80 bytes. With the standard margins their
    # text stays left of the scrollbar; with an address page's narrow margins it would
    # run under it.
    Display()
    original_ui, original_keypad = common.ui, common.keypad
    common.ui, common.keypad = ReviewUI(), Keypad()
    parent = lv.obj(lv.scr_act())
    # Short enough that both pages scroll.
    parent.set_size(230, 160)
    parent.set_style_pad_all(0, 0)
    parent.set_flex_flow(lv.FLEX_FLOW.COLUMN)
    group = lv.group_create()
    path = "m/84'/0'/0'/1/" + '2147483646/' * 6 + '7'
    warning = Transaction(changes=(None, True), warnings=[('Suspicious Change Outputs', (1, reason, path))])
    op_return = Transaction(changes=(None, True), op_return='1234567890abcdef' * 5)
    cases = (list(ReviewFlow(warning).review_pages())[-1], list(ReviewFlow(op_return).review_pages())[0])
    try:
        for text, page_margins in cases:
            assert page_margins is None
            for side_margins, clear in ((page_margins, True), (MARGIN_FOR_ADDRESSES, False)):
                page = LongTextPage(text=text, centered=True, margins=side_margins, require_scroll_to_end=True)
                page.mount(parent)
                page.attach(group)
                container = page.container.lvgl_root
                container.update_layout()
                assert container.get_scroll_bottom() > 0
                hor, ver = lv.area_t(), lv.area_t()
                container.get_scrollbar_area(hor, ver)
                assert ver.x2 > ver.x1
                for child in page.container.children:
                    area = lv.area_t()
                    child.lvgl_root.get_coords(area)
                    assert (area.x2 < ver.x1) == clear
                page.detach()
                page.unmount()
    finally:
        parent.delete()
        group._del()
        common.ui, common.keypad = original_ui, original_keypad


asyncio.run(run_flow_tests())
test_scroll_gate()
test_text_clear_of_scrollbar()
return_value.write(b'OK')
