# SPDX-FileCopyrightText: © 2023 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# save_to_microsd_flow.py - Save a file to the microSD card

from flows import Flow


class SaveToMicroSDFlow(Flow):
    def __init__(self,
                 filename,
                 data=None,
                 write_fn=None,  # Custom function for writing, used instead of data
                 success_text="file",
                 path=None,
                 mode='',
                 automatic=False,
                 auto_prompt=None,
                 show_progress=False,  # write_fn reports progress (see progress.py)
                 progress_text=None,  # Shown while writing, instead of "Writing <success_text>"
                 failure_text=None,  # Shown when the card can't be written, instead of the one with success_text
                 out_of_memory_text=None,  # Shown when memory runs out, instead of asking to restart
                 left_micron=None):  # What the caller does instead when saving fails. The right one is then Retry.
        import microns
        from files import safe_filename
        from utils import bind, show_card_missing

        self.filename = safe_filename(filename)
        self.data = data
        self.write_fn = write_fn
        self.success_text = success_text
        self.path = path
        self.mode = mode
        self.show_progress = show_progress
        self.progress_text = progress_text or 'Writing {}'.format(success_text)
        self.failure_text = failure_text or ("Couldn't save the {} to microSD. Check the card is inserted and has "
                                             'space, then try again.').format(success_text)
        self.out_of_memory_text = out_of_memory_text or ("Passport ran out of memory and couldn't save the file. "
                                                         'Restart Passport and try again.')
        self.left_micron = left_micron  # Also used in show_card_missing
        self.out_full = None
        self.card_id = None
        # If auto_prompt isn't specified, use automatic value
        auto_prompt = auto_prompt or automatic
        self.auto_timeout = 1000 if auto_prompt else None
        self.show_check = None if auto_prompt else microns.Checkmark

        # Used in flow_show_card_missing
        self.automatic = automatic
        self.return_bool = False

        bind(self, show_card_missing)

        super().__init__(initial_state=self.check_inputs,
                         name='SaveToMicroSDFlow')

    def default_write_fn(self, filename):
        with open(self.out_full, 'w' + self.mode) as fd:
            fd.write(self.data)

    async def check_inputs(self):
        from pages import ErrorPage

        if (not self.data and not self.write_fn) or (self.data and self.write_fn):
            await ErrorPage("Either data or a write function is required to save a file.").show()
            self.set_result(None)
            return

        self.goto(self.save)

    async def save(self):
        from files import CardSlot, CardMissingError
        from utils import spinner_task, ensure_folder_exists
        from tasks import custom_microsd_write_task

        if self.data:
            self.write_fn = self.default_write_fn

        if self.out_full:
            # The last try was cut off by taking the card out. It may be back.
            self.delete_cut_off_file()

        try:
            with CardSlot() as card:
                self.card_id = card.card_id()
                self.out_full = None
                ensure_folder_exists(self.path)
                self.out_full, _ = card.pick_filename(self.filename, self.path)
                await spinner_task(self.progress_text,
                                   custom_microsd_write_task,
                                   args=[self.out_full, self.write_fn],
                                   show_progress=self.show_progress)
        except CardMissingError:
            self.goto(self.show_card_missing)
        except Exception as e:
            if not await self.show_failure(e):
                self.set_result(None)
            # Otherwise this state saves the file again.
        else:
            self.goto(self.success)

    def delete_cut_off_file(self):
        # It would pass for a saved one.
        from files import CardSlot
        from uos import remove

        try:
            with CardSlot() as card:
                if card.card_id() == self.card_id:
                    remove(self.out_full)
        except Exception:
            pass  # The card was taken out, or the file was never created

    async def show_failure(self, error):
        # True to try again.
        import microns
        from pages import ErrorPage
        from utils import with_technical_details
        import qalog
        qalog.log('SAVE', 'failed: {} {}'.format(repr(error), self.filename))

        self.delete_cut_off_file()

        text = self.out_of_memory_text if isinstance(error, MemoryError) else self.failure_text
        # Nothing was saved, so this waits for the user even in an automatic backup.
        result = await ErrorPage(text=with_technical_details(text, '{}\n{}'.format(error, self.filename)),
                                 left_micron=self.left_micron,
                                 right_micron=microns.Retry if self.left_micron else microns.Checkmark).show()
        return result and self.left_micron is not None

    async def success(self):
        from pages import SuccessPage
        from utils import escape_text

        await SuccessPage(text='Saved {} as {}'.format(self.success_text, escape_text(self.out_full)),
                          right_micron=self.show_check) \
            .show(auto_close_timeout=self.auto_timeout)
        self.set_result(self.out_full)
