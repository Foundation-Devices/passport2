# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#

import lvgl as lv
import passport
from styles.colors import BLACK, FD_BLUE, TEXT_GREY, VERY_LIGHT_GREY, WHITE, RED
from styles.local_style import LocalStyle
from styles.style import Stylize
from .view import View

# Define custom colors for the keypad
LIGHT_PINK = lv.color_hex(0xFFB6C1)
LIGHT_BLUE = lv.color_hex(0xADD8E6)

# The page can't scroll while the keys are being tested, so the whole keypad has to fit
# on the card. On mono that leaves 202 x 168 pixels under the header.
WIDTH = 210 if passport.IS_COLOR else 202
HEIGHT = 300
HALF_WIDTH = WIDTH // 2

TOP_MARGIN = 10 if passport.IS_COLOR else 4
NUMKEY_HGAP = 4
NUMKEY_VGAP = 1
KEY_WIDTH = 46
KEY_HEIGHT = 24 if passport.IS_COLOR else 22

Keys = [
    ['1', '2', '3'],
    ['4', '5', '6'],
    ['7', '8', '9'],
    ['*', '0', '#'],
]


PALETTE_WHITE = 0
PALETTE_BLACK = 1
PALETTE_DARK_GREY = 2
PALETTE_FD_BLUE = 3


def key_colors(pressed, released, is_color):
    '''Returns (border_width, border_color, bg_color, text_color) for a key that has
       been pressed and released the given number of times.'''
    if is_color:
        if pressed == 0:
            border = (1, TEXT_GREY)
        elif pressed % 2 == 1:
            border = (3, FD_BLUE)
        else:
            border = (3, RED)

        if released == 0:
            return border + (VERY_LIGHT_GREY, TEXT_GREY)
        elif released % 2 == 1:
            return border + (LIGHT_BLUE, WHITE)
        return border + (LIGHT_PINK, WHITE)

    # The mono palette maps the greys above to black, which hid the counts on black
    # keys. Here each release inverts the key, the text and border always contrast
    # with it, and each press toggles the border width.
    if released % 2 == 1:
        bg_color, text_color = BLACK, WHITE
    else:
        bg_color, text_color = WHITE, BLACK
    return (3 if pressed % 2 == 1 else 1, text_color, bg_color, text_color)


class Keypad(View):
    """Displays a keypad model with keys pressed"""

    def __init__(self):
        super().__init__()

        self.set_size(lv.pct(100), lv.pct(100))

        self.key_state = {
            '1': {'pressed': 0, 'released': 0, 'frame': None},
            '2': {'pressed': 0, 'released': 0, 'frame': None},
            '3': {'pressed': 0, 'released': 0, 'frame': None},
            '4': {'pressed': 0, 'released': 0, 'frame': None},
            '5': {'pressed': 0, 'released': 0, 'frame': None},
            '6': {'pressed': 0, 'released': 0, 'frame': None},
            '7': {'pressed': 0, 'released': 0, 'frame': None},
            '8': {'pressed': 0, 'released': 0, 'frame': None},
            '9': {'pressed': 0, 'released': 0, 'frame': None},
            '0': {'pressed': 0, 'released': 0, 'frame': None},
            '*': {'pressed': 0, 'released': 0, 'frame': None},
            '#': {'pressed': 0, 'released': 0, 'frame': None},
            'l': {'pressed': 0, 'released': 0, 'frame': None},
            'r': {'pressed': 0, 'released': 0, 'frame': None},
            'u': {'pressed': 0, 'released': 0, 'frame': None},
            'd': {'pressed': 0, 'released': 0, 'frame': None},
            'x': {'pressed': 0, 'released': 0, 'frame': None},
            'y': {'pressed': 0, 'released': 0, 'frame': None},
        }

        y = TOP_MARGIN
        self.add_key('u', HALF_WIDTH - KEY_WIDTH // 2, y)
        self.add_key('d', HALF_WIDTH - KEY_WIDTH // 2, y + NUMKEY_VGAP + KEY_HEIGHT * 2)
        self.add_key('l', HALF_WIDTH - KEY_WIDTH - NUMKEY_HGAP // 2,
                     y + (NUMKEY_VGAP + KEY_HEIGHT))
        self.add_key('r', HALF_WIDTH + NUMKEY_HGAP // 2,
                     y + (NUMKEY_VGAP + KEY_HEIGHT))
        self.add_key('x', HALF_WIDTH - 2 * KEY_WIDTH - 3 * NUMKEY_HGAP // 2, y + (NUMKEY_VGAP + KEY_HEIGHT))
        self.add_key('y', HALF_WIDTH + KEY_WIDTH + 3 * NUMKEY_HGAP // 2, y + (NUMKEY_VGAP + KEY_HEIGHT))

        y += NUMKEY_VGAP + (NUMKEY_VGAP + KEY_HEIGHT) * 2

        # Draw the Numeric keypad grid
        for row in range(len(Keys)):
            for col in range(len(Keys[row])):
                key = Keys[row][col]
                key_x = HALF_WIDTH + ((col - 1) * (KEY_WIDTH + NUMKEY_HGAP)) - KEY_WIDTH // 2
                key_y = y + row * (KEY_HEIGHT + NUMKEY_VGAP) + KEY_HEIGHT
                self.add_key(key, key_x, key_y)

    def add_key(self, key, key_x, key_y, small=False):
        from views import Label

        key_frame = View()
        key_frame.set_size(KEY_WIDTH if not small else KEY_WIDTH // 2, KEY_HEIGHT)
        key_frame.set_pos(key_x, key_y)
        key_frame.set_no_scroll()

        border_width, border_color, bg_color, text_color = key_colors(0, 0, passport.IS_COLOR)

        # Default style
        with Stylize(key_frame) as frame:
            frame.radius(4)
            frame.border_width(border_width)
            frame.border_color(border_color)
            frame.bg_color(bg_color)

        if key == '#':
            label = '##'
        else:
            label = key

        label = "{}: {}".format(label, self.key_state[key]['released'])
        key_label = Label(text=label, color=text_color)
        with Stylize(key_label) as label:
            label.align(lv.ALIGN.CENTER)
            label.text_align(lv.TEXT_ALIGN.CENTER)

        key_frame.add_child(key_label)

        # Save the views mapped by key so we can restyle them later
        # print('key={}'.format(key))
        self.key_state.get(key)['frame'] = key_frame
        self.key_state.get(key)['label'] = key_label

        self.add_child(key_frame)

    def update_key(self, key):
        key_state = self.key_state[key]
        if key_state is not None:
            border_width, border_color, bg_color, text_color = key_colors(
                key_state.get('pressed'), key_state.get('released'), passport.IS_COLOR)

            key_frame = key_state.get('frame')
            if key_frame is not None:
                with LocalStyle(key_frame) as style:
                    style.border_width(border_width)
                    style.border_color(border_color)
                    style.bg_color(bg_color)

            key_label = key_state.get('label')
            if key_label is not None:
                released_count = key_state.get('released')

                if key == '#':
                    label = '##'
                else:
                    label = key

                label = "{}: {}".format(label, released_count)
                key_label.set_text(label)

                with LocalStyle(key_label) as style:
                    style.text_color(text_color)

    def should_finish(self):
        all_were_pressed = True
        for key in self.key_state:
            if self.key_state[key]['released'] == 0:
                all_were_pressed = False

        # Allow pressing all multiple times, exit by pressing the enter key 5 times
        return all_were_pressed and self.key_state['y']['released'] >= 5

    def on_key(self, key, pressed):
        if key in self.key_state:
            # Increment counts on each event
            if pressed:
                self.key_state.get(key)['pressed'] += 1
            else:
                self.key_state.get(key)['released'] += 1

            self.update_key(key)
