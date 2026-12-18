# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# setting_page.py - A ChooserPage that can get the current value from settings and save it to settings.

from pages import ChooserPage
import common


class SettingPage(ChooserPage):
    def __init__(self, card_header=None, statusbar=None, options=[],
                 setting_name=None, default_value=None, on_change=None, scroll_fix=False, text=None):
        self.setting_name = setting_name
        self.default_value = default_value

        super().__init__(
            card_header=card_header,
            statusbar=statusbar,
            options=options,
            initial_value=self.get_setting(),
            on_change=self._on_setting_change,
            scroll_fix=scroll_fix,
            text=text)

        self.on_setting_change = on_change

    def _on_setting_change(self, selected_value):
        if self.setting_name is not None:
            self.save_setting(selected_value)

        if self.on_setting_change is not None:
            self.on_setting_change(selected_value)

    def get_setting(self):
        return common.settings.get(self.setting_name, self.default_value)

    def save_setting(self, new_value):
        # print('SettingPage.save_setting() !!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!')
        common.settings.set(self.setting_name, new_value)
