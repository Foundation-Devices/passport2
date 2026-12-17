# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A scrollbar at rest covered the text beside it. It shows only while its content
# scrolls and fades out a second after the last scroll. A long text scrolls with the
# keypad without animation, so it never gets LV_EVENT_SCROLL_BEGIN or _END: the real
# Down keys are what this test sends. Scrolling to the end still unlocks the page.

import common
import lvgl as lv
import microns
from display import Display
from pages import LongTextPage
from styles.colors import SCROLLBAR_BG_COLOR
from styles.style import Stylize

TEXT = 'A long message that needs more than one screen to read.\n\n' * 12


class UI:
    def __init__(self):
        self.right_micron = None

    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        self.right_micron = micron

    def set_more_below(self, more_below):
        pass


class Keypad:
    def set_active_page(self, page):
        pass


def wait(ms):
    # LVGL's clock and timers, as tasks.lvgl_task runs them.
    for _ in range(ms // 10):
        lv.tick_inc(10)
        lv.timer_handler()


def check(parent, group, mono):
    common.ui = UI()
    page = LongTextPage(text=TEXT, require_scroll_to_end=True)
    if mono:
        # What the pages add on mono: the scrollbar's colour, not its opacity.
        with Stylize(page.container, selector=lv.PART.SCROLLBAR) as scrollbar:
            scrollbar.scrollbar_color(SCROLLBAR_BG_COLOR)
    page.mount(parent)
    page.attach(group)
    container = page.container.lvgl_root

    def opa():
        return container.get_style_bg_opa(lv.PART.SCROLLBAR)

    def down():
        before = container.get_scroll_y()
        group.send_data(lv.KEY.DOWN)
        assert container.get_scroll_y() > before, (mono, before)

    try:
        container.update_layout()
        assert container.get_scroll_bottom() > 0, mono
        assert page.right_micron is None and not page.reviewed, mono

        # At rest, the scrollbar is hidden.
        wait(1500)
        assert opa() == 0, (mono, opa())

        # A Down key shows it at once.
        down()
        wait(50)
        assert opa() == 255, (mono, opa())
        if mono:
            assert container.get_style_bg_color(lv.PART.SCROLLBAR).full == SCROLLBAR_BG_COLOR.full

        # Another Down key before it fades starts the second again.
        wait(700)
        down()
        wait(700)
        assert opa() == 255, (mono, opa())

        # A second after the last key, it fades out, back to hidden.
        wait(450)
        assert 0 < opa() < 255, (mono, opa())
        wait(400)
        assert opa() == 0, (mono, opa())

        # Scrolled to the end, the page can go forward.
        for _ in range(100):
            if container.get_scroll_bottom() <= 0:
                break
            down()
        assert page.reviewed, mono
        assert common.ui.right_micron == microns.Forward, mono
    finally:
        page.detach()
        page.unmount()


def test_scrollbar_fade():
    Display()
    original_ui, original_keypad = common.ui, common.keypad
    common.keypad = Keypad()
    parent = lv.obj(lv.scr_act())
    parent.set_size(230, 220)
    parent.set_style_pad_all(0, 0)
    parent.set_flex_flow(lv.FLEX_FLOW.COLUMN)
    group = lv.group_create()
    try:
        check(parent, group, False)
        check(parent, group, True)
        # Deleting a page while its scrollbar shows leaves nothing running.
        common.ui = UI()
        page = LongTextPage(text=TEXT)
        page.mount(parent)
        page.attach(group)
        group.send_data(lv.KEY.DOWN)
        page.detach()
        page.unmount()
        wait(1500)
    finally:
        parent.delete()
        group._del()
        common.ui, common.keypad = original_ui, original_keypad


test_scrollbar_fade()
return_value.write(b'OK')
