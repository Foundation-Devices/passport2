# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# sign_psbt_microsd_flow.py - Sign a PSBT from a microSD card

from flows.sign_psbt_flow import SignPsbtFlow


class SignPsbtMicroSDFlow(SignPsbtFlow):
    TOO_LARGE_FOR_QR = ('This transaction is too large to show as a QR code. '
                        'Use the file saved on your microSD card.')
    TOO_LARGE_NOT_SAVED = ('This transaction is too large to show as a QR code. '
                           'Check the microSD card is inserted and has space, then try again.')

    def __init__(self):
        from tasks import copy_psbt_file_to_external_flash_task

        super().__init__(initial_state=self.choose_file, name='SignPsbtMicroSDFlow', medium='microSD',
                         copy_task=copy_psbt_file_to_external_flash_task)
        # The card the PSBT came from, to erase the original on it.
        self.card_id = None

    async def choose_file(self):
        from files import CardMissingError, CardSlot
        from flows import FilePickerFlow

        result = await FilePickerFlow(show_folders=True, suffix='psbt', filter_fn=None).run()
        if result is None:
            self.set_result(False)
            return

        _filename, full_path, is_folder = result
        if not is_folder:
            self.file_path = full_path
            self.psbt_input = full_path
            try:
                with CardSlot() as card:
                    self.card_id = card.card_id()
            except CardMissingError:
                pass  # Copying the file says so.
            self.goto(self.copy_to_flash)

    async def return_psbt(self):
        from files import CardMissingError, securely_blank_file
        from flows import SaveToMicroSDFlow
        from flows.sign_psbt_flow import signed_psbt_filename
        import microns

        orig_path, basename = self.file_path.rsplit('/', 1)
        base = basename.rsplit('.', 1)[0]
        self.out2_fn = None

        # Try to put back into same spot, but also do top-of-card
        is_comp = self.psbt.is_complete()
        target_fname = signed_psbt_filename(base, is_comp)

        self.out_fn = await SaveToMicroSDFlow(filename=target_fname,
                                              write_fn=self.write_psbt_fn,
                                              success_text="PSBT",
                                              path=orig_path,
                                              automatic=False,
                                              auto_prompt=True,
                                              show_progress=True,
                                              progress_text=self.SAVING,
                                              failure_text=self.SAVE_FAILED,
                                              out_of_memory_text=self.SAVE_OUT_OF_MEMORY,
                                              left_micron=microns.ScanQR).run()
        if not self.out_fn:
            # The signed PSBT is only in memory, and the user chose the QR codes. Going
            # back from them saves it again.
            self.goto(self.show_qr)
            return

        if is_comp:
            target2_fname = base + '-final.txn'
            self.out2_fn = await SaveToMicroSDFlow(filename=target2_fname,
                                                   write_fn=self.write_final_fn,
                                                   success_text="transaction",
                                                   path=orig_path,
                                                   automatic=False,
                                                   auto_prompt=True,
                                                   show_progress=True,
                                                   progress_text=self.SAVING,
                                                   failure_text=self.SAVE_FAILED,
                                                   out_of_memory_text=self.SAVE_OUT_OF_MEMORY).run()

        # Without the transaction, the signed PSBT is still enough to send it. The original
        # stays then, to try again.
        if (self.out2_fn or not is_comp) and self.added_signature:
            try:
                securely_blank_file(self.file_path, self.card_id)
            except (CardMissingError, OSError):
                pass  # The card was taken out, so the original stays.
        self.goto(self.show_success)

    def write_psbt_fn(self, filename):
        from files import SameTimeAs

        # Attempt to write-out the transaction
        with SameTimeAs(self.file_path), self.output_encoder(open(filename, 'wb')) as fd:
            # save as updated PSBT
            self.psbt.serialize(fd)

    def write_final_fn(self, filename):
        from files import SameTimeAs
        from utils import HexWriter
        import qalog

        qalog.log_heap('before the final transaction is saved')
        # write out as hex too, if it's final
        with SameTimeAs(self.file_path), HexWriter(open(filename, 'w+t')) as fd:
            # save transaction, in hex
            self.txid = self.psbt.finalize(fd)

    async def show_success(self):
        from psbt_display import format_signed_psbt_message
        msg = format_signed_psbt_message(self.out_fn, self.out2_fn,
                                         self.txid if self.out2_fn else None)

        if not await self.show_signed(msg):
            self.goto(self.show_qr)
            return

        self.set_result(self.psbt)

    async def show_too_large_for_qr(self, error=None):
        from pages import ErrorPage
        from utils import with_technical_details
        import microns

        if self.out_fn:
            await super().show_too_large_for_qr(error)
        else:
            # Saving is the only way left to keep the signature.
            await ErrorPage(text=with_technical_details(self.TOO_LARGE_NOT_SAVED, error),
                            right_micron=microns.Retry).show()

    async def show_qr(self):
        # From the success page, or in place of a file that couldn't be saved. Back returns
        # to either: to the success page, or to saving.
        from data_codecs.qr_type import QRType
        from data_codecs.ur2_codec import fits_in_ur
        from foundation import ur
        from pages import ShowQRPage
        import microns

        # A psbt UR holds the PSBT in binary, whatever the file's encoding.
        signed_bytes = await self.serialize_for_qr(lambda fd: fd)
        if signed_bytes is not None and not fits_in_ur(signed_bytes):
            # It fit its buffer, but the encoder takes less.
            await self.show_too_large_for_qr()
            signed_bytes = None
        shown = False
        if signed_bytes is not None:
            try:
                shown = await ShowQRPage(qr_type=QRType.UR2,
                                         qr_data=ur.new_psbt(signed_bytes),
                                         statusbar={'title': 'SIGNED'},
                                         left_micron=microns.Back if self.out_fn else microns.MicroSD,
                                         right_micron=microns.Checkmark).show()
            except MemoryError as e:
                await self.show_too_large_for_qr(e)

        if not shown:
            self.back()
        elif self.out_fn:
            self.set_result(self.psbt)
        else:
            self.goto(self.confirm_finished)
