# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The review page of an output with a long OP_RETURN message shows on a heap that has room
# for only three more copies of the message: a review that makes more runs out of memory.

import gc

import common
import lvgl as lv
from display import Display
from flows.sign_psbt_common_flow import SignPsbtCommonFlow
from pages import LongTextPage
from psbt import psbtOutputProxy
from serializations import CTxOut
from uio import BytesIO

LINES = ['Line {} of a message that is much longer than most'.format(line) for line in range(100, 200)]
MESSAGE = '\n'.join(LINES)
# Room for the message and the page's other lines.
COPY = len(MESSAGE) + 512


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
        size = bytes([len(message) & 0xff, len(message) >> 8])
        self.outputs = [psbtOutputProxy(BytesIO(b'\x00'), 0)]
        self.output = CTxOut(0, b'\x6a\x4d' + size + message)

    def output_iter(self):
        yield 0, self.output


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
original = common.ui, common.settings
common.ui, common.settings = UI(), {}
parent = lv.obj(lv.scr_act())
parent.set_size(230, 220)
parent.set_flex_flow(lv.FLEX_FLOW.COLUMN)
held = taken = None
try:
    # The first page also imports what showing one needs.
    show(parent, Transaction(b'memo')).unmount()

    transaction = Transaction(MESSAGE.encode())
    # A page also needs small blocks, the largest of 0.6 KB.
    held = fragment_heap([768] * 48 + [COPY] * 3)
    # Garbage freed after the fill can leave another block a copy fits in: hold those too,
    # and give back three.
    taken = take_blocks(COPY)
    assert len(taken) >= 3, len(taken)
    for i in range(3):
        taken[i] = None
    page = show(parent, transaction)
    held = taken = None
    gc.collect()
    assert page.text.lvgl_root.get_text().endswith('\n' + MESSAGE)
    page.unmount()
finally:
    held = taken = None
    parent.delete()
    common.ui, common.settings = original

return_value.write(b'OK')
