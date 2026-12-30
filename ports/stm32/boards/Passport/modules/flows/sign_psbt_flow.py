# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# sign_psbt_flow.py - The steps that signing with QR codes and with microSD share

from flows import Flow
import gc


async def copy_psbt_to_flash(medium, copy_task, psbt_input):
    # Copy a PSBT to flash, from the scanned data or the file's path, to sign it or to
    # load it. Returns its length and the encoder that writes it back as it came, or
    # None once the user has seen why it couldn't be copied.
    from utils import spinner_task
    from public_constants import TXN_INPUT_OFFSET
    from errors import Error
    from pages import ErrorPage

    gc.collect()  # Try to avoid excessive fragmentation

    (psbt_len, output_encoder, error) = await spinner_task(
        'Reading transaction', copy_task, args=[None, psbt_input, TXN_INPUT_OFFSET])
    if error is None:
        return (psbt_len, output_encoder)

    if error == Error.PSBT_TOO_LARGE:
        await ErrorPage(text='This transaction is too large for Passport to sign.').show()
    elif medium == 'microSD':
        # Also when the card was taken out during the copy.
        await ErrorPage(text="Couldn't read this transaction. Keep the microSD card inserted and try again.").show()
    else:
        await ErrorPage(text="Couldn't read this transaction. Scan it again.").show()
    return None


def signed_psbt_filename(base, is_complete):
    # A PSBT still missing signatures keeps a single -part name however often it's
    # signed. A complete one gets -signed and isn't offered for signing again.
    if is_complete:
        return base + '-signed.psbt'
    return base.replace('-part', '') + '-part.psbt'


class SignPsbtFlow(Flow):
    # The PSBT arrives by QR code or microSD and goes back the same way. In between,
    # it's copied to flash and signed there. Subclasses get it into self.psbt_input,
    # go to copy_to_flash, and return the signed PSBT in their return_psbt state. Their
    # TOO_LARGE_FOR_QR says what to do when it's too large to show as QR codes.
    SAVING = 'Saving transaction to microSD'
    SAVE_FAILED = ("Couldn't save the transaction to microSD. "
                   'Check the card is inserted and has space, then try again.')
    # No restart: the signed PSBT is only in memory.
    SAVE_OUT_OF_MEMORY = "Passport ran out of memory and couldn't save the transaction. Try again."

    def __init__(self, initial_state, name, medium, copy_task):
        super().__init__(initial_state=initial_state, name=name)
        self.medium = medium
        self.copy_task = copy_task
        # What copy_task reads: the scanned data, or the file's path.
        self.psbt_input = None
        self.psbt = None
        # Whether we signed any input. If not, the PSBT came with our signatures already.
        self.added_signature = False

    async def copy_to_flash(self):
        copied = await copy_psbt_to_flash(self.medium, self.copy_task, self.psbt_input)
        # Scanned data can be large, and the PSBT is in flash now.
        self.psbt_input = None
        if copied is None:
            self.set_result(False)
            return

        (self.psbt_len, self.output_encoder) = copied
        gc.collect()  # Try to avoid excessive fragmentation
        import qalog
        qalog.log_heap('before the review')
        self.goto(self.sign)

    async def sign(self):
        from flows import SignPsbtCommonFlow

        # This flow validates and signs if all goes well, and returns the signed psbt
        self.psbt = await SignPsbtCommonFlow(self.psbt_len).run()

        gc.collect()
        import qalog
        qalog.log_heap('after the review')

        if self.psbt is None:
            self.set_result(False)
        else:
            self.added_signature = self.psbt.signs_any
            self.goto(self.return_psbt)

    async def serialize_for_qr(self, output_encoder):
        # Serializes the signed PSBT into the buffer QR codes are shown from. Returns it,
        # or None once the user has seen why it couldn't be.
        from foundation import FixedBytesIO
        from passport import mem

        try:
            with FixedBytesIO(mem.psbt_output) as bfd:
                with output_encoder(bfd) as fd:
                    self.psbt.serialize(fd)
                    bfd.seek(0)
                    return bfd.getvalue()
        except MemoryError as e:
            await self.show_too_large_for_qr(e)
        except OSError:
            # FixedBytesIO is full.
            await self.show_too_large_for_qr()
        return None

    async def show_too_large_for_qr(self, error=None):
        from pages import ErrorPage
        from utils import with_technical_details

        await ErrorPage(text=with_technical_details(self.TOO_LARGE_FOR_QR, error)).show()

    async def confirm_finished(self):
        # Unless it was saved to microSD, the signed PSBT is only in memory, and ending the
        # flow loses it: a checkmark pressed by mistake would mean signing all over again.
        # Short enough to show under the icon without scrolling.
        if not await self.show_signed("Did your wallet scan the signed transaction?\n\nPassport won't save it."):
            self.back()
            return

        self.set_result(True)

    async def show_signed(self, msg):
        import microns
        from lvgl import LARGE_ICON_SUCCESS
        from styles.colors import DEFAULT_LARGE_ICON_COLOR
        from pages import LongTextPage
        from utils import escape_text

        return await LongTextPage(text=escape_text(msg),  # It has file names
                                  centered=True,
                                  card_header={'title': 'Signature added' if self.added_signature
                                               else 'Already signed'},
                                  left_micron=microns.ScanQR,
                                  right_micron=microns.Checkmark,
                                  icon=LARGE_ICON_SUCCESS,
                                  icon_color=DEFAULT_LARGE_ICON_COLOR).show()
