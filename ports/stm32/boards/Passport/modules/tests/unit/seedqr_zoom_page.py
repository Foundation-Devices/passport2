# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# On a SeedQR page, the right arrow opens the zoom once the code is drawn, the d-pad
# moves it, and Back returns to the full code instead of leaving the page. The right
# select button still finishes the page. Other QR pages keep the right arrow for size,
# and the zoom goes away with the page.

import common
import lvgl as lv
from display import Display
from data_codecs.qr_factory import make_qr_encoder
from data_codecs.qr_type import QRType
from pages import ShowQRPage

WORDS = 'legal winner thank year wave sausage worth useful legal winner thank yellow'.split()


class UI:
    active_card_idx = 0

    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        pass

    def set_micron_bar_active_idx(self, idx):
        pass


class Settings:
    def get(self, key, default=None):
        return default

    def set(self, key, value):
        pass

    def clear_volatile(self, key):
        pass


class Hardware:
    def set_brightness(self, level):
        pass

    def set_intercept_key_cb(self, cb):
        pass

    def set_active_page(self, page):
        pass


def press(page, key):
    page.on_key(key, True)
    page.on_key(key, False)


def show(qr_type):
    page = ShowQRPage(qr_type=qr_type, qr_data=WORDS)
    page.mount(parent)
    parent.update_layout()
    return page


def draw(page):
    encoder = make_qr_encoder(page.qr_type)
    encoder.encode(page.qr_data)
    page.qrcode.update(encoder.next_part(), page.qr_type)


def is_hidden(view):
    return view.lvgl_root.has_flag(lv.obj.FLAG.HIDDEN)


saved = (common.ui, common.settings, common.display, common.keypad)
Display()
common.ui, common.settings, common.display, common.keypad = UI(), Settings(), Hardware(), Hardware()
parent = lv.obj(lv.scr_act())
parent.set_size(220, 229)
try:
    for qr_type in (QRType.SEED_QR, QRType.COMPACT_SEED_QR):
        page = show(qr_type)

        # Nothing to zoom into before the code is drawn.
        press(page, lv.KEY.RIGHT)
        assert page.zoom is None and page.qr_size_idx == 0

        draw(page)
        press(page, lv.KEY.RIGHT)
        assert page.zoom is not None and is_hidden(page.qrcode)
        assert page.zoom.label.text == 'A1'

        # The d-pad moves the zoom: no size or brightness change.
        for key in (lv.KEY.RIGHT, lv.KEY.DOWN, lv.KEY.UP, lv.KEY.DOWN):
            press(page, key)
        assert page.zoom.label.text == 'B2'
        assert page.qr_size_idx == 0 and page.curr_brightness_idx == 0

        # Back acts on release, and returns to the full code.
        page.left_action(True)
        assert page.zoom is not None
        page.left_action(False)
        assert page.zoom is None and not is_hidden(page.qrcode) and not page.done

        # The zoom opens again at the top-left block, and Back on the full code leaves.
        press(page, lv.KEY.RIGHT)
        assert page.zoom.label.text == 'A1'
        page.left_action(False)
        page.left_action(False)
        assert page.done and page.result is False

        # The right select button finishes the page from the zoom too, which then closes.
        page.done = False
        press(page, lv.KEY.RIGHT)
        zoom = page.zoom
        page.right_action(False)
        assert page.done and page.result is True
        page.detach()
        assert page.zoom is None and zoom.cells == [] and not zoom.is_mounted()
        page.unmount()

    # Other QR pages keep the right arrow for the next size.
    page = show(QRType.UR2)
    press(page, lv.KEY.RIGHT)
    assert page.zoom is None and page.qr_size_idx == 1
    page.unmount()
finally:
    parent.delete()
    common.ui, common.settings, common.display, common.keypad = saved

return_value.write(b'OK')
