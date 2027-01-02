# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# auto_shutdown_task.py

from uasyncio import sleep_ms
import utime
import common
import passport
from utils import get_screen_brightness, has_seed


async def auto_shutdown_task():
    if passport.IS_SIMULATOR:
        return

    import qalog
    dimmed = False

    common.last_interaction_time = utime.ticks_ms()

    while True:
        await sleep_ms(1000)

        # Get timeout in seconds, and the time since the last interaction in ms
        minutes = 5 if has_seed() else 10
        timeout = common.settings.get('shutdown_timeout', minutes * 60)
        # ticks_ms() wraps around after 12.4 days, so a plain subtraction can go negative.
        idle = utime.ticks_diff(utime.ticks_ms(), common.last_interaction_time)

        # Dim screen for 30s before shutdown
        if timeout > 0 and idle >= (timeout - 30) * 1000:
            common.display.set_brightness(2)
            if not dimmed:
                qalog.log('IDLE', 'dimmed after {} ms, timeout {} s'.format(idle, timeout))
            dimmed = True
        else:
            dimmed = False

        # Shut down if last interaction is longer than (timeout) seconds ago
        if timeout > 0 and idle >= timeout * 1000:
            qalog.log('IDLE', 'shutting down after {} ms, timeout {} s'.format(idle, timeout))
            qalog.flush()
            common.system.shutdown()
