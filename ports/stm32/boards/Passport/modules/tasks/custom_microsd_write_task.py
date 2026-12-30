# SPDX-FileCopyrightText: © 2023 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# custom_microsd_write_task.py - Use a custom function to writte to the microsd.


async def custom_microsd_write_task(on_done, filename, write_fn):
    # What write_fn raises reaches the caller of spinner_task().
    write_fn(filename)
    await on_done(None)
