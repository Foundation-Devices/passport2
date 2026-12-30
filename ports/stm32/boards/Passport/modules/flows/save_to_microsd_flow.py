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
                 failure_text=None):  # Shown on a write error, with the error and file name as details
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
        self.failure_text = failure_text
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
        from pages import ErrorPage
        from utils import spinner_task, ensure_folder_exists
        from errors import Error
        from tasks import custom_microsd_write_task

        if self.data:
            self.write_fn = self.default_write_fn

        written = False

        for path in [self.path, None]:
            try:
                with CardSlot() as card:
                    ensure_folder_exists(self.path)
                    self.out_full, _ = card.pick_filename(self.filename, path)
                    error = await spinner_task(self.progress_text,
                                               custom_microsd_write_task,
                                               args=[self.out_full, self.write_fn],
                                               show_progress=self.show_progress)
                    if error is Error.MICROSD_CARD_MISSING:
                        raise CardMissingError()
                    elif error is Error.OUT_OF_MEMORY_ERROR:
                        raise MemoryError('out of memory')
                    elif error is Error.FILE_WRITE_ERROR:
                        raise Exception("write task failed")
                    written = True
                    break

            except CardMissingError:
                self.goto(self.show_card_missing)
                return

            except Exception as e:
                if self.failure_text:
                    import microns
                    from psbt_display import TOO_LARGE
                    from utils import with_technical_details

                    # Only transactions have a failure_text, and it asks to check the card,
                    # but the card is fine when memory ran out.
                    failure_text = TOO_LARGE if isinstance(e, MemoryError) else self.failure_text
                    # It has a details page, so it waits for the user.
                    text = with_technical_details(failure_text, '{}\n{}'.format(e, self.filename))
                    await ErrorPage(text=text, right_micron=microns.Checkmark).show()
                else:
                    await ErrorPage(text='Failed to write file: {}'.format(e),
                                    right_micron=self.show_check) \
                        .show(auto_close_timeout=self.auto_timeout)
                self.set_result(None)
                return

        if written:
            self.goto(self.success)
        else:
            await ErrorPage("Failed to write file.",
                            right_micron=self.show_check) \
                .show(auto_close_timeout=self.auto_timeout)

    async def success(self):
        from pages import SuccessPage
        from utils import escape_text

        await SuccessPage(text='Saved {} as {}'.format(self.success_text, escape_text(self.out_full)),
                          right_micron=self.show_check) \
            .show(auto_close_timeout=self.auto_timeout)
        self.set_result(self.out_full)
