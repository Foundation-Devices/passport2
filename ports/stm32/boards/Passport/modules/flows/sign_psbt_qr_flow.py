# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# sign_psbt_qr_flow.py - Sign a PSBT scanned from QR codes

from flows.sign_psbt_flow import SignPsbtFlow
import gc


class SignPsbtQRFlow(SignPsbtFlow):
    def __init__(self):
        from tasks import copy_psbt_to_external_flash_task

        super().__init__(initial_state=self.scan_transaction, name='SignPsbtQRFlow', medium='QR',
                         copy_task=copy_psbt_to_external_flash_task)
        self.ur_type = None
        self.is_comp = None
        self.written = False
        self.signed_bytes = None
        self.max_frames = 35
        self.filename = None

    async def scan_transaction(self):
        from foundation import ur
        from data_codecs.qr_type import QRType
        from flows import ScanQRFlow, SignPsbtMicroSDFlow
        from errors import Error
        from pages import YesNoChooserPage, ErrorPage
        import microns
        import passport

        result = await ScanQRFlow(qr_types=[QRType.QR, QRType.UR2],
                                  ur_types=[ur.Value.PSBT, ur.Value.BYTES],
                                  data_description='a PSBT file',
                                  max_frames=self.max_frames,
                                  failure_message="Unable to Scan QR code, \
try signing using the microSD card.\n\n{}").run()
        if result is None:
            # User canceled the scan
            self.set_result(False)
            return

        if result == Error.PSBT_OVERSIZED:
            text = "This transaction is large and will take some time to scan. \
How would you like to proceed?"

            if passport.IS_COLOR:
                text = '\n' + text + '\n'

            result = await YesNoChooserPage(text=text,
                                            yes_text='Continue with QR',
                                            no_text='Sign with microSD',
                                            left_micron=microns.Back).show()

            if result is None or result:
                self.max_frames = None
            else:
                result = await SignPsbtMicroSDFlow().run()
                self.set_result(result)
            return  # Run it again with no max frames if the user wants

        if result == Error.QR_TOO_LARGE:
            await ErrorPage("QR code is too large, please sign with microSD.").show()
            self.set_result(False)
            return

        if isinstance(result, ur.Value):
            self.ur_type = result.ur_type()

            if self.ur_type == ur.Value.PSBT:
                self.psbt_input = result.unwrap_psbt()
            elif self.ur_type == ur.Value.BYTES:
                self.psbt_input = result.unwrap_bytes()
        else:
            self.psbt_input = result

        self.goto(self.copy_to_flash)

    async def return_psbt(self):
        from foundation import FixedBytesIO
        from pages import ErrorPage
        from passport import mem

        # Copy signed txn into a bytearray and show the data as a UR
        try:
            with FixedBytesIO(mem.psbt_output) as bfd:
                with self.output_encoder(bfd) as fd:
                    # Always serialize back to PSBT for QR codes
                    self.psbt.serialize(fd)
                    bfd.seek(0)
                    self.signed_bytes = bfd.getvalue()
                    # print('len(signed_bytes)={}'.format(len(signed_bytes)))
                    # print('signed_bytes={}'.format(signed_bytes))
        except MemoryError as e:
            await ErrorPage(text='Transaction is too complex: {}'.format(e)).show()
            self.set_result(False)
            return

        self.is_comp = self.psbt.is_complete()
        self.psbt = None
        gc.collect()
        self.goto(self.show_signed_transaction)

    async def show_signed_transaction(self):
        from pages import ShowQRPage, ErrorPage
        from data_codecs.qr_type import QRType
        from ubinascii import hexlify as b2a_hex
        import microns
        from foundation import ur

        gc.collect()

        if self.ur_type is None:
            qr_type = QRType.QR
            qr_data = b2a_hex(self.signed_bytes)
        else:
            qr_type = QRType.UR2
            if self.ur_type == ur.Value.PSBT:
                qr_data = ur.new_psbt(self.signed_bytes)
            elif self.ur_type == ur.Value.BYTES:
                qr_data = ur.new_bytes(self.signed_bytes)
            else:
                raise RuntimeError('Unknown UR type: {}'.format(self.ur_type))

        result = False
        try:
            result = await ShowQRPage(qr_type=qr_type,
                                      qr_data=qr_data,
                                      left_micron=microns.MicroSD,
                                      right_micron=microns.Checkmark).show()
        except MemoryError as e:
            result2 = await ErrorPage(text='Transaction is too complex: {}'.format(e),
                                      left_micron=microns.MicroSD,
                                      right_micron=microns.Cancel).show()
            if not result2:
                self.goto(self.save_to_microsd)
            else:
                self.set_result(False)
            return

        if not result:
            self.goto(self.save_to_microsd)
            return

        self.set_result(True)

    async def save_to_microsd(self):
        from flows import SaveToMicroSDFlow
        from flows.sign_psbt_flow import signed_psbt_filename
        from pages import ErrorPage
        from utils import get_folder_path
        from public_constants import DIR_TRANSACTIONS
        from ubinascii import hexlify as b2a_hex
        import microns

        gc.collect()

        # Check that the psbt has been written
        if self.written:
            self.goto(self.show_success)
            return

        try:
            self.filename = await SaveToMicroSDFlow(filename=signed_psbt_filename('QR', self.is_comp),
                                                    data=b2a_hex(self.signed_bytes),
                                                    success_text="PSBT",
                                                    path=get_folder_path(DIR_TRANSACTIONS),
                                                    automatic=False,
                                                    auto_prompt=True).run()
        except MemoryError as e:
            result = await ErrorPage(text='Transaction is too large to switch to microSD. '
                                          'Finish signing via QR or start over with microSD.',
                                     left_micron=microns.ScanQR).show()
            if not result:
                self.goto(self.show_signed_transaction)
                return

            self.set_result(False)
            return

        if self.filename is None:
            self.back()
            return

        self.written = True
        self.goto(self.show_success)

    async def show_success(self):
        import microns
        from psbt_display import format_signed_psbt_message

        result = await self.show_signed(format_signed_psbt_message(self.filename), microns.ScanQR)
        if not result:
            self.goto(self.show_signed_transaction)
            return

        self.set_result(True)
