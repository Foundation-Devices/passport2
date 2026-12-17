# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Load Transaction passes a PSBT from QR codes to microSD, or from microSD to QR codes,
# without signing it, and shows a finalized transaction file as QR codes. The real copy
# to flash runs, into flash kept in RAM; the pages, the scan, the file picker and the
# card are replaced.

import common
import files
import flows
import pages
import utils
import uasyncio as asyncio
import uos
from data_codecs.qr_type import QRType
from errors import Error
from flows import flow as flow_module
from flows import load_transaction_flow
from flows.load_transaction_flow import is_loadable
from foundation import ur
from passport import mem
from public_constants import DIR_TRANSACTIONS
from ubinascii import a2b_base64, b2a_base64, hexlify

# Over 1 KB, so the copy and the write each take several chunks.
PSBT = b'psbt\xff' + bytes(range(256)) * 5
PICKED = '/tmp/load_transaction_picked.psbt'
PICKED_TXN = '/tmp/load_transaction_picked-final.txn'
SAVED = '/tmp/load_transaction_saved.psbt'

# A segwit transaction: one input with its witness, two P2WPKH outputs.
SEGWIT_TXN = (b'\x02\x00\x00\x00' + b'\x00\x01' + b'\x01' + bytes(range(32)) + bytes(4) + b'\x00' +
              b'\xfd\xff\xff\xff' + b'\x02' + (b'\x10\x27' + bytes(6) + b'\x16\x00\x14' + bytes(20)) * 2 +
              b'\x02' + b'\x47' + bytes(71) + b'\x21\x02' + bytes(32) + bytes(4))
# A legacy one: one input with its scriptSig, one P2PKH output.
LEGACY_TXN = (b'\x01\x00\x00\x00' + b'\x01' + bytes(32) + b'\x01\x00\x00\x00' + b'\x6a' + bytes(106) +
              b'\xff\xff\xff\xff' + b'\x01' + bytes(8) + b'\x19\x76\xa9\x14' + bytes(20) + b'\x88\xac' +
              bytes(4))
events = []


def big_psbt(size):
    return b'psbt\xff' + bytes(size - 5)


def big_txn(size):
    # A legacy transaction made size bytes long by its scriptSig.
    script = size - 87
    return (b'\x01\x00\x00\x00' + b'\x01' + bytes(36) + b'\xfd' + script.to_bytes(2, 'little') + bytes(script) +
            b'\xff\xff\xff\xff' + b'\x01' + bytes(8) + b'\x19\x76\xa9\x14' + bytes(20) + b'\x88\xac' + bytes(4))


class MockFlash:
    # Unit tests run without the external SPI flash. The simulator's own one saves
    # all 8 MB at every page write, so this one stays in RAM.
    def __init__(self, size):
        self.data = bytearray(b'\xff' * size)

    def read(self, address, buf):
        buf[:] = self.data[address:address + len(buf)]

    def write(self, address, buf):
        for i in range(len(buf)):
            self.data[address + i] &= buf[i]

    def block_erase(self, address):
        self.data[address:address + 65536] = b'\xff' * 65536

    def is_busy(self):
        return False

    def wait_done(self):
        pass


class Scenario:
    source = 'QR Code'
    scanned = None
    picked = PICKED
    shown = []


class MockChooserPage:
    def __init__(self, card_header, options):
        events.append(('choose', card_header['title'], [option['label'] for option in options]))
        self.options = options

    async def show(self):
        for option in self.options:
            if option['label'] == Scenario.source:
                return option['value']
        return None


class MockScanQRFlow:
    def __init__(self, qr_types, ur_types, **kwargs):
        events.append(('scan', qr_types, ur_types))

    async def run(self):
        return Scenario.scanned


class MockFilePickerFlow:
    def __init__(self, filter_fn=None, **kwargs):
        events.append(('pick', filter_fn is is_loadable))

    async def run(self):
        return (Scenario.picked.rsplit('/', 1)[1], Scenario.picked, False)


class MockSaveToMicroSDFlow:
    def __init__(self, filename, write_fn, path=None, **kwargs):
        events.append(('save', filename, path))
        self.write_fn = write_fn

    async def run(self):
        self.write_fn(SAVED)
        return SAVED


class MockShowQRPage:
    def __init__(self, qr_type, qr_data, **kwargs):
        if qr_data.ur_type() == ur.Value.PSBT:
            data = qr_data.unwrap_psbt()
        else:
            data = qr_data.unwrap_bytes()
        events.append(('show qr', qr_type, qr_data.ur_type(), bytes(data)))

    async def show(self):
        return Scenario.shown.pop(0)


class NoMemoryUR:
    # A UR that can't be allocated.
    @staticmethod
    def new_psbt(data):
        raise MemoryError('no memory for the UR')

    new_bytes = new_psbt


class MockErrorPage:
    def __init__(self, text, **kwargs):
        events.append(('error', text))

    async def show(self):
        return True


class MockCardSlot:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


async def mock_spinner_task(text, task, args=()):
    # The real copy, without the spinner page.
    result = []

    async def on_done(*args):
        result.extend(args)

    await task(on_done, *args)
    return tuple(result)


def reraise(e):
    raise e


def mock_get_folder_path(folder):
    return '/sd/' + folder


def write(path, data):
    with open(path, 'wb') as fd:
        fd.write(data)


def read(path):
    with open(path, 'rb') as fd:
        return fd.read()


async def load(source, scanned=None, shown=(), picked=PICKED):
    events.clear()
    Scenario.source = source
    Scenario.scanned = scanned
    Scenario.picked = picked
    Scenario.shown = list(shown)
    return await flows.LoadTransactionFlow().run()


async def run_tests():
    folder = mock_get_folder_path(DIR_TRANSACTIONS)
    chooser = ('choose', 'Load From', ['QR Code', 'microSD'])
    scan = ('scan', [QRType.QR, QRType.UR2], [ur.Value.PSBT, ur.Value.BYTES])

    # QR codes to microSD. A PSBT scanned as a UR is saved in binary, and one scanned as
    # a plain QR code is saved in the text it came in, hex or base64. Either way the
    # file holds exactly the scanned PSBT: no flash padding.
    for scanned in (ur.new_psbt(PSBT), ur.new_bytes(PSBT)):
        assert await load('QR Code', scanned) is True, events
        assert events == [chooser, scan, ('save', 'QR.psbt', folder)], events
        assert read(SAVED) == PSBT

    assert await load('QR Code', hexlify(PSBT)) is True, events
    assert read(SAVED) == hexlify(PSBT) + b'\r\n'

    assert await load('QR Code', b2a_base64(PSBT)) is True, events
    assert a2b_base64(read(SAVED)) == PSBT

    # microSD to QR codes, as a UR, from a binary, hex or base64 file. Going back from
    # the QR codes returns to the file picker.
    for contents in (PSBT, hexlify(PSBT) + b'\r\n', b2a_base64(PSBT)):
        write(PICKED, contents)
        assert await load('microSD', shown=[False, True]) is True, events
        shown = ('show qr', QRType.UR2, ur.Value.PSBT, PSBT)
        assert events == [chooser, ('pick', True), shown, ('pick', True), shown], events

    # The picker lists PSBTs and transaction files.
    names = ['a.psbt', 'a-signed.PSBT', 'a-final.txn', 'b.TXN', 'a.txt', 'psbt', 'a.psbt.bak']
    assert [name for name in names if is_loadable(name)] == names[:4]

    # A finalized transaction file goes to QR codes as a bytes UR, from hex with a CRLF
    # as Passport saves it, or from binary. Going back returns to the file picker.
    for txn, contents in ((SEGWIT_TXN, hexlify(SEGWIT_TXN) + b'\r\n'), (LEGACY_TXN, LEGACY_TXN)):
        write(PICKED_TXN, contents)
        assert await load('microSD', shown=[False, True], picked=PICKED_TXN) is True, events
        shown = ('show qr', QRType.UR2, ur.Value.BYTES, txn)
        assert events == [chooser, ('pick', True), shown, ('pick', True), shown], events

    # Not exactly one transaction: cut short, with data after it, or odd hex.
    for contents in (hexlify(SEGWIT_TXN[:-1]), SEGWIT_TXN + b'\x00', hexlify(SEGWIT_TXN)[:-1], b'not a txn'):
        write(PICKED_TXN, contents)
        assert await load('microSD', picked=PICKED_TXN) is False, events
        assert events[2:] == [('error', 'Invalid transaction (reading microSD)')], (contents, events)

    write(PICKED_TXN, b'\x02' + bytes(len(mem.psbt_output)))
    assert await load('microSD', picked=PICKED_TXN) is False, events
    assert events[2:] == [('error', 'Transaction is too large to show as QR codes.')], events

    # Without the memory for the UR, the error is shown, for a PSBT and a transaction.
    load_transaction_flow.ur = NoMemoryUR
    try:
        for picked, contents in ((PICKED, PSBT), (PICKED_TXN, LEGACY_TXN)):
            write(picked, contents)
            assert await load('microSD', picked=picked) is False, events
            assert events[2:] == [('error', 'Transaction is too complex: no memory for the UR')], events
    finally:
        load_transaction_flow.ur = ur

    # Refusals.
    assert await load('QR Code', b'not a psbt') is False, events
    assert events[2:] == [('error', "Couldn't read this transaction. Scan it again.")], events

    assert await load('QR Code', Error.QR_TOO_LARGE) is False, events
    assert events[2:] == [('error', 'QR code is too large to load.')], events

    # Larger than the largest PSBT shown as QR codes after signing.
    write(PICKED, b'psbt\xff' + bytes(len(mem.psbt_output)))
    assert await load('microSD') is False, events
    assert events[2:] == [('error', 'PSBT is too large to show as QR codes.')], events

    # Within that buffer, but longer than the UR encoder takes. The largest that fits is
    # shown, and one byte more is refused before any UR is made.
    largest = ur.MAX_MESSAGE_LEN - 3
    for picked, make, ur_type, error in (
            (PICKED, big_psbt, ur.Value.PSBT, 'PSBT is too large to show as QR codes.'),
            (PICKED_TXN, big_txn, ur.Value.BYTES, 'Transaction is too large to show as QR codes.')):
        write(picked, make(largest))
        assert await load('microSD', shown=[True], picked=picked) is True, [event[0] for event in events]
        assert events[2:] == [('show qr', QRType.UR2, ur_type, make(largest))], [event[0] for event in events]
        write(picked, make(largest + 1))
        assert await load('microSD', picked=picked) is False, [event[0] for event in events]
        assert events[2:] == [('error', error)], events

    assert await load('Neither') is False, events
    assert events == [chooser], events

    return_value.write(b'OK')


replacements = [
    (common, 'sf', MockFlash(128 * 1024)),
    (utils, 'spinner_task', mock_spinner_task),
    (utils, 'get_folder_path', mock_get_folder_path),
    (flows, 'ScanQRFlow', MockScanQRFlow),
    (flows, 'FilePickerFlow', MockFilePickerFlow),
    (flows, 'SaveToMicroSDFlow', MockSaveToMicroSDFlow),
    (pages, 'ChooserPage', MockChooserPage),
    (pages, 'ShowQRPage', MockShowQRPage),
    (pages, 'ErrorPage', MockErrorPage),
    (files, 'CardSlot', MockCardSlot),
    (flow_module, 'handle_fatal_error', reraise),
]
originals = [(module, name, getattr(module, name)) for module, name, _ in replacements]
try:
    for module, name, replacement in replacements:
        setattr(module, name, replacement)
    asyncio.run(run_tests())
finally:
    for module, name, original in originals:
        setattr(module, name, original)
    for path in (PICKED, PICKED_TXN, SAVED):
        try:
            uos.remove(path)
        except OSError:
            pass
