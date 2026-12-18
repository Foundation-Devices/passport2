# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The SeedQR zoom shows the drawn code 5x5 modules at a time, to copy it by hand. Every
# block must match the full code as drawn on screen, for 12 and 24 words in both formats.
# The d-pad stops at the edges, and the blocks on the right and bottom edges show only the
# modules the code has.

import lvgl as lv
from display import Display
from data_codecs.qr_factory import make_qr_encoder
from data_codecs.qr_type import QRType
from passport import mem
from styles.colors import BLACK, WHITE
from views import QRCode
from views.qr_zoom import QRZoom

# BIP-39 test vectors.
WORDS_12 = 'legal winner thank year wave sausage worth useful legal winner thank yellow'.split()
WORDS_24 = ('legal winner thank year wave sausage worth useful legal winner thank year wave sausage '
            'worth useful legal winner thank year wave sausage worth title').split()

# The top-left 5x5 modules of the finder pattern every QR code starts with.
FINDER = ('11111', '10000', '10111', '10111', '10111')


def drawn(qrcode, x, y):
    # The full code's canvas is 1 bit per pixel after an 8-byte palette, and dark is 0.
    root = qrcode.lvgl_root
    w, h, n = root.get_content_width(), root.get_content_height(), qrcode.num_modules
    scale = min(w, h) // n
    px = (w - n * scale) // 2 + x * scale + scale // 2
    py = (h - n * scale) // 2 + y * scale + scale // 2
    return not mem.qrcode_buffer[8 + (w + 7) // 8 * py + px // 8] >> (7 - px % 8) & 1


def check(zoom, qrcode, col, row):
    n = qrcode.num_modules
    assert zoom.label.text == 'ABCDEF'[col] + str(row + 1), zoom.label.text
    shown = 0
    for i, cell in enumerate(zoom.cells):
        x, y = col * 5 + i % 5, row * 5 + i // 5
        if x < n and y < n:
            color = BLACK if drawn(qrcode, x, y) else WHITE
            assert not cell.has_flag(lv.obj.FLAG.HIDDEN), (col, row, i)
            assert cell.get_style_bg_color(0).full == color.full, (col, row, i)
            assert cell.get_style_border_color(0).full != color.full, (col, row, i)
            shown += 1
        else:
            assert cell.has_flag(lv.obj.FLAG.HIDDEN), (col, row, i)
    return shown


def walk(zoom, qrcode, blocks):
    # Row by row, going right then left, and one press past every edge.
    shown = {}
    for key in (lv.KEY.LEFT, lv.KEY.UP):
        zoom.on_key(key)
        assert (zoom.col, zoom.row) == (0, 0)
    for row in range(blocks):
        step = lv.KEY.RIGHT if row % 2 == 0 else lv.KEY.LEFT
        for i in range(blocks):
            col = i if row % 2 == 0 else blocks - 1 - i
            assert (zoom.col, zoom.row) == (col, row)
            shown[(col, row)] = check(zoom, qrcode, col, row)
            zoom.on_key(step)
        assert (zoom.col, zoom.row) == (col, row)
        zoom.on_key(lv.KEY.DOWN)
    assert zoom.row == blocks - 1
    return shown


def area(width, height):
    obj = lv.obj(lv.scr_act())
    obj.set_size(width, height)
    obj.set_style_pad_all(0, 0)
    obj.set_style_border_width(0, 0)
    return obj


Display()
# The QR area of the colour SeedQR page, and what mono, the smaller screen, leaves the zoom.
full, small = area(212, 225), area(202, 211)
try:
    for qr_type, words, size in ((QRType.SEED_QR, WORDS_12, 25),
                                 (QRType.SEED_QR, WORDS_24, 29),
                                 (QRType.COMPACT_SEED_QR, WORDS_12, 21),
                                 (QRType.COMPACT_SEED_QR, WORDS_24, 25)):
        qrcode = QRCode()
        qrcode.set_size(lv.pct(100), lv.pct(100))
        qrcode.mount(full)
        full.update_layout()
        encoder = make_qr_encoder(qr_type)
        encoder.encode(words)
        qrcode.update(encoder.next_part(), qr_type)
        assert qrcode.num_modules == size, (qr_type, len(words), qrcode.num_modules)

        zoom = QRZoom(qrcode)
        zoom.mount(small)
        small.update_layout()
        root = zoom.lvgl_root
        assert max(root.get_scroll_top(), root.get_scroll_bottom(), root.get_scroll_right()) <= 0

        for i, cell in enumerate(zoom.cells):
            dark = FINDER[i // 5][i % 5] == '1'
            assert cell.get_style_bg_color(0).full == (BLACK if dark else WHITE).full, i

        blocks = (size + 4) // 5
        shown = walk(zoom, qrcode, blocks)
        assert len(shown) == blocks * blocks
        assert sum(shown.values()) == size * size

        # 21 and 29 modules end with a block 1 or 4 modules wide.
        edge = size - 5 * (blocks - 1)
        assert shown[(blocks - 1, 0)] == shown[(0, blocks - 1)] == edge * 5
        assert shown[(blocks - 1, blocks - 1)] == edge * edge

        zoom.unmount()
        qrcode.unmount()
        assert qrcode.num_modules == 0
finally:
    full.delete()
    small.delete()

return_value.write(b'OK')
