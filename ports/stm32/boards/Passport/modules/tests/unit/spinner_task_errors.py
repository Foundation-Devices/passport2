# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A background task that raises before it calls on_done closes its spinner, and the
# error reaches the caller instead of the spinner turning forever.

import uasyncio as asyncio

import common
import pages
from utils import spinner_task


class MockUI:
    def set_is_top_level(self, value):
        return True


class MockSpinner:
    shown = 0

    def __init__(self, text, **kwargs):
        self.done = False
        self.result = None

    async def show(self):
        MockSpinner.shown += 1
        while not self.done:
            await asyncio.sleep_ms(10)
        self.done = False
        return self.result

    def set_result(self, result):
        self.result = result
        self.done = True


async def fails_at_once(on_done):
    raise ValueError('task failed')


async def fails_later(on_done):
    await asyncio.sleep_ms(50)
    raise OSError(5)


async def succeeds(on_done, value):
    await asyncio.sleep_ms(20)
    await on_done(value, None)


async def raises(task, *args):
    try:
        await asyncio.wait_for(spinner_task('Working', task, args=args, min_duration_ms=0), 5)
    except asyncio.TimeoutError:
        raise AssertionError('the spinner never closed')
    except Exception as e:
        return e
    raise AssertionError('no error reached the caller')


async def run_tests():
    error = await raises(fails_at_once)
    assert isinstance(error, ValueError) and str(error) == 'task failed', repr(error)

    error = await raises(fails_later)
    assert isinstance(error, OSError), repr(error)

    # A task that finishes still returns its results.
    result = await asyncio.wait_for(spinner_task('Working', succeeds, args=['seed'], min_duration_ms=0), 5)
    assert result == ('seed', None), result
    assert MockSpinner.shown == 3, MockSpinner.shown


original_page, original_ui = pages.SpinnerPage, common.ui
try:
    pages.SpinnerPage, common.ui = MockSpinner, MockUI()
    asyncio.run(run_tests())
finally:
    pages.SpinnerPage, common.ui = original_page, original_ui

return_value.write(b'OK')
