# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The passphrase page after the seed words draws the whole passphrase, which users copy
# down, a '#' and the characters after it included. Its label, which reads '#' as a
# colour command, draws the same pixels as a label without colour commands that shows
# the plain passphrase.

import common
import lvgl as lv
import stash
import trezorcrypto
import uasyncio as asyncio
from display import Display
from flows.view_seed_words_flow import ViewSeedWordsFlow
from keypad import Keypad
from keypad_manager import KeypadManager
from pages import InfoPage
from passport import System
from screens import MainScreen
from ui.ui import UI

PASSPHRASE = 'test#pass'


class Settings:
    def __init__(self):
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set_volatile(self, key, value):
        self.values[key] = value


def coords(obj):
    area = lv.area_t()
    obj.get_coords(area)
    return area.x1, area.y1, area.x2, area.y2


def drawn(top, bottom):
    # The screen's rows from top to bottom as drawn. The simulator draws the whole
    # screen into one buffer, two bytes a pixel on colour and a bit on mono.
    lv.scr_act().invalidate()
    lv.refr_now(None)
    line = Display.LINE_SIZE_BYTES
    data = lv.disp_get_default().driver.draw_buf.buf1.__dereference__(line * Display.HEIGHT)
    return trezorcrypto.sha256(data[top * line:(bottom + 1) * line]).digest()


def check(page):
    obj, container = page.text_view.lvgl_root, page.container.lvgl_root
    assert obj.get_recolor()

    def show():
        lv.scr_act().update_layout()
        area = coords(obj)
        _, top, _, bottom = coords(container)
        # All of it is on the page.
        assert top <= area[1] and area[3] <= bottom, (area, top, bottom)
        return area, drawn(top, bottom)

    shown = show()
    obj.set_recolor(False)
    obj.set_text('Passphrase: ' + PASSPHRASE)
    assert show() == shown


async def run():
    stash.set_passphrase(PASSPHRASE)

    async def check_page():
        await asyncio.sleep_ms(50)
        page = common.ui.get_active_page()
        try:
            assert isinstance(page, InfoPage)
            check(page)
        finally:
            page.set_result(True)

    task = asyncio.create_task(check_page())
    flow = ViewSeedWordsFlow()
    await flow.show_passphrase()
    await task
    assert flow.result


# Each set up below, as main.py does.
NAMES = ('settings', 'system', 'display', 'keypad', 'keypad_manager', 'ui')
originals = {name: getattr(common, name, None) for name in NAMES}
try:
    common.settings = Settings()
    common.system = System()
    common.display = Display()
    common.keypad = Keypad()
    common.keypad_manager = KeypadManager()
    common.ui = UI(MainScreen())
    common.ui.create_single_card(None)
    asyncio.run(run())
finally:
    for name, value in originals.items():
        setattr(common, name, value)

return_value.write(b'OK')
