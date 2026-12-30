# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# sign_psbt_microsd_flow.py - Sign a PSBT from a microSD card

from flows.sign_psbt_flow import SignPsbtFlow


class SignPsbtMicroSDFlow(SignPsbtFlow):
    TOO_LARGE_FOR_QR = ('This transaction is too large to show as a QR code. '
                        'Use the file saved on your microSD card.')

    def __init__(self):
        from tasks import copy_psbt_file_to_external_flash_task

        super().__init__(initial_state=self.choose_file, name='SignPsbtMicroSDFlow', medium='microSD',
                         copy_task=copy_psbt_file_to_external_flash_task)

    async def choose_file(self):
        from flows import FilePickerFlow

        result = await FilePickerFlow(show_folders=True, suffix='psbt', filter_fn=None).run()
        if result is None:
            self.set_result(False)
            return

        _filename, full_path, is_folder = result
        if not is_folder:
            self.file_path = full_path
            self.psbt_input = full_path
            self.goto(self.copy_to_flash)

    async def return_psbt(self):
        from files import securely_blank_file
        from flows import SaveToMicroSDFlow
        from flows.sign_psbt_flow import signed_psbt_filename

        orig_path, basename = self.file_path.rsplit('/', 1)
        base = basename.rsplit('.', 1)[0]
        self.out2_fn = None
        self.out_fn = None

        # Try to put back into same spot, but also do top-of-card
        is_comp = self.psbt.is_complete()
        target_fname = signed_psbt_filename(base, is_comp)

        saved = await SaveToMicroSDFlow(filename=target_fname,
                                        write_fn=self.write_psbt_fn,
                                        success_text="PSBT",
                                        path=orig_path,
                                        automatic=False,
                                        auto_prompt=True,
                                        show_progress=True,
                                        progress_text=self.SAVING,
                                        failure_text=self.SAVE_FAILED).run()
        if not saved:
            # SaveToMicroSDFlow has shown why, and this state runs again.
            return

        if is_comp:
            target2_fname = base + '-final.txn'
            saved = await SaveToMicroSDFlow(filename=target2_fname,
                                            write_fn=self.write_final_fn,
                                            success_text="transaction",
                                            path=orig_path,
                                            automatic=False,
                                            auto_prompt=True,
                                            show_progress=True,
                                            progress_text=self.SAVING,
                                            failure_text=self.SAVE_FAILED).run()

        # Without the transaction, the signed PSBT is still enough to send it. The original
        # stays then, to try again.
        if saved and self.added_signature:
            securely_blank_file(self.file_path)
        self.goto(self.show_success)

    def write_psbt_fn(self, filename):
        from files import SameTimeAs

        # Attempt to write-out the transaction
        with SameTimeAs(self.file_path), self.output_encoder(open(filename, 'wb')) as fd:
            # save as updated PSBT
            self.psbt.serialize(fd)
        self.out_fn = filename

    def write_final_fn(self, filename):
        from files import SameTimeAs
        from utils import HexWriter
        import qalog

        qalog.log_heap('before the final transaction is saved')
        # write out as hex too, if it's final
        with SameTimeAs(self.file_path), HexWriter(open(filename, 'w+t')) as fd:
            # save transaction, in hex
            self.txid = self.psbt.finalize(fd)
        self.out2_fn = filename

    async def show_success(self):
        from psbt_display import format_signed_psbt_message
        msg = format_signed_psbt_message(self.out_fn, self.out2_fn,
                                         self.txid if self.out2_fn else None)

        if not await self.show_signed(msg):
            self.goto(self.show_qr)
            return

        self.set_result(self.psbt)

    async def show_qr(self):
        from data_codecs.qr_type import QRType
        from data_codecs.ur2_codec import fits_in_ur
        from foundation import ur
        from pages import ErrorPage, ShowQRPage
        import microns

        # A psbt UR holds the PSBT in binary, whatever the file's encoding.
        signed_bytes = await self.serialize_for_qr(lambda fd: fd)
        if signed_bytes is not None and not fits_in_ur(signed_bytes):
            # It fit its buffer, but the encoder takes less.
            await ErrorPage(text=self.TOO_LARGE_FOR_QR).show()
            signed_bytes = None
        shown = False
        if signed_bytes is not None:
            try:
                shown = await ShowQRPage(qr_type=QRType.UR2,
                                         qr_data=ur.new_psbt(signed_bytes),
                                         statusbar={'title': 'SIGNED'},
                                         right_micron=microns.Checkmark).show()
            except MemoryError as e:
                from utils import with_technical_details
                await ErrorPage(text=with_technical_details(self.TOO_LARGE_FOR_QR, e)).show()

        if shown:
            self.set_result(self.psbt)
        else:
            self.back()
