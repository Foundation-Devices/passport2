# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Rendering of OP_RETURN scriptPubKeys across push encodings and binary payloads.

from chains import BitcoinMain
from flows.sign_psbt_common_flow import SignPsbtCommonFlow, render_op_return_message


def render(script):
    return BitcoinMain.render_address(script)


def must_fail(script):
    try:
        render(script)
    except ValueError:
        return

    raise RuntimeError('expected ValueError for {}'.format(script))


# Every standard single-push encoding renders the same payload.
assert render(b'\x6a\x05hello') == 'OP_RETURN:\nhello'          # direct push
assert render(b'\x6a\x4c\x05hello') == 'OP_RETURN:\nhello'      # OP_PUSHDATA1
assert render(b'\x6a\x4d\x05\x00hello') == 'OP_RETURN:\nhello'  # OP_PUSHDATA2

# A direct push of the largest size still takes its length from the opcode.
assert render(b'\x6a\x4b' + (b'a' * 0x4b)) == 'OP_RETURN:\n{}'.format('a' * 0x4b)

# Bare OP_RETURN carries no payload, but must keep the newline that
# render_output() relies on to split the message body off the prefix.
bare = render(b'\x6a')
assert bare == 'OP_RETURN:\n'
assert bare.startswith('OP_RETURN')
assert bare.split('\n', 1)[1] == ''

# Payloads that aren't valid UTF-8 are shown as hex instead of aborting the render.
assert render(b'\x6a\x04\xff\xfe\xfd\xfc') == 'OP_RETURN:\nfffefdfc'
assert render(b'\x6a\x4c\x04\xff\xfe\xfd\xfc') == 'OP_RETURN:\nfffefdfc'

# More than one push: one line each, in order, with the data in hex even when it is text.
# A Runestone is OP_13 and then data pushes.
assert render(b'\x6a\x5d\x04\x14\x01\x14\x02') == 'OP_RETURN:\nOP_13\n14011402'
assert render(b'\x6a\x5d\x02\x14\x01\x01\xff') == 'OP_RETURN:\nOP_13\n1401\nff'
assert render(b'\x6a\x05hello\x4c\x05world') == 'OP_RETURN:\n68656c6c6f\n776f726c64'
assert render(b'\x6a\x4d\x05\x00hello\x01!') == 'OP_RETURN:\n68656c6c6f\n21'
assert render(b'\x6a\x01!\x4c\x00') == 'OP_RETURN:\n21\n(empty)'

# Opcodes that push a number, alone or among data.
assert render(b'\x6a\x5d') == 'OP_RETURN:\nOP_13'
assert render(b'\x6a\x00') == 'OP_RETURN:\nOP_0'
assert render(b'\x6a\x51\x60\x4f\x01a\x00') == 'OP_RETURN:\nOP_1\nOP_16\nOP_1NEGATE\n61\nOP_0'
assert render(b'\x6a\x05helloX') == 'OP_RETURN:\n68656c6c6f\nOP_8'    # X is 0x58

# The review page shows those lines as they are.
assert render_op_return_message('OP_13\n14011402') == 'OP_13\n14011402'

# A declared push size that disagrees with the script length is not rendered.
must_fail(b'\x6a\x05hell')
must_fail(b'\x6a\x05hello\xac')
must_fail(b'\x6a\x4c\x05hell')
must_fail(b'\x6a\x4d\x05\x00hell')

# Truncated push headers.
must_fail(b'\x6a\x4c')
must_fail(b'\x6a\x4d\x05')
must_fail(b'\x6a\x5d\x4c')
must_fail(b'\x6a\x01a\x4d\x05')

# The same in a later push: nothing is shown for a script that isn't understood to its end.
must_fail(b'\x6a\x5d\x05hell')
must_fail(b'\x6a\x01a\x4c\x05hell')
must_fail(b'\x6a\x5d\x01a\xac')

# Encodings we don't render, and scripts that aren't OP_RETURN at all.
must_fail(b'\x6a\x4e\x05\x00\x00\x00hello')  # OP_PUSHDATA4
must_fail(b'\x6a\x50')                          # OP_RESERVED
must_fail(b'\x6a\x61')                          # OP_NOP
must_fail(b'\x6a\xac')                          # OP_CHECKSIG
must_fail(b'\x00\x01\x02')


# The review explains a refusal, with the script in hex under Technical details. Only the
# start of a long one.
class MockFlow:
    psbt_error_text = SignPsbtCommonFlow.psbt_error_text


for script, shown in ((b'\x6a\x61', '6a61'),
                      (b'\x6a\x5d\x01a\xac', '6a5d0161ac'),
                      (b'\x51' * 80, '51' * 80),
                      (b'\x51' * 81, '51' * 80 + '...'),
                      (b'\x51' * 10000, '51' * 80 + '...')):
    try:
        render(script)
    except ValueError as e:
        friendly, details = SignPsbtCommonFlow.invalid_psbt_text(MockFlow(), e)
    assert friendly == "This transaction has an output that Passport can't show, so it can't be signed.", friendly
    assert details == 'Technical details\n\nUnknown payment script: ' + shown, details

return_value.write(b'OK')
