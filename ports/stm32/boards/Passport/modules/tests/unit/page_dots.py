# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The page dots show ten cards at a time, from the window that holds the active card. The
# settings card's mark starts the first window and More's mark ends the last; arrows stand
# for them in the windows between. Up to 12 cards show as they always did.

import lvgl as lv
import microns
import passport
import views.micron_bar as micron_bar_module
from display import Display
from styles.colors import FD_BLUE
from views import Icon, MicronBar


def cards(count):
    # Settings, the accounts and extensions, then More, as on the top level.
    return ([{'page_micron': microns.PageHome}] + [{'page_micron': microns.PageDot}] * (count - 2) +
            [{'page_micron': microns.PagePlus}])


def symbol(icon):
    for name, image in (('=', lv.ICON_PAGE_HOME), ('o', lv.ICON_PAGE_DOT), ('+', lv.ICON_PAGE_PLUS),
                        ('<', lv.ICON_PAGE_PREV), ('>', lv.ICON_PAGE_NEXT)):
        if icon.icon == image:
            return name
    raise AssertionError('unexpected icon')


def row(bar):
    # The dots as text: = settings, o a card, + More, < and > arrows, * the active card.
    marks = []
    for child in bar.page_dots_container.children:
        if passport.IS_COLOR:
            icon, active = child, child.lvgl_root.get_style_img_recolor(0).full == FD_BLUE.full
        else:
            icon, active = child.children[0], len(child.children) > 1
        marks.append(symbol(icon) + ('*' if active else ''))
    return ' '.join(marks)


def check(bar, active, expected):
    bar.set_active_idx(active)
    assert row(bar) == expected, (active, row(bar))


class MonoIcon(Icon):
    # The colour build has no mono indicator image, so any image shows where it goes.
    def __init__(self, icon, **kwargs):
        super().__init__(lv.ICON_PAGE_DOT if icon == 'ICON_PAGE_INDICATOR' else icon, **kwargs)


def check_windows(bar):
    # Settings, 20 accounts, 4 extensions and More.
    bar.set_cards(cards(26), active_idx=0, force_show=True)
    assert row(bar) == '=* o o o o o o o o o o >'
    check(bar, 1, '= o* o o o o o o o o o >')
    check(bar, 10, '= o o o o o o o o o o* >')
    check(bar, 11, '< o* o o o o o o o o o >')
    check(bar, 10, '= o o o o o o o o o o* >')
    check(bar, 11, '< o* o o o o o o o o o >')
    check(bar, 20, '< o o o o o o o o o o* >')
    check(bar, 21, '< o* o o o +')
    check(bar, 25, '< o o o o +*')
    check(bar, 21, '< o* o o o +')
    check(bar, 20, '< o o o o o o o o o o* >')

    # The widest row still fits between the microns.
    check(bar, 11, '< o* o o o o o o o o o >')
    bar.lvgl_root.update_layout()
    area, first, last = lv.area_t(), lv.area_t(), lv.area_t()
    bar.page_dots_container.lvgl_root.get_coords(area)
    bar.page_dots_container.children[0].lvgl_root.get_coords(first)
    bar.page_dots_container.children[-1].lvgl_root.get_coords(last)
    assert area.x1 <= first.x1 and last.x2 <= area.x2, (area.x1, first.x1, last.x2, area.x2)

    # Up to 12 cards, every card shows.
    bar.set_cards(cards(12), active_idx=5, force_show=True)
    assert row(bar) == '= o o o o o* o o o o o +'
    check(bar, 11, '= o o o o o o o o o o +*')

    # One past that, the 12th and 13th cards make a window of their own.
    bar.set_cards(cards(13), active_idx=11, force_show=True)
    assert row(bar) == '< o* +'
    check(bar, 10, '= o o o o o o o o o o* >')

    bar.set_cards(cards(2), active_idx=1, force_show=True)
    assert row(bar) == '= +*'


def test_page_dots():
    Display()
    bar = MicronBar(card_descs=[])
    bar.set_size(240, 36)
    bar.mount(lv.scr_act())
    original_color, original_icon = passport.IS_COLOR, micron_bar_module.Icon
    try:
        check_windows(bar)
        passport.IS_COLOR, micron_bar_module.Icon = False, MonoIcon
        check_windows(bar)
    finally:
        passport.IS_COLOR, micron_bar_module.Icon = original_color, original_icon
        bar.unmount()


test_page_dots()
return_value.write(b'OK')
