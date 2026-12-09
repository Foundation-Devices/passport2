# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# BIP-174: a key appears at most once in each map. A PSBT that repeats one, in its
# globals, an input or an output, is refused rather than read as its last value.

from uio import BytesIO
from ustruct import pack

import common
from exceptions import FatalPSBTIssue
from psbt import psbtObject
from public_constants import (PSBT_GLOBAL_XPUB, PSBT_IN_BIP32_DERIVATION,
                              PSBT_IN_SIGHASH_TYPE, PSBT_IN_WITNESS_UTXO,
                              PSBT_OUT_BIP32_DERIVATION, PSBT_OUT_REDEEM_SCRIPT)
from serializations import CTxOut, ser_string


txin = (b'\x11' * 32) + pack('<I', 0) + b'\x00' + pack('<I', 0xffffffff)
txout = CTxOut(1000, b'\x00\x14' + b'\x22' * 20)
txn = pack('<i', 2) + b'\x01' + txin + b'\x01' + txout.serialize() + pack('<I', 0)

PUBKEY = b'\x02' + b'\x44' * 32
OTHER_PUBKEY = b'\x03' + b'\x44' * 32
PATH = pack('<III', 0x12345678, 84 | 0x80000000, 0)
XPUB = b'\x04\x88\xb2\x1e' + b'\x55' * 74


def key(key_type, data=b''):
    return bytes([key_type]) + data


def ser_map(fields):
    return b''.join(ser_string(k) + ser_string(v) for k, v in fields) + b'\x00'


def read(globals_=(), inp=(), out=()):
    data = b'psbt\xff' + ser_map(((b'\x00', txn),) + tuple(globals_))
    data += ser_map(inp) + ser_map(out)
    psbt = psbtObject.read_psbt(BytesIO(data))
    # Each input is read from the PSBT when a pass first needs it.
    psbt.inputs[0]
    return psbt


def refused(**maps):
    try:
        read(**maps)
    except FatalPSBTIssue:
        return True
    return False


UTXO = CTxOut(1000, b'\x00\x14' + b'\x33' * 20).serialize()
SMALLER_UTXO = CTxOut(1, b'\x00\x14' + b'\x33' * 20).serialize()

original_settings = common.settings
try:
    common.settings = {}

    # Different keys, of the same type or not, are fine.
    read(globals_=[(key(PSBT_GLOBAL_XPUB, XPUB), PATH), (b'\xfc\x01a', b''), (b'\xfc\x01b', b'')],
         inp=[(key(PSBT_IN_WITNESS_UTXO), UTXO),
              (key(PSBT_IN_BIP32_DERIVATION, PUBKEY), PATH),
              (key(PSBT_IN_BIP32_DERIVATION, OTHER_PUBKEY), PATH)],
         out=[(key(PSBT_OUT_BIP32_DERIVATION, PUBKEY), PATH),
              (key(PSBT_OUT_BIP32_DERIVATION, OTHER_PUBKEY), PATH)])

    # The same key twice, whether its values differ or not.
    assert refused(inp=[(key(PSBT_IN_WITNESS_UTXO), UTXO), (key(PSBT_IN_WITNESS_UTXO), SMALLER_UTXO)])
    assert refused(inp=[(key(PSBT_IN_WITNESS_UTXO), UTXO), (key(PSBT_IN_WITNESS_UTXO), UTXO)])
    assert refused(inp=[(key(PSBT_IN_SIGHASH_TYPE), pack('<I', 1)),
                        (key(PSBT_IN_SIGHASH_TYPE), pack('<I', 0))])
    assert refused(inp=[(key(PSBT_IN_BIP32_DERIVATION, PUBKEY), PATH),
                        (key(PSBT_IN_BIP32_DERIVATION, PUBKEY), PATH)])
    assert refused(inp=[(b'\xfc\x01a', b'1'), (b'\xfc\x01a', b'2')])

    assert refused(out=[(key(PSBT_OUT_REDEEM_SCRIPT), b'\x51'), (key(PSBT_OUT_REDEEM_SCRIPT), b'\x52')])
    assert refused(out=[(key(PSBT_OUT_BIP32_DERIVATION, PUBKEY), PATH),
                        (key(PSBT_OUT_BIP32_DERIVATION, PUBKEY), PATH)])
    assert refused(out=[(b'\xfc\x01a', b'1'), (b'\xfc\x01a', b'2')])

    assert refused(globals_=[(key(PSBT_GLOBAL_XPUB, XPUB), PATH), (key(PSBT_GLOBAL_XPUB, XPUB), PATH)])
    assert refused(globals_=[(b'\xfc\x01a', b'1'), (b'\xfc\x01a', b'2')])
    assert refused(globals_=[(b'\x00', txn)])
finally:
    common.settings = original_settings

return_value.write(b'OK')
