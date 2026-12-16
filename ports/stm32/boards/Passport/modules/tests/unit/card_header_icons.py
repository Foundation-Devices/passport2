# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# In testnet mode the account and extension cards show the testnet icon in their
# header, before the passphrase icon when a passphrase is in use. Choosing the
# network refreshes the cards, and the title stays centred, clear of both icons.

import common
import lvgl as lv
import stash
import utils
from display import Display
from extensions.extensions import supported_extensions
from pages import ChainSettingPage
from ui import UI
from views import Card


class Settings:
    temporary_mode = False

    def __init__(self, chain):
        self.values = {'chain': chain, 'xfp': 1}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set_volatile(self, key, value):
        self.values[key] = value


class Cards:
    # What UI.update_cards() uses of the UI besides itself.
    active_card_idx = 0
    update_cards_pending = False

    def make_settings_card(self):
        return {}

    def set_card_header(self, **kwargs):
        pass

    def set_cards(self, card_descs, active_idx):
        self.card_descs = card_descs

    def update_cards_on_top_level(self):
        self.update_cards_pending = True


class ChainPage:
    setting_name = 'chain'


class NoSecrets:
    def __init__(self):
        raise ValueError('no secrets')


def header_icons(chain, passphrase):
    # The left icons of the account card, which the enabled extension card shares.
    common.settings = Settings(chain)
    utils.is_passphrase_active = lambda: passphrase
    cards = Cards()
    UI.update_cards(cards)
    account, extension = cards.card_descs[1:3]
    assert extension is supported_extensions[0]['card']
    assert extension['icon'] == account.get('icon'), (extension['icon'], account.get('icon'))
    return account.get('icon')


def coords(view):
    area = lv.area_t()
    view.lvgl_root.get_coords(area)
    return area


def check_header(icons):
    # The icons sit side by side from the left edge, and the title is centred
    # between them and the Bitcoin icon on the right.
    card = Card(title='Primary', icon=icons, right_icon='ICON_BITCOIN')
    card.mount(lv.scr_act())
    try:
        card.lvgl_root.set_size(228, 280)
        card.lvgl_root.update_layout()
        header = card.header
        left = coords(header).x1 + header.lvgl_root.get_style_pad_left(lv.PART.MAIN)
        right = coords(header).x2 - header.lvgl_root.get_style_pad_right(lv.PART.MAIN)
        children = header.children
        assert len(children) == len(icons) + 2, children
        x = left
        for icon_view in children[:len(icons)]:
            area = coords(icon_view)
            assert area.x1 == x, (area.x1, x)
            x = area.x2 + 1
        title = coords(children[-2])
        assert x <= title.x1 and title.x2 < coords(children[-1]).x1, (x, title.x1, title.x2)
        assert abs((title.x1 - left) - (right - title.x2)) <= 1, (left, title.x1, title.x2, right)
    finally:
        card.unmount()


originals = (common.settings, common.ui, utils.is_passphrase_active, utils.has_seed, utils.get_accounts_by_xfp,
             utils.is_extension_enabled, stash.SensitiveValues)
try:
    utils.has_seed = lambda: True
    utils.get_accounts_by_xfp = lambda xfp: [{'name': 'Primary', 'acct_num': 0, 'xfp': xfp}]
    utils.is_extension_enabled = lambda name: name == supported_extensions[0]['name']
    assert header_icons('BTC', False) is None
    assert header_icons('BTC', True) == ['ICON_PASSPHRASE']
    assert header_icons('TBTC', False) == ['ICON_TESTNET']
    assert header_icons('TBTC', True) == ['ICON_TESTNET', 'ICON_PASSPHRASE']

    common.ui = Cards()
    stash.SensitiveValues = NoSecrets
    ChainSettingPage.save_setting(ChainPage(), 'TBTC')
    assert common.settings.get('chain') == 'TBTC'
    assert common.ui.update_cards_pending

    Display()
    check_header(['ICON_PASSPHRASE'])
    check_header(['ICON_TESTNET', 'ICON_PASSPHRASE'])
finally:
    (common.settings, common.ui, utils.is_passphrase_active, utils.has_seed, utils.get_accounts_by_xfp,
     utils.is_extension_enabled, stash.SensitiveValues) = originals
    supported_extensions[0]['card'].pop('icon', None)
return_value.write(b'OK')
