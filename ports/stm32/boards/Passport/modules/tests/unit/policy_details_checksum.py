# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A registered wallet policy's Technical details page draws its whole descriptor, the
# '#' and the eight characters of the checksum that users compare with their
# coordinator's included. Its label, which reads '#' as a colour command, draws the
# same pixels as a label without colour commands that shows the plain descriptor, on
# the first screen and on the screen the Down key scrolls to that holds the checksum.

import chains
import common
import lvgl as lv
import trezorcrypto
import uasyncio as asyncio
import utils
from display import Display
from flows.wallet_policy_flow import ViewWalletPolicyFlow
from keypad import Keypad
from keypad_manager import KeypadManager
from pages import LongTextPage
from passport import System
from registration_mac import RegistrationKey
from screens import MainScreen
from ui.ui import UI
from views import Label
from wallet_policy import MiniscriptPolicy


class Settings:
    def __init__(self):
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


class Seed:
    # The Secure Element's secret, which keys each registration's MAC.
    def fetch(self):
        return bytearray(range(1, 73))


def policy_key(seed):
    root = trezorcrypto.bip32.from_seed(seed, 'secp256k1')
    node = root.clone()
    for element in (0x80000000 | 84, 0x80000000, 0x80000000):
        node.derive(element)
    return "[%s/84'/0'/0']%s" % (utils.xfp2str(root.my_fingerprint()).lower(),
                                 chains.get_chain('BTC').serialize_public(node))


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


def check(page, policy):
    label = next(view for view in page.container.children
                 if isinstance(view, Label) and view.text.startswith('Full descriptor\n'))
    obj, container = label.lvgl_root, page.container.lvgl_root
    plain = 'Full descriptor\n{}\n'.format(policy.full_descriptor())
    assert plain.endswith('#{}\n'.format(policy.descriptor_check().lower())), plain
    assert obj.get_recolor()
    line_height = obj.get_style_text_font(lv.PART.MAIN).line_height + obj.get_style_text_line_space(lv.PART.MAIN)
    group = common.ui.group
    lv.scr_act().update_layout()
    _, top, _, bottom = coords(container)

    def scroll_down():
        # Scrolling shows the scrollbar, so it shows on every page drawn.
        group.send_data(lv.KEY.DOWN)
        container.scroll_to_y(0, lv.ANIM.OFF)
        lv.scr_act().update_layout()
        area = coords(obj)
        first = drawn(top, bottom)
        # Down, as the user scrolls, until the checksum's line is on the page.
        keys = 0
        while coords(obj)[3] > bottom:
            scrolled = container.get_scroll_y()
            group.send_data(lv.KEY.DOWN)
            keys += 1
            assert container.get_scroll_y() > scrolled, scrolled
            lv.scr_act().update_layout()
        assert coords(obj)[3] - line_height + 1 >= top
        return area, keys, first, drawn(top, bottom)

    shown = scroll_down()
    area, keys = shown[:2]
    # The descriptor wraps onto several lines, and its checksum is below the first screen.
    assert area[3] - area[1] + 1 >= 4 * line_height and keys > 0, shown[:2]
    obj.set_recolor(False)
    obj.set_text(plain)
    assert scroll_down() == shown


async def run():
    words = 'abandon ' * 11 + 'about'
    policy = MiniscriptPolicy('Vault', 'BTC', 'wsh(or_d(pk(@0/**),and_v(v:pk(@1/**),older(65535))))',
                              (policy_key(trezorcrypto.bip39.seed(words, '')), policy_key(bytes(range(64)))), (0,))
    with RegistrationKey() as key:
        common.settings.set('wallet_policies', [key.sign(policy)])

    async def check_page():
        await asyncio.sleep_ms(50)
        page = common.ui.get_active_page()
        try:
            assert isinstance(page, LongTextPage)
            check(page, policy)
        finally:
            page.set_result(True)

    task = asyncio.create_task(check_page())
    flow = ViewWalletPolicyFlow(policy.registration_id)
    await flow.show_details()
    await task
    assert flow.result


# Each set up below, as main.py does.
NAMES = ('settings', 'pa', 'system', 'display', 'keypad', 'keypad_manager', 'ui')
originals = {name: getattr(common, name, None) for name in NAMES}
try:
    common.settings = Settings()
    common.pa = Seed()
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
