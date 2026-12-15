# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

# A colour command that LVGL wraps onto the next line goes on there. Each text is drawn
# twice on a canvas, as written and with its wraps written out as line breaks, where
# every line opens the command again. The two must match pixel for pixel.

import lvgl as lv
from display import Display

W, H = 240, 120
TEXTS = (
    # A policy name on the registration prompt that wraps at its hyphen, right before
    # the escaped hash.
    ('Register FamilyWallet-',
     'Register #00bdcd FamilyWallet-##123456#?\n\n2 spending paths\nPassport required in 2',
     'Register #00bdcd FamilyWallet-#\n#00bdcd ##123456#?\n\n2 spending paths\nPassport required in 2'),
    # A word too long for a line breaks between letters: between the two halves of an
    # escaped hash, and right after one.
    ('WWWWWWWWWW', '#00bdcd WWWWWWWWWW##1234#? after', '#00bdcd WWWWWWWWWW#\n#00bdcd ##1234#? after'),
    ('WWWWWWWWWW#', '#00bdcd WWWWWWWWWW##1234#? after', '#00bdcd WWWWWWWWWW###\n#00bdcd 1234#? after'),
)


def draw(canvas, font, text, max_width, y):
    canvas.fill_bg(lv.color_white(), lv.OPA.COVER)
    dsc = lv.draw_label_dsc_t()
    dsc.init()
    dsc.color = lv.color_black()
    dsc.font = font
    dsc.flag = lv.TEXT_FLAG.RECOLOR
    canvas.draw_text(0, y, max_width, dsc, text)


def size(font, text, max_width):
    point = lv.point_t()
    lv.txt_get_size(point, text, font, 0, 0, max_width, lv.TEXT_FLAG.RECOLOR)
    return point.x, point.y


Display()
fonts = [font for font in (getattr(lv, 'font_montserrat_16', None), getattr(lv, 'font_montserrat_16_mono', None))
         if font is not None]
assert fonts
buffer = bytearray(W * H * lv.color_t.__SIZE__)
canvas = lv.canvas(lv.scr_act())
canvas.set_buffer(buffer, W, H, lv.img.CF.TRUE_COLOR)
try:
    for font in fonts:
        for fits, wrapped, lines in TEXTS:
            # Just too narrow for the next character after `fits`.
            max_width = lv.txt_get_width(fits, len(fits), font, 0, lv.TEXT_FLAG.NONE) + 1
            assert size(font, wrapped, max_width) == size(font, lines, max_width), wrapped
            # From the top, and with the first line above the canvas, which the drawer skips.
            for y in (0, -font.line_height - 1):
                draw(canvas, font, wrapped, max_width, y)
                expected = bytes(buffer)
                draw(canvas, font, lines, max_width, y)
                assert buffer == expected, (wrapped, y)
finally:
    canvas.delete()

return_value.write(b'OK')
