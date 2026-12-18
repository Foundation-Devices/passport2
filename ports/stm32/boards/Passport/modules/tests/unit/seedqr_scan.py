# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The SeedQR and Compact SeedQR that View Seed Words draws scan back to the seed: the
# modules on screen, fed to the camera's QR decoder, give the original entropy.
# test_unit.py sets ENTROPY, in hex.

import lvgl as lv
import trezorcrypto
from ubinascii import unhexlify
from data_codecs.qr_factory import make_qr_encoder, make_qr_decoder
from data_codecs.qr_type import QRType
from display import Display
from foundation import qr
from passport import mem
from views import QRCode

# Camera pixels per module, and the white border around the code, in modules.
_SCALE = 4
_QUIET = 4


def draw(area, qr_type, words):
    # As ShowQRPage does for a SeedQR.
    qrcode = QRCode()
    qrcode.set_size(lv.pct(100), lv.pct(100))
    qrcode.mount(area)
    area.update_layout()
    encoder = make_qr_encoder(qr_type)
    encoder.encode(words)
    qrcode.update(encoder.next_part(), qr_type)
    return qrcode


def scan(qrcode):
    # The canvas is 1 bit per pixel after an 8-byte palette, and dark is 0.
    n = mem.qrcode_modules_buffer[0]
    root = qrcode.lvgl_root
    w, h = root.get_content_width(), root.get_content_height()
    scale = min(w, h) // n
    left = (w - n * scale) // 2 + scale // 2
    top = (h - n * scale) // 2 + scale // 2

    side = (n + 2 * _QUIET) * _SCALE
    qr.init(side, side)
    frame = qr.framebuffer
    white = b'\xff' * side
    for y in range(side):
        frame[y * side:(y + 1) * side] = white
    for y in range(n):
        row = bytearray(white)
        py = top + y * scale
        for x in range(n):
            px = left + x * scale
            if not mem.qrcode_buffer[8 + (w + 7) // 8 * py + px // 8] >> (7 - px % 8) & 1:
                start = (_QUIET + x) * _SCALE
                row[start:start + _SCALE] = b'\x00' * _SCALE
        for i in range(_SCALE):
            start = ((_QUIET + y) * _SCALE + i) * side
            frame[start:start + side] = row
    return qr.scan()


entropy = unhexlify(ENTROPY)
words = trezorcrypto.bip39.from_data(entropy).split(' ')

Display()
# The QR area of the colour SeedQR page.
area = lv.obj(lv.scr_act())
area.set_size(212, 225)
area.set_style_pad_all(0, 0)
area.set_style_border_width(0, 0)
try:
    for qr_type in (QRType.COMPACT_SEED_QR, QRType.SEED_QR):
        qrcode = draw(area, qr_type, words)
        data = scan(qrcode)
        qrcode.unmount()
        assert data is not None, qr_type
        if qr_type == QRType.COMPACT_SEED_QR:
            assert data.encode() == entropy, data
        decoder = make_qr_decoder(qr_type)
        decoder.add_data(data)
        assert decoder.decode() == words, (qr_type, data)
finally:
    area.delete()

return_value.write(b'OK')
