# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The scrollbar shows only while a page scrolls, so a page whose text goes on below the
# screen shows a down arrow in the footer. It hides at the end of the text and comes back
# when the text scrolls up. A page that fits shows none, the page dots keep the footer's
# centre, and a page that has left the screen no longer sets the arrow. A single card, as
# before the first menu, has no dots, so the arrow shows.

import common
import lvgl as lv
import microns
from display import Display
from pages import ErrorPage, LongTextPage
from views import MicronBar

LONG = 'A paragraph that needs more than one screen to read.\n\n' * 6
CARD = {'page_micron': microns.PageDot}


class UI:
    def __init__(self, micron_bar):
        self.micron_bar = micron_bar
        self.top_level = False

    def is_top_level(self):
        return self.top_level

    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        pass

    def set_more_below(self, more_below):
        self.micron_bar.set_more_below(more_below)


class Keypad:
    def set_active_page(self, page):
        pass


def coords(lvgl_obj):
    area = lv.area_t()
    lvgl_obj.get_coords(area)
    return area


def arrow_shown(bar):
    return not bar.scroll_arrow.lvgl_root.has_flag(lv.obj.FLAG.HIDDEN)


def check_scrolling(parent, group, bar, page):
    page.mount(parent)
    page.attach(group)
    container = page.scroll_view.lvgl_root
    try:
        assert container.get_scroll_bottom() > 0
        assert arrow_shown(bar)

        # Down keys scroll to the end: the arrow shows until the last of the text is in view.
        for _ in range(100):
            if container.get_scroll_bottom() <= 0:
                break
            assert arrow_shown(bar)
            group.send_data(lv.KEY.DOWN)
        assert container.get_scroll_bottom() <= 0
        assert not arrow_shown(bar)

        # Scrolled back up, it shows again.
        group.send_data(lv.KEY.UP)
        assert container.get_scroll_bottom() > 0
        assert arrow_shown(bar)

        # The page dots keep the centre.
        common.ui.top_level = True
        bar.set_cards([CARD, CARD], active_idx=0)
        assert not arrow_shown(bar)
        # A single card draws none.
        bar.set_cards([CARD], active_idx=0)
        assert arrow_shown(bar)
        common.ui.top_level = False
        bar.set_cards([CARD, CARD], active_idx=0)
        assert arrow_shown(bar)
    finally:
        page.detach()
    # A page on its way out, still mounted, doesn't bring the arrow back.
    assert not arrow_shown(bar)
    container.scroll_to_y(0, lv.ANIM.OFF)
    assert not arrow_shown(bar)
    page.unmount()


def test_scroll_arrow():
    Display()
    original_ui, original_keypad = common.ui, common.keypad
    bar = MicronBar(card_descs=[])
    bar.set_size(230, 36)
    common.ui, common.keypad = UI(bar), Keypad()
    bar.mount(lv.scr_act())
    parent = lv.obj(lv.scr_act())
    parent.set_size(230, 220)
    parent.set_style_pad_all(0, 0)
    parent.set_flex_flow(lv.FLEX_FLOW.COLUMN)
    group = lv.group_create()
    try:
        assert not arrow_shown(bar)

        # Where the page dots sit, in the centre of the footer, clear of the microns.
        bar.set_left_micron(microns.Back)
        bar.set_right_micron(microns.Forward)
        bar.set_more_below(True)
        bar.lvgl_root.update_layout()
        arrow = coords(bar.scroll_arrow.lvgl_root)
        left = coords(bar.left_micron.icon.lvgl_root)
        right = coords(bar.right_micron.icon.lvgl_root)
        dots = coords(bar.page_dots_container.lvgl_root)
        footer = coords(bar.lvgl_root)
        assert arrow.x1 - footer.x1 == footer.x2 - arrow.x2, (arrow.x1, arrow.x2, footer.x1, footer.x2)
        assert left.x2 < arrow.x1 and arrow.x2 < right.x1, (left.x2, arrow.x1, arrow.x2, right.x1)
        assert arrow.y1 == dots.y1 and arrow.y2 == dots.y2, (arrow.y1, arrow.y2, dots.y1, dots.y2)
        bar.set_more_below(False)

        check_scrolling(parent, group, bar, LongTextPage(text=LONG))
        check_scrolling(parent, group, bar, ErrorPage(text=LONG))

        # A page that fits shows no arrow, and one that grows past the screen shows it.
        page = ErrorPage(text='Saved')
        page.mount(parent)
        page.attach(group)
        try:
            assert page.container.lvgl_root.get_scroll_bottom() <= 0
            assert not arrow_shown(bar)
            page.set_text(LONG)
            page.container.lvgl_root.update_layout()
            assert arrow_shown(bar)
            page.set_text('Saved')
            page.container.lvgl_root.update_layout()
            assert not arrow_shown(bar)
        finally:
            page.detach()
            page.unmount()
    finally:
        parent.delete()
        group._del()
        bar.unmount()
        common.ui, common.keypad = original_ui, original_keypad


test_scroll_arrow()
return_value.write(b'OK')
