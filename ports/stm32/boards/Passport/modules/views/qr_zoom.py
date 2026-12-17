# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# qr_zoom.py - One 5x5 block of a drawn QR code, large, to copy it by hand

import lvgl as lv
from micropython import const
from styles import Stylize
from styles.colors import BLACK, WHITE, MEDIUM_GREY, MICRON_GREY, NORMAL_TEXT
from views import View, Label, Container

_BLOCK = const(5)
_CELL = const(34)


class QRZoom(View):
    def __init__(self, qrcode):
        super().__init__(flex_flow=lv.FLEX_FLOW.COLUMN)
        self.qrcode = qrcode
        self.col = 0
        self.row = 0
        self.cells = []

        self.set_size(lv.pct(100), lv.pct(100))
        with Stylize(self) as default:
            default.flex_fill()
            default.flex_align(main=lv.FLEX_ALIGN.CENTER, cross=lv.FLEX_ALIGN.CENTER,
                               track=lv.FLEX_ALIGN.CENTER)
            default.pad_row(6)

        self.label = Label(color=NORMAL_TEXT)
        self.add_child(self.label)

    def mount(self, lvgl_parent):
        super().mount(lvgl_parent)

        grid = Container(self.lvgl_root)
        grid.set_size(_BLOCK * _CELL, _BLOCK * _CELL)
        for i in range(_BLOCK * _BLOCK):
            cell = lv.obj(grid)
            cell.remove_style_all()
            cell.set_size(_CELL, _CELL)
            cell.set_pos(i % _BLOCK * _CELL, i // _BLOCK * _CELL)
            cell.set_style_bg_opa(lv.OPA.COVER, 0)
            cell.set_style_border_width(1, 0)
            self.cells.append(cell)

        self.draw()
        return self.lvgl_root

    def unmount(self):
        super().unmount()
        self.cells = []

    def on_key(self, key):
        col, row = self.col, self.row
        if key == lv.KEY.LEFT:
            col -= 1
        elif key == lv.KEY.RIGHT:
            col += 1
        elif key == lv.KEY.UP:
            row -= 1
        elif key == lv.KEY.DOWN:
            row += 1

        last = (self.qrcode.num_modules - 1) // _BLOCK
        if (col, row) != (self.col, self.row) and 0 <= col <= last and 0 <= row <= last:
            self.col, self.row = col, row
            self.draw()

    def draw(self):
        size = self.qrcode.num_modules
        self.label.set_text('{}{}'.format(chr(ord('A') + self.col), self.row + 1))
        for i, cell in enumerate(self.cells):
            x = self.col * _BLOCK + i % _BLOCK
            y = self.row * _BLOCK + i // _BLOCK
            if x >= size or y >= size:
                cell.add_flag(lv.obj.FLAG.HIDDEN)
                continue

            dark = self.qrcode.is_dark(x, y)
            cell.set_style_bg_color(BLACK if dark else WHITE, 0)
            # Grey on colour. Mono has only black and white, and these two greys become
            # the colour a line needs to show on its module.
            cell.set_style_border_color(MICRON_GREY if dark else MEDIUM_GREY, 0)
            cell.clear_flag(lv.obj.FLAG.HIDDEN)
