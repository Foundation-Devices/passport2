# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The review page of an output with a long OP_RETURN message shows on a heap that has room
# for only two copies of the message, one of them the output's script. A review that needs
# more runs out of memory. Reading the output from flash again, as going back to its page does,
# needs room for one. The later pages skip its script, and signing and saving read it in small
# pieces, so they need no room for it at all.

import gc

import common
import lvgl as lv
from display import Display
from flows.sign_psbt_common_flow import SignPsbtCommonFlow
from foundation import flash
from pages import LongTextPage
from psbt import psbtObject, psbtOutputProxy
from serializations import CTxOut
from sffile import SFFile
from trezorcrypto import sha256
from ubinascii import hexlify
from uio import BytesIO
from utils import HexWriter

LINES = ['Line {} of a message that is much longer than most'.format(line) for line in range(100, 200)]
MESSAGE = '\n'.join(LINES)
# Room for the message and the page's other lines.
COPY = len(MESSAGE) + 512
START = 0x700000


class UI:
    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        pass


class Transaction:
    active_policy = None
    fee_is_verified = True
    self_send = False
    warnings = ()

    def __init__(self, message):
        self.outputs = [psbtOutputProxy(BytesIO(b'\x00'), 0)]
        self.message = message

    def output(self):
        # With a script of its own, as when it's read from the PSBT.
        return CTxOut(0, b'\x6a\x4d' + bytes([len(self.message) & 0xff, len(self.message) >> 8]) + self.message)

    def output_iter(self, scripts=None):
        yield 0, self.output()


def fragment_heap(sizes):
    # Fill the heap, leaving its free memory only in holes of these sizes, which can't
    # merge: a block stays between each two.
    gc.collect()
    holes = [None] * len(sizes)
    walls = [None] * len(sizes)
    for i, size in enumerate(sizes):
        holes[i] = bytearray(size)
        walls[i] = bytearray(size)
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
    for i in range(len(holes)):
        holes[i] = None
    gc.collect()
    return ballast, walls


def take_blocks(size):
    taken = []
    while True:
        try:
            taken.append(bytearray(size))
        except MemoryError:
            return taken


def leave_room_for(copies):
    # A page also needs small blocks, the largest of 0.6 KB.
    held = fragment_heap([768] * 48 + [COPY] * copies)
    # Garbage freed after the fill can leave another block a copy fits in: hold those too,
    # and give back as many as asked for.
    taken = take_blocks(COPY)
    assert len(taken) >= copies, len(taken)
    for i in range(copies):
        taken[i] = None
    return held, taken


class File:
    # Keeps what is written as its size and hash.
    def __init__(self):
        self.size = 0
        self.hash = sha256()

    def write(self, data):
        self.size += len(data)
        self.hash.update(data)


def show(parent, transaction):
    # The first review page, as the flow shows it.
    flow = SignPsbtCommonFlow(0)
    flow.psbt = transaction
    pages = flow.review_pages()
    text, margins = next(pages)
    gc.collect()
    page = LongTextPage(text=text, centered=True, card_header={'title': flow.header}, margins=margins,
                        require_scroll_to_end=True)
    page.mount(parent)
    page.lvgl_root.update_layout()
    return page


Display()
original = common.ui, common.settings, common.sf
common.ui, common.settings, common.sf = UI(), {}, flash
parent = lv.obj(lv.scr_act())
parent.set_size(230, 220)
parent.set_flex_flow(lv.FLEX_FLOW.COLUMN)
held = None
try:
    # The first page also imports what showing one needs.
    show(parent, Transaction(b'memo')).unmount()

    transaction = Transaction(MESSAGE.encode())
    held = leave_room_for(2)
    page = show(parent, transaction)
    held = None
    gc.collect()
    assert page.text.lvgl_root.get_text() == MESSAGE
    page.unmount()
    page = None

    # The PSBT is in flash.
    output = transaction.output().serialize()
    for start in range(0, len(output), 4096):
        flash.sector_erase(START + start)
        flash.wait_done()
    for start in range(0, len(output), 256):
        flash.write(START + start, output[start:start + 256])
        flash.wait_done()
    psbt = psbtObject()
    psbt.fd = SFFile(START, length=len(output), max_size=None)
    psbt.vout_start, psbt.num_outputs = 0, 1
    held = leave_room_for(1)
    for _, txout in psbt.output_iter():
        pass
    held = None
    gc.collect()
    assert txout.serialize() == output
    txout = None

    file = File()
    writer = HexWriter(file)
    held = leave_room_for(0)
    skipped = [txout.scriptPubKey for _, txout in psbt.output_iter([False])]
    at_end = psbt.fd.is_eof()
    copied = [index for index, _ in psbt.copy_outputs(writer.write)]
    held = None
    gc.collect()
    assert skipped == [None] and at_end
    assert copied == [0] and psbt.fd.is_eof()
    assert writer.tell() == len(output) and file.size == 2 * len(output), (writer.tell(), file.size)
    assert file.hash.digest() == sha256(hexlify(output)).digest()
    assert writer.checksum.digest() == sha256(output).digest()
finally:
    held = None
    parent.delete()
    common.ui, common.settings, common.sf = original

return_value.write(b'OK')
