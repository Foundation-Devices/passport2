# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# load_transaction_flow.py - Pass a PSBT from QR codes to microSD, or back, without signing it

from flows import Flow
from foundation import ur

# A transaction file in hex starts with one of these. A binary one starts with the low
# byte of its version, 1 or 2.
_HEX_DIGITS = b'0123456789abcdefABCDEF'


def is_loadable(filename, path=None):
    # A PSBT, or a finalized transaction such as the -final.txn Passport saves.
    filename = filename.lower()
    return filename.endswith('.psbt') or filename.endswith('.txn')


class _TxnReader:
    # Reads a transaction in place, refusing to read past its end.
    def __init__(self, txn):
        self.txn = txn
        self.pos = 0

    def read(self, n):
        assert self.pos + n <= len(self.txn), 'truncated'
        self.pos += n
        return self.txn[self.pos - n:self.pos]


def check_transaction(txn):
    # Raises unless txn is exactly one transaction: version, inputs, outputs, the
    # witnesses if it's marked as segwit, then the lock time, and nothing after.
    from serializations import deser_compact_size

    fd = _TxnReader(txn)

    def skip_string():
        fd.read(deser_compact_size(fd))

    fd.read(4)
    inputs = deser_compact_size(fd)
    segwit = inputs == 0
    if segwit:
        assert fd.read(1)[0] == 1, 'bad segwit flag'
        inputs = deser_compact_size(fd)
    assert inputs, 'no inputs'
    for _ in range(inputs):
        fd.read(36)
        skip_string()
        fd.read(4)
    outputs = deser_compact_size(fd)
    assert outputs, 'no outputs'
    for _ in range(outputs):
        fd.read(8)
        skip_string()
    if segwit:
        for _ in range(inputs):
            for _ in range(deser_compact_size(fd)):
                skip_string()
    fd.read(4)
    assert fd.pos == len(txn), 'data after the transaction'


class LoadTransactionFlow(Flow):
    # Passport carries a PSBT, signed or not, between a device or wallet that only
    # shows QR codes and one that only reads microSD. The PSBT is copied to flash as
    # for signing, which checks it's a PSBT and decodes hex or base64. Its bytes go on
    # unchanged. A finalized transaction file goes from microSD to QR codes the same way.
    def __init__(self):
        super().__init__(initial_state=self.choose_source, name='LoadTransactionFlow')
        self.psbt_len = None
        self.output_encoder = None
        # The PSBT or transaction to show as QR codes, and whether it's a PSBT.
        self.qr_bytes = None
        self.qr_is_psbt = False

    async def choose_source(self):
        from pages import ChooserPage

        options = [{'label': 'QR Code', 'value': self.scan_qr},
                   {'label': 'microSD', 'value': self.choose_file}]
        source = await ChooserPage(card_header={'title': 'Load From'}, options=options).show()
        if source is None:
            self.set_result(False)
            return

        self.goto(source)

    async def scan_qr(self):
        from data_codecs.qr_type import QRType
        from errors import Error
        from flows import ScanQRFlow
        from pages import ErrorPage
        from tasks import copy_psbt_to_external_flash_task

        result = await ScanQRFlow(qr_types=[QRType.QR, QRType.UR2],
                                  ur_types=[ur.Value.PSBT, ur.Value.BYTES],
                                  data_description='a PSBT file').run()
        if result is None:
            if not self.back():
                self.set_result(False)
            return

        if result == Error.QR_TOO_LARGE:
            await ErrorPage(text='QR code is too large to load.').show()
            self.set_result(False)
            return

        if isinstance(result, ur.Value):
            if result.ur_type() == ur.Value.PSBT:
                result = result.unwrap_psbt()
            else:
                result = result.unwrap_bytes()

        if await self.copy_to_flash('QR', copy_psbt_to_external_flash_task, result):
            self.goto(self.save_to_microsd)

    async def save_to_microsd(self):
        from flows import SaveToMicroSDFlow
        from utils import get_folder_path
        from public_constants import DIR_TRANSACTIONS

        # Not named as signed: the PSBT may be still unsigned, on its way to a signer.
        saved = await SaveToMicroSDFlow(filename='QR.psbt',
                                        write_fn=self.write_psbt,
                                        success_text='PSBT',
                                        path=get_folder_path(DIR_TRANSACTIONS)).run()
        self.set_result(saved is not None)

    def write_psbt(self, filename):
        from public_constants import TXN_INPUT_OFFSET
        from sffile import SFFile

        # In the encoding it was scanned in: binary from a UR, or a plain QR code's text.
        with SFFile(TXN_INPUT_OFFSET, length=self.psbt_len) as psbt:
            with self.output_encoder(open(filename, 'wb')) as fd:
                while True:
                    chunk = psbt.read(1024)
                    if not chunk:
                        break
                    fd.write(chunk)

    async def choose_file(self):
        from flows import FilePickerFlow
        from tasks import copy_psbt_file_to_external_flash_task

        result = await FilePickerFlow(show_folders=True, filter_fn=is_loadable).run()
        if result is None:
            if not self.back():
                self.set_result(False)
            return

        _filename, full_path, is_folder = result
        if is_folder:
            return

        self.qr_is_psbt = not full_path.lower().endswith('.txn')
        if not self.qr_is_psbt:
            self.qr_bytes = await self.read_transaction(full_path)
        elif await self.copy_to_flash('microSD', copy_psbt_file_to_external_flash_task, full_path):
            self.qr_bytes = await self.read_psbt()
        else:
            return

        if self.qr_bytes is None:
            self.set_result(False)
            return

        self.goto(self.show_qr)

    async def copy_to_flash(self, medium, copy_task, psbt_input):
        from flows.sign_psbt_flow import copy_psbt_to_flash

        copied = await copy_psbt_to_flash(medium, copy_task, psbt_input)
        if copied is None:
            self.set_result(False)
            return False

        (self.psbt_len, self.output_encoder) = copied
        return True

    async def read_psbt(self):
        from pages import ErrorPage
        from passport import mem
        from public_constants import TXN_INPUT_OFFSET
        from sffile import SFFile

        # The same limit as for showing a PSBT signed from QR codes.
        if self.psbt_len > len(mem.psbt_output):
            await ErrorPage(text='PSBT is too large to show as QR codes.').show()
            return None

        psbt = memoryview(mem.psbt_output)[:self.psbt_len]
        with SFFile(TXN_INPUT_OFFSET, length=self.psbt_len) as fd:
            fd.readinto(psbt)
        return psbt

    async def read_transaction(self, path):
        # A finalized transaction, in hex as Passport saves it, or in binary. It goes
        # through the buffer that holds a PSBT signed from QR codes, so it has the same
        # size limit. It's shown as a bytes UR: there is no UR type for a transaction.
        from files import CardSlot
        from pages import ErrorPage
        from passport import mem
        from ubinascii import unhexlify

        txn = memoryview(mem.psbt_output)
        size = 0
        error = None
        try:
            with CardSlot():
                with open(path, 'rb') as fd:
                    is_hex = None
                    while True:
                        chunk = fd.read(1024)
                        if not chunk:
                            break
                        if is_hex is None:
                            is_hex = chunk[:1] in _HEX_DIGITS
                        if is_hex:
                            # Only the end of the file has whitespace, such as a CRLF.
                            chunk = unhexlify(chunk.strip())
                        if size + len(chunk) > len(txn):
                            error = 'Transaction is too large to show as QR codes.'
                            break
                        txn[size:size + len(chunk)] = chunk
                        size += len(chunk)
        except ValueError:
            error = 'Invalid transaction (reading microSD)'
        except Exception:
            error = 'Unable to read the transaction from microSD.'

        if error is None:
            txn = txn[:size]
            try:
                check_transaction(txn)
            except Exception:
                error = 'Invalid transaction (reading microSD)'

        if error is not None:
            await ErrorPage(text=error).show()
            return None

        return txn

    async def show_qr(self):
        from data_codecs.qr_type import QRType
        from data_codecs.ur2_codec import fits_in_ur
        from pages import ErrorPage, ShowQRPage
        import microns

        if not fits_in_ur(self.qr_bytes):
            # It fit its buffer, but the encoder takes less.
            if self.qr_is_psbt:
                await ErrorPage(text='PSBT is too large to show as QR codes.').show()
            else:
                await ErrorPage(text='Transaction is too large to show as QR codes.').show()
            self.set_result(False)
            return

        try:
            # The UR is allocated here, where running out of memory can be reported.
            if self.qr_is_psbt:
                qr_data = ur.new_psbt(self.qr_bytes)
            else:
                qr_data = ur.new_bytes(self.qr_bytes)
            shown = await ShowQRPage(qr_type=QRType.UR2,
                                     qr_data=qr_data,
                                     right_micron=microns.Checkmark).show()
        except MemoryError as e:
            await ErrorPage(text='Transaction is too complex: {}'.format(e)).show()
            self.set_result(False)
            return

        if not shown:
            # Back to the file picker.
            self.qr_bytes = None
            self.back()
            return

        self.set_result(True)
