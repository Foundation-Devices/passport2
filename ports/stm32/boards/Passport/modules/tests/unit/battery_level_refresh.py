# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The battery level is read again when the charger changes, every 5 seconds, and after
# every fuel gauge pulse however many arrive before the task runs.

import sys

import common
import passport
import uasyncio as asyncio


class Flag:
    # ThreadSafeFlag can't be awaited here: this unix port only polls file descriptors.
    def __init__(self):
        self.event = asyncio.Event()

    def set(self):
        self.event.set()

    async def wait(self):
        await self.event.wait()
        self.event.clear()


class FuelGauge:
    def __init__(self):
        self.soc = 100
        self.soc_reads = 0
        self.fail_next_read = False

    def init(self, design_capacity):
        pass

    def probe(self):
        return True

    def is_sealed(self):
        return True

    def bat_low_callback(self, callback):
        pass

    def soc_int_callback(self, callback):
        pass

    def is_battery_detected(self):
        return True

    def read_soc(self):
        self.soc_reads += 1
        if self.fail_next_read:
            self.fail_next_read = False
            raise RuntimeError('Could not read Fuel Gauge value')
        return self.soc

    def read_volt(self):
        return 3800

    def read_temp(self):
        return 2980


class UI:
    def __init__(self):
        self.levels = []

    def set_battery_level(self, percent):
        self.levels.append(percent)


class Clock:
    # Stands in for the task's sleep_ms, so the test decides when the time has passed.
    def __init__(self):
        self.requested = []
        self.elapsed = asyncio.Event()

    async def sleep_ms(self, ms):
        self.requested.append(ms)
        await self.elapsed.wait()
        self.elapsed.clear()


async def settle():
    for _ in range(4):
        await asyncio.sleep_ms(0)


async def run_tests(gauge, fuelgauge, charge_monitor):
    ui = UI()
    clock = Clock()
    original_ui = common.ui
    original_sleep_ms = getattr(fuelgauge, 'sleep_ms', None)
    common.ui = ui
    fuelgauge.sleep_ms = clock.sleep_ms
    task = asyncio.create_task(fuelgauge.fuelgauge_task())
    try:
        await settle()
        assert ui.levels[-1] == 100

        # A battery swapped on USB power: the gauge sends no pulse, but the charger changes.
        gauge.soc = 40
        charge_monitor.chg_stat_b_int_cb(None)
        await settle()
        assert ui.levels[-1] == 40, ui.levels

        # Two pulses before the task runs again give one read, and later pulses still work.
        gauge.soc = 30
        reads = gauge.soc_reads
        fuelgauge.soc_int_cb(1)
        fuelgauge.soc_int_cb(1)
        await settle()
        assert ui.levels[-1] == 30, ui.levels
        assert gauge.soc_reads == reads + 1

        gauge.soc = 25
        fuelgauge.soc_int_cb(1)
        await settle()
        assert ui.levels[-1] == 25, ui.levels

        # A failed read keeps the last level, and the task carries on.
        gauge.fail_next_read = True
        fuelgauge.soc_int_cb(1)
        await settle()
        assert ui.levels[-1] == 25, ui.levels

        # With no interrupt at all, the gauge is read again after 5 seconds.
        gauge.soc = 20
        clock.elapsed.set()
        await settle()
        assert clock.requested[0] == 5000, clock.requested
        assert ui.levels[-1] == 20, ui.levels

        return_value.write(b'OK')
    finally:
        task.cancel()
        common.ui = original_ui
        fuelgauge.sleep_ms = original_sleep_ms
        charge_monitor.disable_isr = False


# Import the tasks as a Passport with a fuel gauge would.
original_flag = asyncio.ThreadSafeFlag
asyncio.ThreadSafeFlag = Flag
passport.HAS_FUEL_GAUGE = True
gauge = FuelGauge()
passport.fuelgauge = gauge
try:
    import tasks

    asyncio.run(run_tests(gauge, sys.modules['tasks.fuelgauge_task'],
                          sys.modules['tasks.charge_monitor_task']))
finally:
    asyncio.ThreadSafeFlag = original_flag
    passport.HAS_FUEL_GAUGE = False
    del passport.fuelgauge
