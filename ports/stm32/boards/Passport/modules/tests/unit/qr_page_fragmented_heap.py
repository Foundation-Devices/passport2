# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A QR code page shows on a heap that a long session has left in small pieces, with the
# largest QR code Passport draws. The code is the same as on a fresh heap, and scans.

import gc

import common
import lvgl as lv
from data_codecs.qr_type import QRType
from display import Display
from foundation import qr
from pages import ShowQRPage
from passport import mem

# As many bytes as the largest version holds.
TEXT = ''.join(chr(ord('a') + i % 26) for i in range(425))
MODULES = 4 * mem.MAX_QR_VERSION + 17
CODE_SIZE = 1 + (MODULES * MODULES + 7) // 8

# Camera pixels per module, and the white border around the code, in modules.
SCALE = 4
QUIET = 4


class Settings:
    def get(self, key, default=None):
        return default


class UI:
    active_card_idx = 0

    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        pass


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


def show():
    page = ShowQRPage(qr_type=QRType.QR, qr_data=TEXT)
    page.mount(parent)
    parent.update_layout()
    # Without the page's timer: the test draws the frame.
    page.is_attached = lambda: True
    page.update()
    return page


def scan(qrcode):
    side = (MODULES + 2 * QUIET) * SCALE
    qr.init(side, side)
    frame = qr.framebuffer
    white = b'\xff' * side
    for y in range(side):
        frame[y * side:(y + 1) * side] = white
    for y in range(MODULES):
        row = bytearray(white)
        for x in range(MODULES):
            if qrcode.is_dark(x, y):
                start = (QUIET + x) * SCALE
                row[start:start + SCALE] = b'\x00' * SCALE
        for i in range(SCALE):
            start = ((QUIET + y) * SCALE + i) * side
            frame[start:start + side] = row
    return qr.scan()


saved = (common.ui, common.settings)
Display()
common.ui, common.settings = UI(), Settings()
parent = lv.obj(lv.scr_act())
# The space a page gets on the color screen.
parent.set_size(212, 229)
parent.set_style_pad_all(0, 0)
parent.set_style_border_width(0, 0)
held = taken = None
try:
    # The first page also imports what showing one needs.
    page = show()
    assert page.qrcode.num_modules == MODULES, page.qrcode.num_modules
    code = bytes(mem.qrcode_modules_buffer[:CODE_SIZE])
    page.unmount()
    page = None
    mem.qrcode_modules_buffer[0] = 0

    held = fragment_heap(64, 1024)
    # Garbage freed after the fill can leave a larger block: hold those too.
    taken = take_blocks(2048)
    assert not fits(2048)
    page = show()
    held = taken = None
    gc.collect()
    assert bytes(mem.qrcode_modules_buffer[:CODE_SIZE]) == code
    assert scan(page.qrcode) == TEXT
    page.unmount()
finally:
    held = taken = None
    parent.delete()
    common.ui, common.settings = saved

return_value.write(b'OK')
