# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# While the camera captures the next frame into the buffer the viewfinder is drawn from,
# nothing may draw the camera's area: it would show a half-written frame. Each scan tick
# draws the viewfinder, and everything else it changed, before the capture starts.

import common
import lvgl as lv
from display import Display
from passport import camera
from pages import ScanQRPage


class UI:
    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        pass

    def hide_card_header(self):
        return None


class Keypad:
    def set_active_page(self, page):
        pass


class Settings:
    # The scan page keeps Passport on for at least five minutes.
    def get(self, key, default=None):
        return default

    def set_volatile(self, key, value):
        pass

    def clear_volatile(self, key):
        pass


# The simulator captures inside snapshot(); stand-ins model a capture that runs from
# start_snapshot() until the next snapshot() returns, as on the device.
state = {'capturing': False, 'draws': 0, 'drawn_while_capturing': 0}


def start_snapshot():
    state['capturing'] = True


def snapshot():
    state['capturing'] = False


def enable():
    # Without the simulator's camera window.
    camera.is_enabled = True


def disable():
    camera.is_enabled = False


def on_draw(event):
    state['draws'] += 1
    if state['capturing']:
        state['drawn_while_capturing'] += 1


def test_scan_ticks():
    Display()
    saved = (common.ui, common.keypad, common.settings, camera.enable, camera.disable,
             camera.snapshot, camera.start_snapshot)
    common.ui, common.keypad, common.settings = UI(), Keypad(), Settings()
    camera.enable, camera.disable = enable, disable
    camera.snapshot, camera.start_snapshot = snapshot, start_snapshot
    parent = lv.obj(lv.scr_act())
    parent.set_size(230, 220)
    parent.set_style_pad_all(0, 0)
    group = lv.group_create()
    page = ScanQRPage()
    page.mount(parent)
    page.attach(group)
    try:
        page.camera.lvgl_root.add_event_cb(on_draw, lv.EVENT.DRAW_MAIN_BEGIN, None)
        lv.refr_now(None)
        for _ in range(3):
            before = state['draws']
            page.update()
            assert state['capturing'], (page.camera.content_width, page.result and page.result.error)
            assert state['draws'] > before, 'the tick did not draw the viewfinder'
            # LVGL's own refreshes while the camera captures.
            lv.refr_now(None)
            lv.refr_now(None)
        assert state['drawn_while_capturing'] == 0, state
    finally:
        page.detach()
        page.unmount()
        parent.delete()
        group._del()
        (common.ui, common.keypad, common.settings, camera.enable, camera.disable,
         camera.snapshot, camera.start_snapshot) = saved


test_scan_ticks()
return_value.write(b'OK')
