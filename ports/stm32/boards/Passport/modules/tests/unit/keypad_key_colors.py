# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# On mono, the keypad test drew its keys and their counts both in black, so no count
# could be read. Every key state must keep its text and border visible on its
# background, and every press and release must change how the key looks.

import lvgl as lv
import passport
from display import Display
from styles.colors import BLACK, WHITE
from views import Keypad
from views.keypad import key_colors


def full(colors):
    width, border, bg, text = colors
    return (width, border.full, bg.full, text.full)


# A key's states as the test goes through them: press, release, press, release, ...
STATES = [(0, 0), (1, 0), (1, 1), (2, 1), (2, 2), (3, 2), (3, 3)]

# Mono has only black and white: the text and border take the other one.
for pressed, released in STATES:
    width, border, bg, text = full(key_colors(pressed, released, False))
    assert bg in (BLACK.full, WHITE.full), (pressed, released)
    assert text != bg and border != bg, (pressed, released)

for is_color in (True, False):
    looks = [full(key_colors(pressed, released, is_color)) for pressed, released in STATES]
    for before, after in zip(looks, looks[1:]):
        assert before != after, (is_color, before)

# The keypad applies the same colours when it draws a key and after each event.
Display()
parent = lv.obj(lv.scr_act())
keypad = Keypad()
keypad.mount(parent)
try:
    state = keypad.key_state['5']
    for pressed, released in STATES:
        if (pressed, released) != (0, 0):
            keypad.on_key('5', pressed > released)
        width, border, bg, text = full(key_colors(pressed, released, passport.IS_COLOR))
        frame = state['frame'].lvgl_root
        assert frame.get_style_border_width(0) == width, (pressed, released)
        assert frame.get_style_border_color(0).full == border, (pressed, released)
        assert frame.get_style_bg_color(0).full == bg, (pressed, released)
        assert state['label'].lvgl_root.get_style_text_color(0).full == text, (pressed, released)
finally:
    keypad.unmount()
    parent.delete()

return_value.write(b'OK')
