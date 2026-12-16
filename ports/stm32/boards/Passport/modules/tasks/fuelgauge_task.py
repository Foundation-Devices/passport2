# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# fuelgauge_task.py - Task for updating the battery level in the UI by reading the fuel gauge

import lvgl as lv
from micropython import const
from passport import fuelgauge
from uasyncio import ThreadSafeFlag, create_task, sleep_ms
import common

# Battery design capacity. In mAh.
_DESIGN_CAPACITY = const(1200)

# A SoC value when battery level is considered low and the user has to be notified.
_LOW_BATTERY_THRESHOLD = const(5)

# A SoC value when battery level is considered extremely low and device is not functional.
_EXTREMELY_LOW_BATTERY_THRESHOLD = const(2)

# How often the battery is read even without an interrupt, e.g. after a swap on USB power.
_REFRESH_INTERVAL_MS = const(5000)

# Set from hard IRQs, possibly more than once before the task runs, so it must be a ThreadSafeFlag.
battery_changed = ThreadSafeFlag()


async def fuelgauge_task():
    '''
    Fuel Gauge task.

    This task monitors the battery using the Fuel Gauge IC.
    Re-reads the battery on each SOC_INT pulse, each charger change and every 5 seconds.

    Must be created after initializing LVGL as it updates the widgets on the
    first call of the task and subsequently on the interrupt handlers.

    TODO:
        - Update the UI with the SOC.
    '''

    from pages import ShutdownPage
    from utils import is_logged_in
    from styles.colors import COPPER

    # Initialize the fuelgauge module
    fuelgauge.init(_DESIGN_CAPACITY)

    present = fuelgauge.probe()
    if not present:
        # print('Fuel Gauge is not present')
        return

    if not fuelgauge.is_sealed():
        fuelgauge.seal()

    low_warning_shown = False

    # Register BAT_LOW and SOC_INT interrupt callback, the order is important
    # as we take priority on the BAT_LOW interrupt in order to shutdown the system.
    fuelgauge.bat_low_callback(bat_low_cb)
    fuelgauge.soc_int_callback(soc_int_cb)
    create_task(_refresh_timer())

    while True:
        try:
            # Assume 100% battery if it's not present
            soc = 100
            if fuelgauge.is_battery_detected():
                soc = fuelgauge.read_soc()
        except RuntimeError:
            # A failed read must not end the task: the next refresh tries again.
            await battery_changed.wait()
            continue
        # remaining_capacity = fuelgauge.read_remaining_capacity()
        # full_charge_capacity = fuelgauge.read_full_charge_capacity()
        # percent_remaining = int((remaining_capacity / full_charge_capacity) * 100)

        # print('SoC: {}%'.format(soc))
        # print('percent_remaining: {}%'.format(percent_remaining))
        # print('remaining_capacity: {}'.format(remaining_capacity))
        # print('full_charge_capacity: {}'.format(full_charge_capacity))

        common.ui.set_battery_level(soc)

        # If battery is too low, we avoid the doom loop of reboots by shutting down automatically
        if soc <= _EXTREMELY_LOW_BATTERY_THRESHOLD:
            common.system.shutdown()
        elif soc <= _LOW_BATTERY_THRESHOLD and not low_warning_shown and is_logged_in():
            low_warning_shown = True

            # Remember what the current page was
            last_active_page = common.ui.get_active_page()

            # Push the shutdown page and get back to the previous page if the shutdown was cancelled.
            await ShutdownPage(
                icon=lv.LARGE_ICON_ERROR,
                icon_color=COPPER,
                text='Battery low!\n\nShut down Passport now?').show()
            common.ui.pop_page(last_active_page)

        # Wait for a SOC_INT pulse, a charger change or the refresh timer.
        await battery_changed.wait()


async def _refresh_timer():
    while True:
        await sleep_ms(_REFRESH_INTERVAL_MS)
        battery_changed.set()


def bat_low_cb(_):
    '''
    '''

    pass


def soc_int_cb(pulse_width):
    '''
    Callback that is called from the Fuel Gauge interrupt handler.

    Provides pulse width in milliseconds of the interrupt pulse.
    '''

    battery_changed.set()
