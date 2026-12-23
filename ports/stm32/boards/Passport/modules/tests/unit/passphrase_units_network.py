# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A passphrase wallet starts with the units and network in use. Changing them with the
# passphrase active never changes the main wallet's, which are back once it's cleared.

import common
import stash
import uasyncio as asyncio

from ext_settings import ExtSettings
from pages import ChainSettingPage, UnitsSettingPage
from tasks import apply_passphrase_task

# abandon ... about
SECRET = stash.SecretStash.encode(seed_bits=bytes(16))


class Seed:
    def is_secret_blank(self):
        return False

    def fetch(self):
        return bytearray(SECRET)


class MockUI:
    def update_cards_on_top_level(self):
        pass


# The pages without their widgets.
class UnitsPage(UnitsSettingPage):
    def __init__(self):
        self.setting_name = 'units'


class ChainPage(ChainSettingPage):
    def __init__(self):
        self.setting_name = 'chain'


def apply(passphrase):
    errors = []

    async def on_done(error):
        errors.append(error)

    asyncio.run(apply_passphrase_task(on_done, passphrase))
    assert errors == [None]


def select(units, chain):
    UnitsPage().save_setting(units)
    ChainPage().save_setting(chain)


def check(units, chain):
    # The extended public key is the network's own.
    assert settings.get('units') == units and settings.get('chain') == chain
    assert settings.get('xpub')[:4] == {'BTC': 'xpub', 'TBTC': 'tpub'}[chain]


def check_session():
    select('sats', 'TBTC')
    apply('one')
    check('sats', 'TBTC')

    # Another passphrase keeps the changes made with the first.
    select('btc', 'BTC')
    check('btc', 'BTC')
    apply('two')
    check('btc', 'BTC')

    apply('')
    check('sats', 'TBTC')
    assert settings.get('base_chain') is None

    # Without a passphrase, changes last.
    select('btc', 'BTC')
    apply('one')
    select('sats', 'TBTC')
    apply('')
    check('btc', 'BTC')


originals = (common.settings, common.pa, common.ui)
try:
    common.pa = Seed()
    common.ui = MockUI()
    common.settings = settings = ExtSettings(slots=[], slot_size=8192)
    check_session()

    # The units chosen with a passphrase active aren't among the settings saved to flash.
    apply('one')
    select('sats', 'TBTC')
    assert settings.current.get('units') == 'btc'

    # A temporary seed starts with what the passphrase wallet uses.
    settings.enter_temporary_mode()
    settings.set_volatile('temporary_seed', bytearray(SECRET))
    assert settings.get('units') == 'sats' and settings.get('chain') == 'TBTC'
    check_session()
    settings.exit_temporary_mode()
    check('sats', 'TBTC')
    apply('')
    check('btc', 'BTC')
finally:
    common.settings, common.pa, common.ui = originals

return_value.write(b'OK')
