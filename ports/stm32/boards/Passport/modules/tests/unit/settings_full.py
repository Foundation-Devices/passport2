# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Accounts, multisig wallets and wallet policies share one settings record. When a change
# doesn't fit, adding or renaming an account says so and keeps the old accounts, in memory
# and after a restart. A background save that doesn't fit says so too, writes nothing, and
# the next change that fits saves everything.

import common
import ext_settings
import pages
import ujson
import uasyncio as asyncio

from errors import Error
from ext_settings import ExtSettings
from tasks.rename_account_task import rename_account_task
from tasks.save_new_account_task import save_new_account_task


class MockFlash:
    def __init__(self, size):
        self.data = bytearray(b'\xff' * size)

    def read(self, address, buf):
        buf[:] = self.data[address:address + len(buf)]

    def write(self, address, buf):
        for i in range(len(buf)):
            self.data[address + i] &= buf[i]

    def wait_done(self):
        pass

    def is_busy(self):
        return False

    def sector_erase(self, address):
        self.data[address:address + 4096] = b'\xff' * 4096


SLOT_SIZE = 1024
SLOT_START = 4096
SLOTS = range(SLOT_START, SLOT_START + 8 * SLOT_SIZE, SLOT_SIZE)
XFP = 0x0A5DC573
ACCOUNTS = [{'name': 'Primary', 'acct_num': 0, 'xfp': XFP}, {'name': 'Savings', 'acct_num': 1, 'xfp': XFP}]


def nearly_full():
    # Saved settings with 5 bytes to spare: less than any account or name change needs.
    common.sf = MockFlash(SLOT_START + 8 * SLOT_SIZE)
    settings = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
    settings.current.update({'xfp': XFP, 'accounts': [dict(a) for a in ACCOUNTS], 'filler': ''})
    spare = settings.max_json_len - len(ujson.dumps(settings.current)) - 5
    settings.current['filler'] = 'x' * spare
    settings.save()
    return settings


def json_len(d):
    out = ext_settings._JSONWriter(bytearray(2 * SLOT_SIZE), 2 * SLOT_SIZE)
    out.value(d)
    return out.pos


def at_revision(rev, name, loop=None):
    # Saved at revision rev, with exactly enough room for account 1 to be named name at the next.
    common.sf = MockFlash(SLOT_START + 8 * SLOT_SIZE)
    settings = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE, loop=loop)
    settings.current.update({'_revision': rev - 2, 'xfp': XFP, 'accounts': [dict(a) for a in ACCOUNTS],
                             'filler': ''})
    renamed = dict(settings.current, _revision=rev + 1, accounts=[ACCOUNTS[0], dict(ACCOUNTS[1], name=name)])
    settings.current['filler'] = 'x' * (settings.max_json_len - json_len(renamed))
    settings.save()
    assert settings.get('_revision') == rev
    return settings


def unreadable(address, buf):
    raise OSError(5)


def restarted():
    settings = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
    settings.load()
    return settings


class ErrorPage:
    shown = []

    def __init__(self, text=None, **kwargs):
        self.text = text

    async def show(self):
        ErrorPage.shown.append(self.text)


class UI:
    def __init__(self):
        self.page = 'account card'
        self.popped = []

    def get_active_page(self):
        return self.page

    def pop_page(self, page):
        self.popped.append(page)


async def run(task, *args):
    results = []

    async def on_done(error):
        results.append(error)

    await task(on_done, *args)
    return results


async def run_tests():
    original = common.settings, common.sf, common.ui, pages.ErrorPage
    try:
        # Adding an account that doesn't fit says so and changes nothing.
        common.settings = nearly_full()
        assert await run(save_new_account_task, 2, 'Travel') == [Error.USER_SETTINGS_FULL]
        assert common.settings.get('accounts') == ACCOUNTS
        assert restarted().get('accounts') == ACCOUNTS

        # Renaming one to a longer name too.
        common.settings = nearly_full()
        assert await run(rename_account_task, 1, 'Long-term savings', XFP) == [Error.USER_SETTINGS_FULL]
        assert common.settings.get('accounts') == ACCOUNTS
        assert restarted().get('accounts') == ACCOUNTS

        # With room, both are saved.
        common.settings.remove('filler')
        assert await run(save_new_account_task, 2, 'Travel') == [None]
        assert await run(rename_account_task, 1, 'Long-term savings', XFP) == [None]
        expected = [ACCOUNTS[0], dict(ACCOUNTS[1], name='Long-term savings'),
                    {'name': 'Travel', 'acct_num': 2, 'xfp': XFP}]
        assert common.settings.get('accounts') == expected
        assert restarted().get('accounts') == expected

        # Each save writes two copies, the second one revision later. A rename that only fits
        # at revision 9 leaves no room for the copy at revision 10, so nothing is written.
        common.settings = at_revision(8, 'Long-term savings')
        assert await run(rename_account_task, 1, 'Long-term savings', XFP) == [Error.USER_SETTINGS_FULL]
        assert common.settings.get('accounts') == ACCOUNTS
        assert restarted().get('accounts') == ACCOUNTS

        # One character shorter, both copies fit.
        common.settings = at_revision(8, 'Long-term savings')
        assert await run(rename_account_task, 1, 'Long-term saving', XFP) == [None]
        expected = [ACCOUNTS[0], dict(ACCOUNTS[1], name='Long-term saving')]
        assert common.settings.get('accounts') == expected
        assert restarted().get('accounts') == expected

        # Starting at revision 96, a rejected rename leaves the revision there, and its background
        # save nothing to write. So a retry with a name that fits at 97 and 98 is saved.
        common.settings = at_revision(96, 'Long-term saving', loop=asyncio.get_event_loop())
        assert await run(rename_account_task, 1, 'Long-term savings', XFP) == [Error.USER_SETTINGS_FULL]
        await asyncio.sleep_ms(300)
        assert await run(rename_account_task, 1, 'Long-term saving', XFP) == [None]
        await asyncio.sleep_ms(300)
        assert restarted().get('accounts') == [ACCOUNTS[0], dict(ACCOUNTS[1], name='Long-term saving')]

        # A save that fails before writing anything, here on flash it can't read, keeps the
        # revision too.
        settings = at_revision(96, 'Long-term saving')
        common.sf.read = unreadable
        try:
            settings.save()
        except OSError:
            pass
        else:
            raise AssertionError('The save should fail')
        assert settings.get('_revision') == 96

        # A background save that doesn't fit is shown, then the page under it comes back.
        settings = common.settings = nearly_full()
        common.ui, pages.ErrorPage = UI(), ErrorPage
        settings.set('device_name', 'Front desk')
        await settings.write_out()
        assert ErrorPage.shown == [ext_settings.SETTINGS_FULL]
        assert common.ui.popped == ['account card']
        assert settings.get('_revision') == 2
        # Nothing was written: the last save is kept whole.
        saved = restarted()
        assert saved.get('accounts') == ACCOUNTS
        assert saved.get('device_name') is None
        assert len(saved.get('filler')) > 0

        # The next change that fits saves everything that is pending.
        settings.remove('filler')
        await settings.write_out()
        assert ErrorPage.shown == [ext_settings.SETTINGS_FULL]
        saved = restarted()
        assert saved.get('device_name') == 'Front desk'
        assert saved.get('filler') is None
        assert saved.get('accounts') == ACCOUNTS

        return_value.write(b'OK')
    finally:
        common.settings, common.sf, common.ui, pages.ErrorPage = original


asyncio.run(run_tests())
