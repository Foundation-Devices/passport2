# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A large PSBT scanned from QR codes is copied to flash on a heap that a long session
# has left in small pieces, with no free block as large as the PSBT. A UR gives it as a
# bytearray over the decoder's buffer, and a plain QR code as a str.

import gc

import common
import uasyncio as asyncio
from errors import Error
from foundation import ur
from tasks import copy_psbt_to_external_flash_task
from ubinascii import b2a_base64, hexlify
from utils import Base64Writer, HexWriter

PSBT = b'psbt\xff' + bytes(range(256)) * 64
# As base64 it still fits in the largest UR Passport decodes.
TEXT = b2a_base64(PSBT)
SMALL = PSBT[:1000]


class MockFlash:
    # The flash, in RAM, allocated before the heap is fragmented. Writing allocates nothing.
    def __init__(self):
        self.data = bytearray(65536)

    def block_erase(self, address):
        for i in range(address, address + 65536):
            self.data[i] = 0xff

    def is_busy(self):
        return False

    def write(self, address, buf):
        self.data[address:address + len(buf)] = buf


def fragment_heap(holes, hole_size):
    # Fill the heap, leaving its free memory only in holes of hole_size bytes that can't
    # merge: every other block of a run is freed.
    gc.collect()
    blocks = [None] * (2 * holes)
    for i in range(len(blocks)):
        blocks[i] = bytearray(hole_size)
    ballast = [None] * 100000
    n = 0
    size = 1 << 20
    while size >= 16:
        while n < len(ballast):
            try:
                ballast[n] = bytearray(size)
            except MemoryError:
                break
            n += 1
        size //= 2
    for i in range(0, len(blocks), 2):
        blocks[i] = None
    gc.collect()
    return ballast, blocks


def take_blocks(size):
    taken = []
    while True:
        try:
            taken.append(bytearray(size))
        except MemoryError:
            return taken


def fits(size):
    try:
        bytearray(size)
        return True
    except MemoryError:
        return False


def copy(data):
    result = []

    async def on_done(*args):
        result.extend(args)

    asyncio.run(copy_psbt_to_external_flash_task(on_done, None, data, 0))
    return result


def check(result, psbt, encoder):
    length, output_encoder, error = result
    assert error is None, error
    assert length == len(psbt), length
    if encoder is None:
        assert output_encoder(b'x') == b'x'
    else:
        assert output_encoder is encoder, output_encoder
    assert flash.data[0:length] == psbt


flash = MockFlash()
original = common.sf
held = taken = None
try:
    common.sf = flash

    # The first run also imports what copying needs.
    check(copy(ur.new_psbt(SMALL).unwrap_psbt()), SMALL, None)

    # From a plain QR code, in hex or base64.
    check(copy(hexlify(SMALL).decode()), SMALL, HexWriter)
    check(copy(b2a_base64(SMALL).decode()), SMALL, Base64Writer)
    assert copy('not a psbt') == [0, None, Error.PSBT_INVALID]

    # From a psbt UR in binary, and a bytes UR in base64.
    for data, encoder in ((ur.new_psbt(PSBT).unwrap_psbt(), None),
                          (ur.new_bytes(TEXT).unwrap_bytes(), Base64Writer)):
        held = fragment_heap(64, 1024)
        # Garbage freed after the fill can leave a block the PSBT fits in: hold those too.
        taken = take_blocks(len(PSBT))
        assert not fits(len(PSBT))
        result = copy(data)
        held = taken = None
        gc.collect()
        check(result, PSBT, encoder)
finally:
    held = taken = None
    common.sf = original

return_value.write(b'OK')
