# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A PSBT with more inputs than Passport can sign is refused. Past the general cap, that
# happens as soon as the input count is read, before any input is parsed. Inputs that
# spend a script (multisig, wallet policies) have a lower cap: past it, validation stops
# at the first such input, before validating it.

from uio import BytesIO
from ustruct import pack
import uasyncio as asyncio

import common
import constants
from exceptions import FatalPSBTIssue
from psbt import psbtInputProxy, psbtObject, TOO_MANY_INPUTS, _spends_tap_script
from serializations import CTxOut, ser_compact_size, ser_string


def input_map(key_type, script):
    return ser_string(bytes([key_type])) + ser_string(script) + b'\x00'


# A 1-of-1 multisig witness script.
WITNESS_MAP = input_map(0x05, b'\x51\x21\x02' + b'\x33' * 32 + b'\x51\xae')
# Nested P2WPKH's redeem script: witness version 0, then a 20-byte push. Not a script
# input. The other one is as long but has witness version 1, so it is one.
P2WPKH_MAP = input_map(0x04, b'\x00\x14' + b'\x44' * 20)
OTHER_22_BYTE_MAP = input_map(0x04, b'\x51\x14' + b'\x44' * 20)


def tap_map(leaf_hashes=0, leaf_script=False):
    # A Taproot derivation with this many leaf hashes, and maybe a leaf script.
    derivation = (ser_compact_size(leaf_hashes) + b'\x55' * 32 * leaf_hashes +
                  b'\x66' * 4 + pack('<I', 0x80000056))
    fields = ser_string(b'\x16' + b'\x77' * 32) + ser_string(derivation)
    if leaf_script:
        fields += ser_string(b'\x15\xc0' + b'\x77' * 32) + ser_string(b'\x51\xc0')
    return fields + b'\x00'


def read(count, script=False, scripts=(), script_map=WITNESS_MAP):
    # script: every input has script_map; scripts: only these inputs do.
    txins = b''.join(pack('<I', idx) + b'\x11' * 28 + pack('<I', 0) + b'\x00' + pack('<I', 0xffffffff)
                     for idx in range(count))
    txout = CTxOut(1000, b'\x00\x14' + b'\x22' * 20)
    txn = (pack('<i', 2) + ser_compact_size(count) + txins + b'\x01' + txout.serialize() +
           pack('<I', 0))
    data = b'psbt\xff' + ser_string(b'\x00') + ser_string(txn) + b'\x00'
    # A map for each input, with a script or empty, then the output's.
    data += b''.join(script_map if script or idx in scripts else b'\x00' for idx in range(count))
    data += b'\x00'
    return psbtObject.read_psbt(BytesIO(data))


def validated(count, script=False, scripts=(), script_map=WITNESS_MAP):
    asyncio.run(read(count, script, scripts, script_map).validate())


def refused(step):
    try:
        step()
    except FatalPSBTIssue as e:
        assert str(e) == TOO_MANY_INPUTS, str(e)
        return True
    return False


def inputs_validated(count, scripts):
    # Refused, and the inputs validate() got to before it stopped.
    seen = []
    original = psbtInputProxy.validate

    def validate(inp, idx, txin, my_xfp):
        seen.append(idx)
        return original(inp, idx, txin, my_xfp)

    psbtInputProxy.validate = validate
    try:
        assert refused(lambda: validated(count, scripts=scripts))
    finally:
        psbtInputProxy.validate = original
    return seen


def tap_reads(script_map):
    # Whether the input spends a script path, and the size of each read from flash
    # that took.
    inp = read(1, script=True, script_map=script_map).inputs[0]
    sizes = []
    original = psbtInputProxy.get

    def get(inp, ref):
        sizes.append(ref[1])
        return original(inp, ref)

    psbtInputProxy.get = get
    try:
        return _spends_tap_script(inp), sizes
    finally:
        psbtInputProxy.get = original


assert TOO_MANY_INPUTS == ('This transaction has too many inputs for Passport to sign.\n\n'
                           'Split it into smaller transactions in your wallet coordinator and try again.')

original = (common.settings, constants.PSBT_MAX_INPUTS, constants.PSBT_MAX_SCRIPT_INPUTS)
try:
    common.settings = {}
    constants.PSBT_MAX_INPUTS = 4
    constants.PSBT_MAX_SCRIPT_INPUTS = 3

    # The general cap, as soon as the count is read.
    assert read(4).num_inputs == 4
    assert refused(lambda: read(5))
    assert refused(lambda: read(5, script=True))

    # Script inputs: up to their own cap. Past it, refused at the first script input,
    # before validating it, whether or not ordinary inputs come first.
    validated(4)
    validated(3, script=True)
    validated(3, scripts=(2,))
    assert inputs_validated(4, scripts=(0, 1, 2, 3)) == []
    assert inputs_validated(4, scripts=(2,)) == [0, 1]
    assert inputs_validated(4, scripts=(3,)) == [0, 1, 2]

    # A 22-byte redeem script is P2WPKH's only with the bytes signing checks for.
    validated(4, script=True, script_map=P2WPKH_MAP)
    assert refused(lambda: validated(4, script=True, script_map=OTHER_22_BYTE_MAP))
    validated(3, script=True, script_map=OTHER_22_BYTE_MAP)

    # Taproot: a leaf script or a derivation with leaf hashes spends the script tree.
    # One key and neither, as for BIP86, doesn't.
    validated(4, script=True, script_map=tap_map())
    assert refused(lambda: validated(4, script=True, script_map=tap_map(leaf_hashes=1)))
    assert refused(lambda: validated(4, script=True, script_map=tap_map(leaf_script=True)))
    validated(3, script=True, script_map=tap_map(leaf_hashes=2, leaf_script=True))
    # Of a derivation, only its first byte, the count of leaf hashes, is read.
    assert tap_reads(tap_map(leaf_hashes=2)) == (True, [1])
    assert tap_reads(tap_map()) == (False, [1])
finally:
    common.settings, constants.PSBT_MAX_INPUTS, constants.PSBT_MAX_SCRIPT_INPUTS = original

return_value.write(b'OK')
