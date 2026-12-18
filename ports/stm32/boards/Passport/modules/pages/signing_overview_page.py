# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# signing_overview_page.py - The Signing Overview, shown before a transaction's review pages

import lvgl as lv
import passport
from pages import LongTextPage
from styles import Stylize
from styles.colors import COPPER, COPPER_HEX, HIGHLIGHT_TEXT, LIGHT_GREY, TEXT_GREY
from views import Icon, Label, View


class SigningOverviewPage(LongTextPage):
    def __init__(self, overview, chain, card_header=None):
        from constants import CARD_EXTRA_HEIGHT

        super().__init__(card_header=card_header, centered=True, require_scroll_to_end=True)
        # Narrower margins than a text page's, as the boxes have their own, so that most
        # rows fit on one line. The right one keeps the amounts clear of the scrollbar.
        with Stylize(self.container) as default:
            default.pad(left=4, right=8)

        # The inputs and outputs hang off a line down the left.
        tree = self.box(self.container, LIGHT_GREY, lv.BORDER_SIDE.LEFT)
        for name, coins, total, unverified in overview.sources:
            box = self.box(tree, LIGHT_GREY)
            self.label(box, name)
            self.line(box, '{} coin{}'.format(coins, '' if coins == 1 else 's'),
                      'Unverified' if unverified else ' '.join(chain.render_value(total)),
                      COPPER if unverified else TEXT_GREY)
        for label, value, own, warn in overview.rows():
            color = COPPER if warn or value is None else TEXT_GREY
            line = self.line(tree, label, 'Unverified' if value is None else chain.render_value(value)[0], color)
            line.insert_child(0, Icon('ICON_WARNING' if warn else 'ICON_SMALL_CHECKMARK' if own else 'ICON_FORWARD',
                                      color=HIGHLIGHT_TEXT if own and not warn else color))

        if overview.paths is not None:
            box = self.box(self.container, HIGHLIGHT_TEXT)
            self.label(box, 'Possible signing paths' if len(overview.paths) > 1 else 'Signing path', HIGHLIGHT_TEXT)
            self.label(box, '\n'.join(overview.paths) if overview.paths else 'None',
                       TEXT_GREY if overview.paths else COPPER)

        if overview.warnings:
            footer = self.status_line('ICON_WARNING', COPPER_HEX, overview.footer())
            self.container.add_child(footer)
        else:
            footer = self.label(self.container, overview.footer())
        # Scrolled to the end, clear of the card's bottom edge, which overlaps the page.
        with Stylize(footer) as default:
            default.pad(bottom=CARD_EXTRA_HEIGHT)

    def box(self, parent, color, side=lv.BORDER_SIDE.FULL):
        full = side == lv.BORDER_SIDE.FULL
        box = View(flex_flow=lv.FLEX_FLOW.COLUMN)
        box.set_size(lv.pct(100), lv.SIZE.CONTENT)
        with Stylize(box) as default:
            default.border_width(1 if passport.IS_COLOR else 2)
            default.border_color(color)
            default.border_side(side)
            default.radius(6 if full else 0)
            default.pad(top=4, bottom=4, left=6 if full else 2, right=6 if full else 0)
            default.pad_row(4)
        parent.add_child(box)
        return box

    def label(self, parent, text, color=TEXT_GREY):
        label = Label(text, color=color, center=True, recolor=False)
        label.set_width(lv.pct(100))
        parent.add_child(label)
        return label

    def line(self, parent, left, right, color):
        # The right text on the right, beside the left text if it fits, else whole on
        # the next line.
        line = View(flex_flow=lv.FLEX_FLOW.ROW_WRAP)
        line.set_size(lv.pct(100), lv.SIZE.CONTENT)
        with Stylize(line) as default:
            default.flex_align(main=lv.FLEX_ALIGN.END, cross=lv.FLEX_ALIGN.CENTER)
            default.pad_col(2)
        line.add_child(Label(left, color=color, recolor=False))
        # Fills the first line. LVGL wraps a line by the size of the items that don't
        # grow, so this one never pushes the right text down, nor makes it wrap.
        spacer = View()
        spacer.set_size(0, 0)
        with Stylize(spacer) as default:
            default.flex_grow(1)
        line.add_child(spacer)
        line.add_child(Label(right, color=color, recolor=False))
        parent.add_child(line)
        return line
