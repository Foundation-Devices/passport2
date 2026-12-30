# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# When scanning a transaction or saving any file to microSD goes wrong, Passport says what
# to do, with what went wrong under Technical details. Other scans keep their page.

import common
import files
import flows
import microns
import os
import pages
import utils
import uasyncio as asyncio
import flows.scan_qr_flow as scan_module
from data_codecs.ur2_codec import UR2Decoder
from flows import flow as flow_module
from flows.sign_psbt_flow import SignPsbtFlow
from foundation import ur
from pages.scan_qr_page import QRScanResult

shown = []


class MockScanQRPage:
    result = None

    def __init__(self, **kwargs):
        pass

    async def show(self, **kwargs):
        return MockScanQRPage.result


class MockErrorPage:
    # Its right micron unless scripted.
    results = []

    def __init__(self, text=None, left_micron=None, right_micron=None, **kwargs):
        shown.append(('error', text, left_micron, right_micron))

    async def show(self, **kwargs):
        return MockErrorPage.results.pop(0) if MockErrorPage.results else True


class MockInsertMicroSDPage:
    # The user leaves without inserting a card.
    def __init__(self, left_micron=None):
        shown.append(('insert', left_micron))

    async def show(self):
        return False


class MockLongErrorPage:
    def __init__(self, text=None, **kwargs):
        shown.append(('long error', text))

    async def show(self, **kwargs):
        return True


class MockSuccessPage:
    def __init__(self, text=None, **kwargs):
        shown.append(('success', text))

    async def show(self, **kwargs):
        return True


class MockSpinnerPage:
    def __init__(self, text, **kwargs):
        shown.append(('progress', text))
        self.done = False

    async def show(self):
        while not self.done:
            await asyncio.sleep_ms(1)

    def set_result(self, result):
        self.done = True


class MockUI:
    def set_is_top_level(self, value):
        return True


class MockCardSlot:
    inserted = True
    card = 'first card'

    def __enter__(self):
        if not MockCardSlot.inserted:
            raise files.CardMissingError()
        return self

    def __exit__(self, *args):
        return False

    def card_id(self):
        return MockCardSlot.card

    def pick_filename(self, filename, path):
        return (SAVED, filename)


SAVED = '/tmp/sign_psbt_scan_save'
real_spinner_task = utils.spinner_task


async def quick_spinner_task(text, task, **kwargs):
    return await real_spinner_task(text, task, min_duration_ms=0, **kwargs)


def writer(*errors, take_out=False, swap=False):
    # Writes the start of a file and fails, as on a full card: once for each error.
    errors = list(errors)

    def write(filename):
        with open(filename, 'wb') as fd:
            if not errors:
                fd.write(b'whole')
                return
            fd.write(b'the start')
            if take_out:
                MockCardSlot.inserted = False
            if swap:
                # The other card has a file with the same name.
                MockCardSlot.card = 'other card'
            raise errors.pop(0)
    return write


async def save(**kwargs):
    shown.clear()
    result = await flows.SaveToMicroSDFlow(auto_prompt=True, **kwargs).run()
    try:
        with open(SAVED, 'rb') as fd:
            return result, fd.read()
    except OSError:
        return result, None


def reraise(e):
    raise e


def crypto_request():
    # A UR of a type signing doesn't take.
    request_cbor = b'\xa2\x01\xd8\x25\x50' + bytes(16) + b'\x03\xd9\x02\xd0\xf5'
    ur.encoder_start(ur.new_raw('crypto-request', request_cbor), 535)
    decoder = UR2Decoder()
    decoder.add_data(ur.encoder_next_part())
    return decoder.decode()


async def scan(result, flow=None):
    shown.clear()
    MockScanQRPage.result = result
    if flow is None:
        assert await flows.SignPsbtQRFlow().run() is False
    else:
        assert await flow.run() is None
    return shown


async def run_tests():
    replacements = [
        (scan_module, 'ScanQRPage', MockScanQRPage),
        (scan_module, 'ErrorPage', MockErrorPage),
        (scan_module, 'LongErrorPage', MockLongErrorPage),
        (pages, 'ErrorPage', MockErrorPage),
        (pages, 'InsertMicroSDPage', MockInsertMicroSDPage),
        (pages, 'SuccessPage', MockSuccessPage),
        (pages, 'SpinnerPage', MockSpinnerPage),
        (common, 'ui', MockUI()),
        (files, 'CardSlot', MockCardSlot),
        (utils, 'spinner_task', quick_spinner_task),
        (utils, 'ensure_folder_exists', lambda path: None),
        (flow_module, 'handle_fatal_error', reraise),
    ]
    originals = [(module, name, getattr(module, name)) for module, name, _ in replacements]

    try:
        for module, name, replacement in replacements:
            setattr(module, name, replacement)

        # Scanning a transaction.
        failed = QRScanResult(error=ValueError('Invalid checksum'))
        assert await scan(failed) == [('error', [
            "Couldn't read this QR code. Try again, or sign with a microSD card.",
            'Technical details\n\nInvalid checksum'], None, None)], shown
        assert await scan(QRScanResult(data=crypto_request())) == [('error', (
            "This QR code isn't a transaction. Scan the transaction QR code from your software wallet."),
            None, None)], shown
        assert await scan(QRScanResult()) == [('error', (
            'This QR code is empty. Scan the transaction QR code from your software wallet.'), None, None)], shown

        # Other scans.
        other = flows.ScanQRFlow(data_description='a Bitcoin address')
        assert await scan(failed, other) == [('long error', 'Unable to scan QR code.\n\nInvalid checksum')], shown

        # Saving a signed transaction: the error and the file name are the details, and
        # the page waits for the user. The part that was written is deleted.
        signed = {'filename': 'QR-part.psbt', 'progress_text': SignPsbtFlow.SAVING,
                  'failure_text': SignPsbtFlow.SAVE_FAILED, 'out_of_memory_text': SignPsbtFlow.SAVE_OUT_OF_MEMORY}
        saving = ('progress', 'Saving transaction to microSD')

        def not_saved(left_micron, right_micron):
            return ('error', ["Couldn't save the transaction to microSD. "
                              'Check the card is inserted and has space, then try again.',
                              'Technical details\n\nno space\nQR-part.psbt'], left_micron, right_micron)

        assert await save(write_fn=writer(OSError('no space')), **signed) == (None, None)
        assert shown == [saving, not_saved(None, microns.Checkmark)], shown

        # With another way out on the left, the right micron saves again. Either way, no
        # cut-off file stays.
        failed = not_saved(microns.ScanQR, microns.Retry)
        two_errors = writer(OSError('no space'), OSError('no space'))
        MockErrorPage.results = [True, False]
        assert await save(write_fn=two_errors, left_micron=microns.ScanQR, **signed) == (None, None)
        assert shown == [saving, failed] * 2, shown
        assert await save(write_fn=writer(OSError('no space')), left_micron=microns.ScanQR,
                          **signed) == (SAVED, b'whole')
        assert shown == [saving, failed, saving, ('success', 'Saved file as ' + SAVED)], shown

        # The way out is there without a card too.
        MockCardSlot.inserted = False
        assert (await save(write_fn=writer(), left_micron=microns.ScanQR, **signed))[0] is None
        assert shown == [('insert', microns.ScanQR)], shown
        assert (await save(write_fn=writer(), **signed))[0] is None
        assert shown == [('insert', microns.Back)], shown
        MockCardSlot.inserted = True

        # Out of memory: a restart would lose the signed transaction.
        assert await save(write_fn=writer(MemoryError('4004 bytes')), **signed) == (None, None)
        assert shown == [saving, ('error', [
            "Passport ran out of memory and couldn't save the transaction. Try again.",
            'Technical details\n\n4004 bytes\nQR-part.psbt'], None, microns.Checkmark)], shown

        # Out of memory, the card isn't to blame. An automatic backup waits for the user too.
        assert await save(filename='backup.7z', write_fn=writer(MemoryError('4004 bytes')),
                          success_text='backup', automatic=True) == (None, None)
        assert shown == [
            ('progress', 'Writing backup'),
            ('error', ["Passport ran out of memory and couldn't save the file. Restart Passport and try again.",
                       'Technical details\n\n4004 bytes\nbackup.7z'], None, microns.Checkmark),
        ], shown

        # Other saves name what they save. With the card taken out while writing, the part
        # that was written can't be deleted.
        assert await save(filename='backup.7z', write_fn=writer(OSError('no card'), take_out=True),
                          success_text='backup') == (None, b'the start')
        assert shown == [
            ('progress', 'Writing backup'),
            ('error', ["Couldn't save the backup to microSD. "
                       'Check the card is inserted and has space, then try again.',
                       'Technical details\n\nno card\nbackup.7z'], None, microns.Checkmark),
        ], shown
        MockCardSlot.inserted = True

        # On a card inserted in its place, a file with the same name isn't ours.
        assert await save(filename='backup.7z', write_fn=writer(OSError('no card'), swap=True),
                          success_text='backup') == (None, b'the start')

        assert await save(filename='backup.7z', data='backup', success_text='backup') == (SAVED, b'backup')
        assert shown == [('progress', 'Writing backup'), ('success', 'Saved backup as ' + SAVED)], shown

        return_value.write(b'OK')
    finally:
        for module, name, original in originals:
            setattr(module, name, original)
        MockCardSlot.inserted = True
        MockCardSlot.card = 'first card'
        MockErrorPage.results = []
        try:
            os.remove(SAVED)
        except OSError:
            pass


asyncio.run(run_tests())
