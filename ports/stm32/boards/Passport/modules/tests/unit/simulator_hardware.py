# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The simulator's stand-ins for Passport's hardware act as the firmware expects:
# machine.reset() stops the firmware, Change PIN takes the PINs as bytes, and a page
# that intercepts the keypad gets every key once, as an LVGL key code.

import common
import lvgl as lv
import machine
from display import Display
from passport_lv import Keypad
from pincodes import BootloaderError, EPIN_OLD_AUTH_FAIL, PinAttempt


# Erase Passport and the update flow end with machine.reset().
try:
    machine.reset()
except SystemExit:
    pass
else:
    raise AssertionError('machine.reset() returned')


class Settings:
    def __init__(self):
        self.current = {}

    def set(self, key, value, _save):
        self.current[key] = value

    def save(self, _now):
        pass


saved_settings = common.settings
common.settings = Settings()
try:
    pa = PinAttempt()

    # set_initial_pin_task passes the PIN as text.
    pa.change(new_pin='1234')
    assert common.settings.current['__pin__'] == '1234'

    # change_pin_task passes both PINs as bytes.
    pa.change(old_pin=b'1234', new_pin=b'56789')
    assert common.settings.current['__pin__'] == '56789'

    try:
        pa.change(old_pin=b'1234', new_pin=b'0000')
    except BootloaderError as err:
        assert err.args[1] == EPIN_OLD_AUTH_FAIL
    else:
        raise AssertionError('a wrong current PIN was accepted')
    assert common.settings.current['__pin__'] == '56789'
    # It uses up an attempt, and a PIN change gives them all back.
    assert common.settings.current['__attempts_left__'] == 20
    pa.change(old_pin=b'56789', new_pin=b'0000')
    assert common.settings.current['__attempts_left__'] == 21
finally:
    common.settings = saved_settings


# LVGL registers an input device only once a display exists.
Display()
received = []
keypad = Keypad()
keypad.set_key_cb(lambda key, pressed: received.append((key, pressed)))
driver = lv.indev_drv_t()
driver.init()
driver.type = lv.INDEV_TYPE.KEYPAD
driver.read_cb = Keypad.read_cb
indev = driver.register()
assert indev is not None
try:
    # The PIN page intercepts every key, as the keypad test and the QR page do.
    keypad.intercept_all(True)
    keys = [lv.KEY.UP, lv.KEY.BACKSPACE, ord('7'), lv.KEY.RIGHT]
    for key in keys:
        keypad.inject(key, True)
        keypad.inject(key, False)

    # LVGL reads one key every 30 ms.
    for _ in range(3 * 2 * len(keys) + 3):
        lv.tick_inc(10)
        lv.timer_handler()

    expected = []
    for key in keys:
        expected += [(key, True), (key, False)]
    assert received == expected, received
finally:
    keypad.intercept_all(False)
    indev.delete()

return_value.write(b'OK')
