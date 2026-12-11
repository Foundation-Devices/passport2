# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# spi_flash_qa_flow.py - QA only: exercise the Rust SPI flash driver without installing anything

import machine
import utime
from micropython import const
from uasyncio import sleep_ms
from files import CardSlot
from flows import Flow, UpdateFirmwareFlow
from pages import LongTextPage, ProgressPage, QuestionPage
from tasks import copy_firmware_to_spi_flash_task
from utils import start_task

_PAGE = const(256)
_SECTOR = const(4096)
_KB = const(1024)
_MB = const(1048576)
_SMALL = const(32)
# SPI4 runs from PCLK2, 120 MHz. All four are under SPI4's 90 MHz master limit.
_PRESCALERS = (16, 8, 4, 2)


class _SkipPageZero:
    # Page 0 holds the hash that asks the bootloader to install the update.
    def __init__(self, flash):
        self.flash = flash
        self.sector_erase = flash.sector_erase
        self.is_busy = flash.is_busy

    def write(self, address, buf):
        if address >= _PAGE:
            self.flash.write(address, buf)


def _phase(on_progress, low, high):
    return lambda percent: on_progress(low + percent * (high - low) // 100)


def _first_difference(a, b):
    i = 0
    while a[i] == b[i]:
        i += 1
    return i


async def compare_with_file(flash, path, size, on_progress):
    page = bytearray(_PAGE)
    flash.read(0, page)
    if page != b'\xff' * _PAGE:
        return 'Page 0 is not blank'
    want = bytearray(_SECTOR)
    got = bytearray(_SECTOR)
    offset = 0
    with CardSlot():
        with open(path, 'rb') as fp:
            while offset < size:
                n = fp.readinto(want)
                if not n:
                    return 'File ended at {}'.format(offset)
                flash.read(_PAGE + offset, memoryview(got)[:n])
                if not ((got == want) if n == _SECTOR else (got[:n] == want[:n])):
                    return 'Mismatch at 0x{:x}'.format(_PAGE + offset + _first_difference(got, want))
                offset += n
                on_progress(offset * 100 // size)
                await sleep_ms(0)
    return None


async def erase_update_area(flash, size, on_progress):
    end = _PAGE + size
    for address in range(0, end, _SECTOR):
        flash.sector_erase(address)
        while flash.is_busy():
            await sleep_ms(1)
        on_progress(address * 100 // end)


def _small_reads(read):
    # 256 reads of 32 bytes, like a PSBT parse: (us per read, failed reads)
    buf = bytearray(_SMALL)
    failed = 0
    start = utime.ticks_us()
    for i in range(256):
        try:
            read(_PAGE + i * _SMALL, buf)
        except Exception:
            failed += 1
    return utime.ticks_diff(utime.ticks_us(), start) // 256, failed


async def clock_test(flash, start, length, on_progress):
    # Reads only. Each 1 KB is read at /16 for reference, then raw and redundant at
    # every prescaler. Per prescaler: us raw, us redundant, bad bytes raw, bad bytes
    # redundant, failed reads raw, failed reads redundant.
    stats = {p: [0] * 6 for p in _PRESCALERS}
    ref = bytearray(_KB)
    got = bytearray(_KB)
    chunks = length // _KB
    erased = 0
    small = {}
    try:
        for chunk in range(chunks):
            address = start + chunk * _KB
            flash.set_prescaler(16)
            flash.read_raw(address, ref)
            if ref == b'\xff' * _KB:
                erased += 1
            for p in _PRESCALERS:
                s = stats[p]
                flash.set_prescaler(p)
                for i, read in ((0, flash.read_raw), (1, flash.read)):
                    t = utime.ticks_us()
                    try:
                        read(address, got)
                        bad = got != ref
                    except Exception:
                        s[4 + i] += 1
                        bad = False
                    s[i] += utime.ticks_diff(utime.ticks_us(), t)
                    if bad:
                        s[2 + i] += sum(1 for j in range(_KB) if got[j] != ref[j])
            if chunk % 16 == 0:
                on_progress(chunk * 100 // chunks)
                await sleep_ms(0)
        for p in _PRESCALERS:
            flash.set_prescaler(p)
            small[p] = _small_reads(flash.read)
    finally:
        flash.set_prescaler(16)

    lines = ['{} KB from 0x{:x}, {} KB erased.'.format(chunks, start, erased),
             'prescaler MHz: ms/MB raw, redundant; 32 B read us; bad bytes raw, redundant; '
             'failed reads raw, redundant, 32 B']
    for p in _PRESCALERS:
        s = stats[p]
        lines.append('/{} {}: {}, {}; {}; {}, {}; {}, {}, {}'.format(
            p, 120 / p, s[0] // 1000 * _MB // length, s[1] // 1000 * _MB // length, small[p][0],
            s[2], s[3], s[4], s[5], small[p][1]))
    return lines


async def _finish(title, lines):
    text = '\n'.join([title] + lines)
    print(text)
    try:
        with CardSlot():
            with open(CardSlot.get_sd_root() + '/spi-flash-qa.txt', 'a') as fp:
                fp.write(text + '\n\n')
        lines.append('Saved to spi-flash-qa.txt.')
    except Exception as e:
        lines.append('Not saved: {}'.format(e))
    lines.append('Passport restarts now, so that the Python driver gets SPI4 back.')
    await LongTextPage(text='\n\n'.join([title] + lines), centered=False, left_micron=None).show()
    machine.reset()


class DryRunUpdateFlow(UpdateFirmwareFlow):
    # The real update flow up to the copy, which goes through the Rust driver
    # without page 0, so nothing is installed.
    async def copy_to_flash(self):
        import common
        from foundation import flash

        common.ui.set_is_top_level(False)
        self.progress_page = ProgressPage(text='Dry run: copying', left_micron=None, right_micron=None)
        python_sf = common.sf
        common.sf = _SkipPageZero(flash)
        start = utime.ticks_ms()
        try:
            start_task(copy_firmware_to_spi_flash_task(
                self.update_file_path, self.size, self.update_header, self.update_digest,
                self.progress_page.set_progress, self.on_done))
            copied = await self.progress_page.show()
        finally:
            common.sf = python_sf
        self.times = [utime.ticks_diff(utime.ticks_ms(), start)]
        self.lines = []

        self.progress_page = ProgressPage(text='Dry run: checking', left_micron=None, right_micron=None)
        start_task(self.check_and_erase(flash, copied))
        passed = await self.progress_page.show()
        self.lines.insert(0, '{}. Copy, check, erase: {} ms'.format(
            'Passed' if passed else 'Failed', ', '.join(str(t) for t in self.times)))
        await _finish('Dry-run update', self.lines)

    async def check_and_erase(self, flash, copied):
        progress = self.progress_page.set_progress
        error = None if copied else 'Copy failed: {}'.format(self.error_message or self.error)
        start = utime.ticks_ms()
        try:
            if error is None:
                error = await compare_with_file(flash, self.update_file_path, self.size, _phase(progress, 0, 40))
        except Exception as e:
            error = 'Check error: {}'.format(e)
        self.times.append(utime.ticks_diff(utime.ticks_ms(), start))

        # The copied image is the test data: the clock test only reads.
        if error is None:
            try:
                self.lines = await clock_test(flash, _PAGE, min(self.size, _MB) // _KB * _KB,
                                              _phase(progress, 40, 80))
            except Exception as e:
                self.lines = ['Clock test error: {}'.format(e)]

        start = utime.ticks_ms()
        try:
            await erase_update_area(flash, self.size, _phase(progress, 80, 100))
        except Exception as e:
            error = error or 'Erase error: {}'.format(e)
        self.times.append(utime.ticks_diff(utime.ticks_ms(), start))
        if error:
            self.lines.insert(0, error)
        self.progress_page.set_result(error is None)


class FlashClockTestFlow(Flow):
    def __init__(self):
        super().__init__(initial_state=self.confirm, name='FlashClockTestFlow')

    async def confirm(self):
        if not await QuestionPage(text='Read 1 MB of SPI flash at 7.5 to 60 MHz? Reads only.').show():
            self.set_result(False)
            return
        import common
        common.ui.set_is_top_level(False)
        self.lines = None
        self.progress_page = ProgressPage(text='Flash clock test', left_micron=None, right_micron=None)
        start_task(self.test())
        await self.progress_page.show()
        await _finish('Flash clock test', self.lines)

    async def test(self):
        from common import sf
        from foundation import flash

        try:
            # Before the Rust driver takes SPI4.
            us, failed = _small_reads(sf.read)
            self.lines = await clock_test(flash, _PAGE, _MB, self.progress_page.set_progress)
            self.lines.insert(0, 'Python driver: 32 B read {} us, {} failed.'.format(us, failed))
        except Exception as e:
            self.lines = ['Error: {}'.format(e)]
        self.progress_page.set_result(True)
