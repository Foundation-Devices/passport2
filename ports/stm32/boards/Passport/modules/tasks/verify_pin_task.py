# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# verify_pin_task.py - Check the PIN with the secure element again while logged in

import common
from uasyncio import sleep_ms
from pincodes import PinAttempt


async def verify_pin_task(on_done, pin):
    # Sleep at least 4ms which is the rate at which the background thread will run.
    await sleep_ms(4)

    # Its own attempt: a wrong PIN must not end the session that common.pa holds.
    check = PinAttempt()
    # Kept if the secure element fails before it reports the attempts left.
    check.attempts_left = common.pa.attempts_left

    ok = False
    error = None
    try:
        check.setup(pin)
        ok = check.login()
    except Exception as err:
        error = err

    # Only the count goes back: the PIN page's warnings read it from the session.
    common.pa.attempts_left = check.attempts_left

    await on_done(ok, check.attempts_left, error)
