# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# sign_psbt_qr_flow.py - Sign a PSBT scanned from QR codes

from flows.sign_psbt_flow import SignPsbtFlow
import gc


class SignPsbtQRFlow(SignPsbtFlow):
    TOO_LARGE_FOR_QR = 'This transaction is too large to show as a QR code.'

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
                                  failure_message="Couldn't read this QR code. Try again, or sign with a microSD card.",
                                  wrong_type_message="This QR code isn't a transaction. "
                                                     'Scan the transaction QR code from your software wallet.',
                                  empty_message='This QR code is empty. '
                                                'Scan the transaction QR code from your software wallet.').run()
        if result is None:
            # User canceled the scan
            self.set_result(False)
            return

        if result == Error.PSBT_OVERSIZED:
            text = "This transaction is large and will take some time to scan. \
How would you like to proceed?"

            # As much air as leaves room for both options.
            result = await YesNoChooserPage(text=text,
                                            text_margins=(18, 14, 16) if passport.IS_COLOR else (7, 7, 14),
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
        # The signed PSBT is kept in binary, and signed_text() makes its text from that:
        # written with its encoder, base64 would lack the last bytes, which the encoder
        # only writes as it closes.
        self.signed_bytes = await self.serialize_for_qr(lambda fd: fd)
        if self.signed_bytes is None:
            self.set_result(False)
            return

        self.is_comp = self.psbt.is_complete()
        self.psbt = None
        gc.collect()
        self.goto(self.show_signed_transaction)

    def as_text(self, data):
        # The signed PSBT is text in base64 if it was scanned in base64, else in hex.
        from ubinascii import hexlify as b2a_hex, b2a_base64
        from utils import Base64Writer

        if self.output_encoder is Base64Writer:
            return b2a_base64(data).rstrip()
        return b2a_hex(data)

    def signed_text(self):
        return self.as_text(self.signed_bytes)

    def write_signed_text(self, filename):
        # In pieces, as the text of a large PSBT may not fit in memory. In base64 a piece
        # whose length is a multiple of 3 has no padding, so the pieces join up.
        with open(filename, 'wb') as fd:
            for i in range(0, len(self.signed_bytes), 384):
                fd.write(self.as_text(self.signed_bytes[i:i + 384]))

    def scanned_as_text(self):
        from utils import HexWriter, Base64Writer

        return self.output_encoder in (HexWriter, Base64Writer)

    async def offer_microsd(self, text):
        from pages import ErrorPage
        import microns

        if await ErrorPage(text=text, left_micron=microns.MicroSD, right_micron=microns.Cancel).show():
            self.set_result(False)
        else:
            self.goto(self.save_to_microsd)

    async def show_signed_transaction(self):
        from pages import ShowQRPage
        from data_codecs.qr_type import QRType
        from views.qrcode import fits_in_qr
        from data_codecs.ur2_codec import fits_in_ur
        import microns
        from foundation import ur

        gc.collect()

        result = False
        try:
            if self.ur_type is None:
                # A plain QR code is answered with a single one, which the page draws from text.
                qr_type = QRType.QR
                qr_data = self.signed_text().decode()
                fits = fits_in_qr(qr_data)
            else:
                qr_type = QRType.UR2
                if self.ur_type == ur.Value.PSBT:
                    payload = self.signed_bytes
                    qr_data = ur.new_psbt(payload)
                elif self.ur_type == ur.Value.BYTES:
                    # Bytes go back as they came: as text in hex or base64, or in binary.
                    payload = self.signed_text() if self.scanned_as_text() else self.signed_bytes
                    qr_data = ur.new_bytes(payload)
                else:
                    raise RuntimeError('Unknown UR type: {}'.format(self.ur_type))
                # The binary PSBT fit its buffer, but the encoder takes less, and text is longer.
                fits = fits_in_ur(payload)

            if not fits:
                await self.offer_microsd(self.TOO_LARGE_FOR_QR)
                return

            result = await ShowQRPage(qr_type=qr_type,
                                      qr_data=qr_data,
                                      statusbar={'title': 'SIGNED'},
                                      left_micron=microns.MicroSD,
                                      right_micron=microns.Checkmark).show()
        except MemoryError as e:
            from utils import with_technical_details
            await self.offer_microsd(with_technical_details(self.TOO_LARGE_FOR_QR, e))
            return

        if not result:
            self.goto(self.save_to_microsd)
            return

        if self.written:
            self.set_result(True)
            return

        self.goto(self.confirm_finished)

    async def confirm_finished(self):
        # Unless it was saved to microSD, the signed PSBT is only in memory, and ending the
        # flow loses it: a checkmark pressed by mistake would mean signing all over again.
        # Short enough to show under the icon without scrolling.
        if not await self.show_signed("Did your wallet scan the signed transaction?\n\nPassport won't save it."):
            self.back()
            return

        self.set_result(True)

    async def save_to_microsd(self):
        from flows import SaveToMicroSDFlow
        from flows.sign_psbt_flow import signed_psbt_filename
        from pages import ErrorPage
        from utils import get_folder_path
        from public_constants import DIR_TRANSACTIONS
        import microns

        gc.collect()

        # Check that the psbt has been written
        if self.written:
            self.goto(self.show_success)
            return

        try:
            self.filename = await SaveToMicroSDFlow(filename=signed_psbt_filename('QR', self.is_comp),
                                                    write_fn=self.write_signed_text,
                                                    success_text="PSBT",
                                                    path=get_folder_path(DIR_TRANSACTIONS),
                                                    automatic=False,
                                                    auto_prompt=True,
                                                    progress_text=self.SAVING,
                                                    failure_text=self.SAVE_FAILED).run()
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
        from psbt_display import format_signed_psbt_message

        result = await self.show_signed(format_signed_psbt_message(self.filename))
        if not result:
            self.goto(self.show_signed_transaction)
            return

        self.set_result(True)
