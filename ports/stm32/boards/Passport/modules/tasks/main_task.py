# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# main_task.py - Run the main UI from startup based on device state


async def main_task():
    import common
    from flows import MainFlow
    from uasyncio import sleep_ms

    # Check for terms, then start terms flow

    # MainFlow handles setup, SCV, Login, then main UI
    num_cards = common.ui.create_single_card(MainFlow)

    # Start the first card_task
    common.ui.start_card_task(card_idx=num_cards - 1)

    await sleep_ms(100)
    common.system.enable_lv_refresh(True)
