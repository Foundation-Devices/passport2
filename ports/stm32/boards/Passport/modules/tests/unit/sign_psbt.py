# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Test trusted-display rendering for PSBT outputs.

from flows.sign_psbt_common_flow import SignPsbtCommonFlow
from public_constants import MARGIN_FOR_ADDRESSES
from styles.colors import HIGHLIGHT_TEXT_HEX, TEXT_GREY_HEX
from utils import b2a_hex, escape_text, recolor, stylize_address


class MockChain:
    ctype_sats = 'sats'

    def render_value(self, value):
        return (str(value), 'BTC')

    def op_return_message(self, script):
        return script[1:].decode()


class MockFlow:
    chain = MockChain()


class MockAddressChain(MockChain):
    def render_address(self, script):
        return script


class MockAddressFlow:
    chain = MockAddressChain()


class MockSatsChain(MockAddressChain):
    def render_value(self, value):
        return (str(value), 'sats')


class MockSatsFlow:
    chain = MockSatsChain()


class MockOutput:
    def __init__(self, value, message):
        self.nValue = value
        self.scriptPubKey = message


def op_return(message):
    return b'\x6a' + message.encode()


def assert_op_return_output(value, message, shown=None):
    output = MockOutput(value, op_return(message))
    parts, margins = SignPsbtCommonFlow.render_output(MockFlow(), 'Output 1/2', output)
    # A message is no address, so its page keeps the standard margins.
    assert margins is None
    # The message is a text of its own, and the script no longer takes memory.
    assert len(parts) == 2 and output.scriptPubKey is None
    rendered = '\n'.join(parts)

    amount_label = rendered.find('Amount')
    amount = rendered.find('{} BTC'.format(value))
    destination_label = rendered.find('Destination')
    destination = rendered.find('\nOP_RETURN\n')
    message_label = rendered.find('Message')
    payload = rendered.rfind(message if shown is None else shown)

    assert -1 not in (amount_label, amount, destination_label, destination, message_label, payload)
    assert amount_label < amount < destination_label < destination < message_label < payload
    return rendered


assert_op_return_output(0, 'zero-value-message')
assert_op_return_output(50000000, 'payment-id-12345')

# The message is never blank: no payload says so, and a payload with nothing the
# review font can draw (it only carries printable ASCII) falls back to hex.
assert assert_op_return_output(0, '', '(empty)').endswith('\n(empty)')
assert assert_op_return_output(1, '‘', 'e28098').endswith('\ne28098')
assert assert_op_return_output(1, '한글', 'ed959ceab880').endswith('\ned959ceab880')
assert assert_op_return_output(1, ' \n ', '200a20').endswith('\n200a20')
assert assert_op_return_output(1, '\x00A', '0041').endswith('\n0041')
assert assert_op_return_output(1, 'A\x00B', '410042').endswith('\n410042')
assert assert_op_return_output(1, 'A\x00', '4100').endswith('\n4100')
# Text is shown only when the font can draw all of it, line breaks aside.
assert assert_op_return_output(1, 'two\nlines').endswith('\ntwo\nlines')
assert assert_op_return_output(1, 'a b ~').endswith('\na b ~')
# One character it can't draw would vanish, and could change what the message says,
# so the bytes are shown instead.
assert assert_op_return_output(1, 'a‘b', '61e2809862').endswith('\n61e2809862')
assert assert_op_return_output(1, 'a\tb', '610962').endswith('\n610962')
assert assert_op_return_output(1, 'a\r\nb', '610d0a62').endswith('\n610d0a62')
assert assert_op_return_output(1, 'caf\u00e9', '636166c3a9').endswith('\n636166c3a9')
# "NOT" in fullwidth letters would read as "I do approve sale of deed #77".
fullwidth = 'I do \uff2e\uff2f\uff34 approve sale of deed #77'
rendered = assert_op_return_output(1, fullwidth, b2a_hex(fullwidth.encode()).decode())
assert rendered.endswith('\n' + b2a_hex(fullwidth.encode()).decode())
assert 'approve' not in rendered

title = recolor(HIGHLIGHT_TEXT_HEX, 'Output 1/2')
amount_heading = recolor(HIGHLIGHT_TEXT_HEX, 'Amount')
message_heading = recolor(HIGHLIGHT_TEXT_HEX, 'Message')
destination_heading = recolor(HIGHLIGHT_TEXT_HEX, 'Destination')
malicious_message = '{}\n0.00000001 BTC\n\n{}\nbc1qattacker'.format(
    amount_heading, destination_heading)
parts, _ = SignPsbtCommonFlow.render_output(MockFlow(), 'Output 1/2', MockOutput(1, op_return(malicious_message)))
rendered = '\n'.join(parts)
assert escape_text(malicious_message) in rendered
# Forged headings in the message are escaped, so only the real ones remain.
assert rendered.count('\n{}\n'.format(amount_heading)) == 1
assert rendered.count('\n{}\n'.format(message_heading)) == 1
assert rendered.count('\n{}\n'.format(destination_heading)) == 1
assert rendered.index('\n{}\nOP_RETURN\n'.format(destination_heading)) < rendered.index(message_heading)
assert malicious_message not in rendered

address = 'bc1qvaliddestination'
rendered, margins = SignPsbtCommonFlow.render_output(MockAddressFlow(), 'Output 1/2', MockOutput(42, address))
assert rendered == '{}\n\n{}\n42 BTC\n\n{}\n{}'.format(
    title, amount_heading, destination_heading, stylize_address(address))
assert margins == MARGIN_FOR_ADDRESSES

# An amount in sats shows the sats symbol before it, in place of the word.
rendered, margins = SignPsbtCommonFlow.render_output(MockSatsFlow(), 'Output 1/2', MockOutput(42, address))
assert rendered == ['{}\n\n{}'.format(title, amount_heading), ('ICON_SATS', TEXT_GREY_HEX, '42'),
                    '\n{}\n{}'.format(destination_heading, stylize_address(address))]
assert margins == MARGIN_FOR_ADDRESSES
rendered, _ = SignPsbtCommonFlow.render_output(MockSatsFlow(), 'Output 1/2', MockOutput(42, op_return('memo')))
assert rendered == ['{}\n\n{}'.format(title, amount_heading), ('ICON_SATS', TEXT_GREY_HEX, '42'),
                    '\n{}\nOP_RETURN\n\n{}'.format(destination_heading, message_heading), 'memo']

# PSBT failures are reported through a recolor-enabled label, and psbt.py raises
# plenty of messages carrying a literal '#'. Unescaped, LVGL reads that as the
# start of a colour tag and drops the index that follows it.
indexed = 'Missing redeem/witness script for input #3'
rendered = SignPsbtCommonFlow.invalid_psbt_text(MockFlow(), ValueError(indexed))
assert rendered == 'Invalid PSBT: {}'.format(escape_text(indexed))
assert 'input ##3' in rendered
# Every '#' is doubled, which is what makes LVGL draw it rather than read a
# colour tag. Checking the invariant beats checking for a literal, because the
# escaped form of a tag still contains the unescaped form as a substring.
assert '#' not in rendered.replace('##', '')

# A message with no '#' must come through untouched.
plain = 'Network fee bigger than the amount you are sending'
assert SignPsbtCommonFlow.invalid_psbt_text(MockFlow(), ValueError(plain)) == \
    'Invalid PSBT: {}'.format(plain)

# And recolor markup inside an exception cannot open a colour span.
injected = SignPsbtCommonFlow.invalid_psbt_text(MockFlow(), ValueError(amount_heading))
assert '#' not in injected.replace('##', '')


# An output the review can't show says so, with the original message on the next page.
class MockErrorFlow:
    psbt_error_text = SignPsbtCommonFlow.psbt_error_text


unknown = ValueError('Unknown payment script', "b'j#a'")
rendered = SignPsbtCommonFlow.invalid_psbt_text(MockErrorFlow(), unknown)
assert rendered == ["This transaction has an output that Passport can't show, so it can't be signed.",
                    'Technical details\n\n{}'.format(escape_text(str(unknown)))], rendered
assert '#' not in rendered[1].replace('##', '')

# Validation and signing errors take show_psbt_error() instead, and are escaped
# there too: "Input #0:" lost its index on the device. An error gets a friendly page,
# and the original message under Technical details.
check_failed = ("Passport couldn't check this transaction, so it's not safe to sign. "
                'Create a new one in your software wallet and try again.')
mismatch = "Input #0: its scripts don't match its UTXO"
rendered = SignPsbtCommonFlow.psbt_error_text(MockFlow(), mismatch)
assert rendered == [check_failed, "Technical details\n\nInput ##0: its scripts don't match its UTXO"], rendered
policy = 'Input #2 does not match the registered policy'
friendly, details = SignPsbtCommonFlow.psbt_error_text(MockFlow(), policy)
assert details == 'Technical details\n\nInput ##2 does not match the registered policy'
assert '#' not in (friendly + details).replace('##', '')
# Signing's own messages: an unexpected failure, and running out of memory.
assert SignPsbtCommonFlow.psbt_error_text(MockFlow(), 'Invalid PSBT.') == [
    check_failed, 'Technical details\n\nInvalid PSBT.']
too_large = ('Passport ran out of memory. Restart Passport and try again. '
             "If that doesn't help, spend fewer coins using coin control or use a shorter OP_RETURN message.")
assert SignPsbtCommonFlow.psbt_error_text(MockFlow(), 'Transaction is too complex.') == too_large

return_value.write(b'OK')
