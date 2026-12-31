# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Drive signing with QR codes and with microSD from start to finish, with the pages,
# the copy to flash and the review replaced: what each flow copies, how it names and
# dates the signed PSBT, how it shows it as QR codes, and what it returns.

import flows
import microns
import os
import pages
import passport
import tasks
import utils
import uasyncio as asyncio
from data_codecs.qr_type import QRType
from errors import Error
from flows import flow as flow_module
from flows import sign_psbt_microsd_flow
from foundation import ur
from passport import mem
from public_constants import DIR_TRANSACTIONS, TXN_INPUT_OFFSET

SIGNED = b'psbt\xff signed'
events = []


class MockPsbt:
    def __init__(self, complete):
        self.complete = complete
        self.signs_any = Scenario.signs_any

    def is_complete(self):
        return self.complete

    def serialize(self, fd):
        if Scenario.out_of_memory:
            raise MemoryError('memory allocation failed')
        fd.write(SIGNED)
        fd.write(bytes(Scenario.padding))


class Scenario:
    copy_error = None
    out_of_memory = False
    complete = False
    # False for a PSBT that Passport had signed before.
    signs_any = True
    # What erasing the original raises.
    blank_error = None
    # Zeros written after the signed PSBT, to make it larger.
    padding = 0
    # What the success page and the QR codes return, in turn; then the checkmark, or for
    # the QR codes their left micron.
    success = []
    qr = []


async def mock_spinner_task(text, task, args=()):
    events.append(('copy', task, args[1], args[2]))
    if Scenario.copy_error is not None:
        return (0, None, Scenario.copy_error)

    def output_encoder(fd):
        return fd
    return (len(SIGNED), output_encoder, None)


class MockSignPsbtCommonFlow:
    def __init__(self, psbt_len):
        events.append(('sign', psbt_len))

    async def run(self):
        return MockPsbt(Scenario.complete)


class MockScanQRFlow:
    def __init__(self, **kwargs):
        pass

    async def run(self):
        return b'70736274ff00'


class MockFilePickerFlow:
    def __init__(self, **kwargs):
        pass

    async def run(self):
        return ('tx-part.psbt', '/sd/transactions/tx-part.psbt', False)


class MockCardSlot:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def card_id(self):
        return 'card'


class MockSaveToMicroSDFlow:
    # What each save shows while it writes and when it fails.
    texts = []
    # Which saves work, in turn; then all of them.
    results = []

    def __init__(self, filename, path=None, progress_text=None, failure_text=None, out_of_memory_text=None,
                 left_micron=None, **kwargs):
        events.append(('save', filename, path))
        self.texts.append((progress_text, failure_text, out_of_memory_text, left_micron))

    async def run(self):
        return '/sd/saved' if not self.results or self.results.pop(0) else None


class MockShowQRPage:
    # The left micron of each page.
    left_microns = []

    def __init__(self, qr_type, qr_data, statusbar=None, left_micron=None, **kwargs):
        self.left_microns.append(left_micron)
        title = (statusbar or {}).get('title')
        if qr_type == QRType.UR2:
            events.append(('show psbt ur', bytes(qr_data.unwrap_psbt()), title))
        else:
            events.append(('show qr', qr_data, title))

    async def show(self):
        # Left: save to microSD as well, or back to the success page.
        return Scenario.qr.pop(0) if Scenario.qr else False


class MockLongTextPage:
    def __init__(self, text, left_micron=None, card_header=None, **kwargs):
        events.append(('success', card_header['title'], left_micron))

    async def show(self):
        return Scenario.success.pop(0) if Scenario.success else True


class MockErrorPage:
    # The right micron when it isn't the checkmark.
    def __init__(self, text, right_micron=microns.Checkmark, **kwargs):
        events.append(('error', text) if right_micron == microns.Checkmark else ('error', text, right_micron))

    async def show(self):
        return True


def reraise(e):
    raise e


def mock_securely_blank_file(path, card_id):
    assert card_id == 'card', card_id
    events.append(('blank', path))
    if Scenario.blank_error is not None:
        raise Scenario.blank_error


def mock_get_folder_path(folder):
    return '/sd/' + folder


def mock_set_file_time(seconds):
    events.append(('time', seconds))


class WrittenPsbt:
    def serialize(self, fd):
        events.append(('write',))
        fd.write(SIGNED)

    def finalize(self, fd):
        events.append(('write',))
        fd.write(SIGNED)
        return 'txid'


class RecordedFile:
    def __init__(self, fd):
        self.fd = fd

    def __enter__(self):
        events.append(('open',))
        return self.fd.__enter__()

    def __exit__(self, *a):
        result = self.fd.__exit__(*a)
        events.append(('close',))
        return result


PICKED = '/tmp/sign_psbt_flows_picked.psbt'
WRITTEN = '/tmp/sign_psbt_flows_written.psbt'


async def run_tests():
    import files

    replacements = [
        (utils, 'spinner_task', mock_spinner_task),
        (utils, 'get_folder_path', mock_get_folder_path),
        (flows, 'SignPsbtCommonFlow', MockSignPsbtCommonFlow),
        (flows, 'ScanQRFlow', MockScanQRFlow),
        (flows, 'FilePickerFlow', MockFilePickerFlow),
        (flows, 'SaveToMicroSDFlow', MockSaveToMicroSDFlow),
        (pages, 'ShowQRPage', MockShowQRPage),
        (pages, 'LongTextPage', MockLongTextPage),
        (pages, 'ErrorPage', MockErrorPage),
        (files, 'CardSlot', MockCardSlot),
        (files, 'securely_blank_file', mock_securely_blank_file),
        (passport, 'set_file_time', mock_set_file_time),
        (flow_module, 'handle_fatal_error', reraise),
    ]
    if hasattr(sign_psbt_microsd_flow, 'LongTextPage'):
        replacements.append((sign_psbt_microsd_flow, 'LongTextPage', MockLongTextPage))
    originals = [(module, name, getattr(module, name)) for module, name, _ in replacements]

    try:
        for module, name, replacement in replacements:
            setattr(module, name, replacement)

        # QR codes: the scanned data is copied, signed, shown as QR codes, and saved
        # to microSD as well when the user asks.
        MockSaveToMicroSDFlow.texts.clear()
        from ubinascii import hexlify
        folder = mock_get_folder_path(DIR_TRANSACTIONS)
        for complete, filename in ((False, 'QR-part.psbt'), (True, 'QR-signed.psbt')):
            events.clear()
            Scenario.complete = complete
            assert await flows.SignPsbtQRFlow().run() is True
            assert events == [
                ('copy', tasks.copy_psbt_to_external_flash_task, b'70736274ff00', TXN_INPUT_OFFSET),
                ('sign', len(SIGNED)),
                ('show qr', hexlify(SIGNED).decode(), 'SIGNED'),
                ('save', filename, folder),
                ('success', 'Signature added', microns.ScanQR),
            ], events

        # microSD: the file is copied, signed and saved next to the original, which is
        # then erased. A PSBT still missing signatures keeps a single -part name.
        events.clear()
        Scenario.complete = False
        flow = flows.SignPsbtMicroSDFlow()
        result = await flow.run()
        assert isinstance(result, MockPsbt)
        assert events == [
            ('copy', tasks.copy_psbt_file_to_external_flash_task, '/sd/transactions/tx-part.psbt',
             TXN_INPUT_OFFSET),
            ('sign', len(SIGNED)),
            ('save', 'tx-part.psbt', '/sd/transactions'),
            ('blank', '/sd/transactions/tx-part.psbt'),
            ('success', 'Signature added', microns.ScanQR),
        ], events

        # Signed before, it gets no new signature, and the original stays.
        events.clear()
        Scenario.signs_any = False
        await flows.SignPsbtMicroSDFlow().run()
        Scenario.signs_any = True
        assert events[2:] == [('save', 'tx-part.psbt', '/sd/transactions'),
                              ('success', 'Already signed', microns.ScanQR)], events

        # Signed from microSD, a failed save offers the QR codes. Signed from QR codes, it
        # goes back to them anyway.
        saving = ('Saving transaction to microSD',
                  "Couldn't save the transaction to microSD. Check the card is inserted and has space, then try again.",
                  "Passport ran out of memory and couldn't save the transaction. Try again.")
        assert MockSaveToMicroSDFlow.texts == [saving + (None,)] * 2 + [saving + (microns.ScanQR,)] * 2, (
            MockSaveToMicroSDFlow.texts)

        # A signed PSBT that wasn't saved is shown as QR codes. Their left micron saves it
        # again, and the original is only erased then.
        success = ('success', 'Signature added', microns.ScanQR)
        save_part = ('save', 'tx-part.psbt', '/sd/transactions')
        blank = ('blank', '/sd/transactions/tx-part.psbt')
        psbt_ur = ('show psbt ur', SIGNED, 'SIGNED')
        events.clear()
        MockShowQRPage.left_microns.clear()
        MockSaveToMicroSDFlow.results = [False, True]
        Scenario.success = [False, True]
        assert isinstance(await flows.SignPsbtMicroSDFlow().run(), MockPsbt)
        assert events[2:] == [save_part, psbt_ur, save_part, blank, success, psbt_ur, success], events
        assert MockShowQRPage.left_microns == [microns.MicroSD, microns.Back], MockShowQRPage.left_microns

        # Their checkmark asks before it ends, because the signed PSBT is only in memory.
        events.clear()
        MockSaveToMicroSDFlow.results = [False]
        Scenario.qr = [True, True]
        Scenario.success = [False, True]
        assert await flows.SignPsbtMicroSDFlow().run() is True
        assert events[2:] == [save_part, psbt_ur, success, psbt_ur, success], events

        # Neither saved nor small enough for QR codes, it's saved again.
        not_saved = ('This transaction is too large to show as a QR code. '
                     'Check the microSD card is inserted and has space, then try again.')
        Scenario.padding = ur.MAX_MESSAGE_LEN
        for out_of_memory, text in (
                (False, not_saved),
                (True, [not_saved, 'Technical details\n\nmemory allocation failed'])):
            Scenario.out_of_memory = out_of_memory
            events.clear()
            MockSaveToMicroSDFlow.results = [False, True]
            await flows.SignPsbtMicroSDFlow().run()
            assert events[2:] == [save_part, ('error', text, microns.Retry), save_part, blank, success], events
        Scenario.out_of_memory = False
        Scenario.padding = 0

        # With the card taken out right after saving, the original stays on it.
        for error in (files.CardMissingError(), OSError(5)):
            Scenario.blank_error = error
            events.clear()
            await flows.SignPsbtMicroSDFlow().run()
            assert events[2:] == [save_part, blank, success], events
        Scenario.blank_error = None

        # A complete one is enough without the transaction, but the original isn't erased then.
        Scenario.complete = True
        saves = [('save', 'tx-part-signed.psbt', '/sd/transactions'),
                 ('save', 'tx-part-final.txn', '/sd/transactions')]
        for saved, erased in ((True, [blank]), (False, [])):
            events.clear()
            MockSaveToMicroSDFlow.results = [True, saved]
            flow = flows.SignPsbtMicroSDFlow()
            flow.txid = 'txid'  # Writing the transaction sets it, and the mocked save doesn't write.
            await flow.run()
            assert events[2:] == saves + erased + [success], events
        Scenario.complete = False

        # From the success page, the signed PSBT is shown as a psbt UR. Going back from
        # it returns to the success page.
        events.clear()
        Scenario.success = [False]
        assert isinstance(await flows.SignPsbtMicroSDFlow().run(), MockPsbt)
        assert events[-3:] == [success, ('show psbt ur', SIGNED, 'SIGNED'), success], events

        # QR signing asks before it ends, because the signed PSBT is only in memory: it
        # shows the QR codes again, or ends.
        events.clear()
        Scenario.complete = False
        Scenario.qr = [True, True]
        Scenario.success = [False, True]
        assert await flows.SignPsbtQRFlow().run() is True
        qr = ('show qr', hexlify(SIGNED).decode(), 'SIGNED')
        assert events[2:] == [qr, success, qr, success], events

        # The largest PSBT the UR encoder takes is shown too.
        largest = ur.MAX_MESSAGE_LEN - 3
        Scenario.padding = largest - len(SIGNED)
        events.clear()
        Scenario.success = [False]
        assert isinstance(await flows.SignPsbtMicroSDFlow().run(), MockPsbt)
        shown = ('show psbt ur', SIGNED + bytes(Scenario.padding), 'SIGNED')
        assert events[-3:] == [success, shown, success], [event[0] for event in events]

        # One byte more, which still fits the buffer QR codes are shown from, and larger
        # than that buffer: microSD signing goes back to the success page.
        too_large = ('error', 'This transaction is too large to show as a QR code. '
                              'Use the file saved on your microSD card.')
        for padding in (Scenario.padding + 1, len(mem.psbt_output)):
            Scenario.padding = padding
            events.clear()
            Scenario.success = [False]
            assert isinstance(await flows.SignPsbtMicroSDFlow().run(), MockPsbt)
            assert events[-3:] == [success, too_large, success], [event[0] for event in events]

        # QR signing ends.
        events.clear()
        assert await flows.SignPsbtQRFlow().run() is False
        assert events[2:] == [('error', 'This transaction is too large to show as a QR code.')], events
        Scenario.padding = 0

        # Out of memory, the memory error is under Technical details.
        Scenario.out_of_memory = True
        events.clear()
        assert await flows.SignPsbtQRFlow().run() is False
        assert events[2:] == [('error', ['This transaction is too large to show as a QR code.',
                                         'Technical details\n\nmemory allocation failed'])], events
        Scenario.out_of_memory = False

        # A PSBT that can't be copied ends either flow with an error that fits its source.
        # From microSD, the card may have been taken out.
        Scenario.copy_error = Error.PSBT_INVALID
        for flow_class, text in (
                (flows.SignPsbtQRFlow, "Couldn't read this transaction. Scan it again."),
                (flows.SignPsbtMicroSDFlow,
                 "Couldn't read this transaction. Keep the microSD card inserted and try again.")):
            events.clear()
            assert await flow_class().run() is False
            assert events[1:] == [('error', text)], events

        Scenario.copy_error = Error.PSBT_TOO_LARGE
        events.clear()
        assert await flows.SignPsbtQRFlow().run() is False
        assert events[1:] == [('error', 'This transaction is too large for Passport to sign.')], events

        # The signed PSBT and the final transaction get the time of the PSBT they came
        # from, set before the file is created and kept until it's closed.
        with open(PICKED, 'wb') as fd:
            fd.write(b'psbt')
        picked_time = os.stat(PICKED)[8]
        flow = flows.SignPsbtMicroSDFlow()
        flow.file_path = PICKED
        flow.psbt = WrittenPsbt()
        flow.output_encoder = RecordedFile
        events.clear()
        flow.write_psbt_fn(WRITTEN)
        assert events == [('time', picked_time), ('open',), ('write',), ('close',), ('time', None)], events
        events.clear()
        flow.write_final_fn(WRITTEN)
        assert events == [('time', picked_time), ('write',), ('time', None)], events

        # With the PSBT gone, as when the card was swapped, the file keeps the fixed date.
        os.remove(PICKED)
        events.clear()
        flow.write_psbt_fn(WRITTEN)
        assert events == [('open',), ('write',), ('close',), ('time', None)], events

        return_value.write(b'OK')
    finally:
        for module, name, original in originals:
            setattr(module, name, original)
        Scenario.copy_error = None
        Scenario.out_of_memory = False
        Scenario.padding = 0
        Scenario.success = []
        Scenario.blank_error = None
        MockSaveToMicroSDFlow.results = []
        for path in (PICKED, WRITTEN):
            try:
                os.remove(path)
            except OSError:
                pass
        Scenario.qr = []


asyncio.run(run_tests())
