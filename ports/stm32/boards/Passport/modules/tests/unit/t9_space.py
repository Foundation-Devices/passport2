# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A space ends the letter before it, so the same letter's key pressed after the space
# starts a new letter instead of cycling the space.

from display import Display
from keys import KEY_0, KEY_3
from t9 import T9
from utils import InputMode


def test_t9_space():
    t9 = T9(mode=InputMode.UPPER_ALPHA)
    try:
        for key in (KEY_3, KEY_0, KEY_3):
            t9.on_key(key)
        assert t9.get_text() == 'D D', t9.get_text()
        t9.on_key(KEY_3)
        assert t9.get_text() == 'D E', t9.get_text()
    finally:
        t9.cancel_timer()


Display()
test_t9_space()
return_value.write(b'OK')
