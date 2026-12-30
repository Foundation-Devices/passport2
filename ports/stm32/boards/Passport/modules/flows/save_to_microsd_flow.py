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
                 failure_text=None):  # Shown when the card can't be written, instead of the one with success_text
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
        self.out_full = None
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

        self.out_full = None
        try:
            with CardSlot() as card:
                ensure_folder_exists(self.path)
                self.out_full, _ = card.pick_filename(self.filename, self.path)
                await spinner_task(self.progress_text,
                                   custom_microsd_write_task,
                                   args=[self.out_full, self.write_fn],
                                   show_progress=self.show_progress)
        except CardMissingError:
            self.goto(self.show_card_missing)
        except Exception as e:
            await self.show_failure(e)
            self.set_result(None)
        else:
            self.goto(self.success)

    async def show_failure(self, error):
        import microns
        from pages import ErrorPage
        from utils import delete_file, with_technical_details

        try:
            # A file that was cut off would pass for a saved one.
            delete_file(self.out_full)
        except Exception:
            pass  # The card was taken out

        import qalog
        qalog.log('SAVE', 'failed: {} {}'.format(repr(error), self.filename))
        text = self.failure_text
        if isinstance(error, MemoryError):
            text = "Passport ran out of memory and couldn't save the file. Restart Passport and try again."

        # Nothing was saved, so this waits for the user even in an automatic backup.
        await ErrorPage(text=with_technical_details(text, '{}\n{}'.format(error, self.filename)),
                        right_micron=microns.Checkmark).show()

    async def success(self):
        from pages import SuccessPage
        from utils import escape_text

        await SuccessPage(text='Saved {} as {}'.format(self.success_text, escape_text(self.out_full)),
                          right_micron=self.show_check) \
            .show(auto_close_timeout=self.auto_timeout)
        self.set_result(self.out_full)
