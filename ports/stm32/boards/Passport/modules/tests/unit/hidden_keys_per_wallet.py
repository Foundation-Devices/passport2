# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Show Hidden applies to the wallet it was turned on in. Applying, changing or clearing a
# passphrase opens another wallet, which starts with its hidden keys hidden.

import common

from ext_settings import ExtSettings
from menus import key_manager_menu
from utils import are_hidden_keys_showing, toggle_showing_hidden_keys


class MockUI:
    def update_cards_on_top_level(self):
        pass


MAIN, OTHER = 0x11111111, 0x22222222


def key(name, index, xfp, hidden):
    return {'name': name, 'index': index, 'tn': 0, 'xfp': xfp, 'hidden': hidden}


def shown():
    return [item['label'] for item in key_manager_menu() if item['label'] not in ('New Key', 'Manage')]


settings = ExtSettings(slots=[], slot_size=8192)
originals = (common.settings, common.ui)
try:
    common.settings, common.ui = settings, MockUI()
    settings.set('derived_keys', [key('Main', 0, MAIN, False), key('Main hidden', 1, MAIN, True),
                                  key('Other', 0, OTHER, False), key('Other hidden', 1, OTHER, True)])

    settings.set_volatile('xfp', MAIN)
    assert not are_hidden_keys_showing()
    assert shown() == ['Main (0)']
    toggle_showing_hidden_keys()
    assert are_hidden_keys_showing()
    assert shown() == ['Main (0)', 'Main hidden (1)']

    # Another wallet starts with its own hidden.
    settings.set_volatile('xfp', OTHER)
    assert not are_hidden_keys_showing()
    assert shown() == ['Other (0)']

    # Turned on here, it's off in the first one.
    toggle_showing_hidden_keys()
    assert shown() == ['Other (0)', 'Other hidden (1)']
    settings.set_volatile('xfp', MAIN)
    assert shown() == ['Main (0)']

    toggle_showing_hidden_keys()
    assert are_hidden_keys_showing()
    toggle_showing_hidden_keys()
    assert not are_hidden_keys_showing()
    assert shown() == ['Main (0)']

    # No wallet, nothing to show.
    settings.set_volatile('xfp', None)
    assert not are_hidden_keys_showing()
finally:
    common.settings, common.ui = originals

return_value.write(b'OK')
