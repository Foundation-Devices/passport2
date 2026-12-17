# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Delete ends the letter being typed. The next key starts at its first letter and cycles
# from there, whatever letter the deleted one had reached.

import lvgl as lv
from display import Display
from keys import KEY_2, KEY_3
from t9 import T9
from utils import InputMode


def test_t9_delete():
    t9 = T9(mode=InputMode.UPPER_ALPHA)
    try:
        for key in (KEY_2, KEY_2, lv.KEY.BACKSPACE, KEY_3):
            t9.on_key(key)
        assert t9.get_text() == 'D', t9.get_text()
        t9.on_key(KEY_3)
        assert t9.get_text() == 'E', t9.get_text()
    finally:
        t9.cancel_timer()


Display()
test_t9_delete()
return_value.write(b'OK')
