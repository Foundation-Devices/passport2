# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# verify_pin_task.py - Check the PIN with the secure element again while logged in

from uasyncio import sleep_ms
from pincodes import PinAttempt, BootloaderError, EPIN_AUTH_FAIL


async def verify_pin_task(on_done, pin):
    # Sleep at least 4ms which is the rate at which the background thread will run.
    await sleep_ms(4)

    # Its own attempt: common.pa must stay as the bootloader signed it, or the session loses the seed.
    check = PinAttempt()
    ok = False
    attempts_left = None
    error = None
    try:
        check.setup(pin)
        ok = check.login()
        attempts_left = check.attempts_left
    except BootloaderError as err:
        error = err
        # Of the failures, only a wrong PIN comes back with the attempts left.
        if err.args[1] == EPIN_AUTH_FAIL:
            attempts_left = check.attempts_left
    except Exception as err:
        error = err

    await on_done(ok, attempts_left, error)


def read_attempts_left():
    # common.pa doesn't count the wrong PINs given here.
    check = PinAttempt()
    try:
        check.setup(b'')
    except Exception:
        return None
    return check.attempts_left
