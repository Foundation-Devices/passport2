# SPDX-FileCopyrightText: © 2023 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# long_question_page.py

import lvgl as lv
from pages import LongTextPage
from styles.colors import DEFAULT_LARGE_ICON_COLOR
import microns


class LongQuestionPage(LongTextPage):
    # What the user accepts can go on below the fold, so it must be read to its end first.
    def __init__(
        self,
        text=None,
        icon=lv.LARGE_ICON_QUESTION,
        icon_color=DEFAULT_LARGE_ICON_COLOR,
        card_header=None,
        statusbar=None,
        left_micron=microns.Cancel,
        right_micron=microns.Checkmark,
        margins=None,
        top_margin=None,
    ):
        super().__init__(
            text=text,
            icon=icon,
            icon_color=icon_color,
            card_header=card_header,
            statusbar=statusbar,
            centered=True,
            left_micron=left_micron,
            right_micron=right_micron,
            margins=margins,
            top_margin=top_margin,
            require_scroll_to_end=True)
