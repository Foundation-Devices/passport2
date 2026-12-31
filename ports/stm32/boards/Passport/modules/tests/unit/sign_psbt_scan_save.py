# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# When scanning a transaction or saving it to microSD goes wrong, signing says what to
# do, with what went wrong under Technical details. Other scans and saves keep their pages.

import files
import flows
import microns
import pages
import psbt_display
import utils
import uasyncio as asyncio
import flows.scan_qr_flow as scan_module
from data_codecs.ur2_codec import UR2Decoder
from errors import Error
from flows import flow as flow_module
from flows.sign_psbt_flow import SignPsbtFlow
from foundation import ur
from pages.scan_qr_page import QRScanResult

shown = []
write_error = OSError(28)


class MockScanQRPage:
    result = None

    def __init__(self, **kwargs):
        pass

    async def show(self, **kwargs):
        return MockScanQRPage.result


class MockErrorPage:
    def __init__(self, text=None, right_micron=None, **kwargs):
        shown.append(('error', text, right_micron))

    async def show(self, **kwargs):
        return True


class MockLongErrorPage:
    def __init__(self, text=None, **kwargs):
        shown.append(('long error', text))

    async def show(self, **kwargs):
        return True


class MockCardSlot:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def pick_filename(self, filename, path):
        return ('/sd/{}'.format(filename), filename)


async def mock_spinner_task(text, task, args=(), show_progress=False):
    # Runs the task, whose write fails.
    shown.append(('progress', text))
    results = []

    async def on_done(error):
        results.append(error)

    def write_fn(filename):
        raise write_error

    await task(on_done, args[0], write_fn)
    assert len(results) == 1, results
    return results[0]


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
    global write_error

    replacements = [
        (scan_module, 'ScanQRPage', MockScanQRPage),
        (scan_module, 'ErrorPage', MockErrorPage),
        (scan_module, 'LongErrorPage', MockLongErrorPage),
        (pages, 'ErrorPage', MockErrorPage),
        (files, 'CardSlot', MockCardSlot),
        (utils, 'spinner_task', mock_spinner_task),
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
            'Technical details\n\nInvalid checksum'], None)], shown
        assert await scan(QRScanResult(data=crypto_request())) == [('error', (
            "This QR code isn't a transaction. Scan the transaction QR code from your software wallet."),
            None)], shown
        assert await scan(QRScanResult()) == [('error', (
            'This QR code is empty. Scan the transaction QR code from your software wallet.'), None)], shown

        # Other scans.
        other = flows.ScanQRFlow(data_description='a Bitcoin address')
        assert await scan(failed, other) == [('long error', 'Unable to scan QR code.\n\nInvalid checksum')], shown

        # Saving a signed transaction: the error and the file name are the details, and
        # the page waits for the user.
        shown.clear()
        assert await flows.SaveToMicroSDFlow(filename='QR-part.psbt', data='70736274ff', auto_prompt=True,
                                             progress_text=SignPsbtFlow.SAVING,
                                             failure_text=SignPsbtFlow.SAVE_FAILED).run() is None
        assert shown == [
            ('progress', 'Saving transaction to microSD'),
            ('error', ["Couldn't save the transaction to microSD. "
                       'Check the card is inserted and has space, then try again.',
                       'Technical details\n\nwrite task failed\nQR-part.psbt'], microns.Checkmark),
        ], shown

        # When memory runs out, the card isn't to blame.
        write_error = MemoryError()
        shown.clear()
        assert await flows.SaveToMicroSDFlow(filename='QR-part.psbt', data='70736274ff', auto_prompt=True,
                                             progress_text=SignPsbtFlow.SAVING,
                                             failure_text=SignPsbtFlow.SAVE_FAILED).run() is None
        assert shown == [
            ('progress', 'Saving transaction to microSD'),
            ('error', [psbt_display.TOO_LARGE, 'Technical details\n\nout of memory\nQR-part.psbt'],
             microns.Checkmark),
        ], shown
        shown.clear()
        assert await flows.SaveToMicroSDFlow(filename='backup.7z', data='backup', success_text='backup',
                                             auto_prompt=True).run() is None
        assert shown == [('progress', 'Writing backup'),
                         ('error', 'Failed to write file: out of memory', None)], shown
        write_error = OSError(28)

        # Other saves.
        shown.clear()
        assert await flows.SaveToMicroSDFlow(filename='backup.7z', data='backup', success_text='backup',
                                             auto_prompt=True).run() is None
        assert shown == [('progress', 'Writing backup'),
                         ('error', 'Failed to write file: write task failed', None)], shown

        return_value.write(b'OK')
    finally:
        for module, name, original in originals:
            setattr(module, name, original)


asyncio.run(run_tests())
