# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# long_text_page.py

import lvgl as lv
from styles.style import Stylize
from views import Label, View, Icon
from pages import Page
from styles.colors import TEXT_GREY, SCROLLBAR_BG_COLOR, HIGHLIGHT_TEXT
import microns
import passport

# Replaces a text that must be read to its end but can't be shown in full.
TOO_LONG = "This is too long to show in full, so it can't be approved."


class LongTextPage(Page):
    qa_text = True

    def __init__(self,
                 icon=None,
                 icon_color=None,
                 text=None,
                 centered=False,
                 card_header=None,
                 statusbar=None,
                 left_micron=microns.Back,
                 right_micron=microns.Forward,
                 margins=None,
                 top_margin=None,
                 require_scroll_to_end=False,
                 footer=None):
        super().__init__(
            card_header=card_header,
            statusbar=statusbar,
            left_micron=left_micron,
            right_micron=right_micron,
            flex_flow=lv.FLEX_FLOW.COLUMN)
        self.text = text
        self.icon = icon
        self.icon_color = icon_color
        self.centered = centered
        self.side_margins = (margins if margins is not None else 12)
        self.top_margin = (top_margin if top_margin is not None else 16)
        self.require_scroll_to_end = require_scroll_to_end
        self.reviewed = not require_scroll_to_end
        self.refused = False
        self.forward_micron = right_micron
        if require_scroll_to_end:
            self.right_micron = None

        # Set non-style props
        self.set_width(lv.pct(100))
        self.set_no_scroll()

        with Stylize(self) as default:
            default.flex_fill()
            default.flex_align(main=lv.FLEX_ALIGN.CENTER, cross=lv.FLEX_ALIGN.CENTER, track=lv.FLEX_ALIGN.CENTER)
            default.pad_row(0)

        self.container = View(flex_flow=lv.FLEX_FLOW.COLUMN)
        self.container.set_width(lv.pct(100))
        with Stylize(self.container) as default:
            default.flex_fill()
            default.pad(left=self.side_margins, right=self.side_margins)
            default.flex_align(main=lv.FLEX_ALIGN.START, cross=lv.FLEX_ALIGN.CENTER, track=lv.FLEX_ALIGN.CENTER)

        # The icon is in the scrolling container, so it scrolls away with the text
        # instead of keeping the top of the screen while a long text scrolls under it.
        # The container's 8 px row gap separates it from the text.
        if self.icon is not None:
            self.icon_view = Icon(self.icon, color=self.icon_color)
            with Stylize(self.icon_view) as default:
                default.pad(top=self.top_margin)
            self.container.add_child(self.icon_view)

        with Stylize(self.container, selector=lv.PART.SCROLLBAR) as scrollbar:
            scrollbar.pad(right=0)
            if not passport.IS_COLOR:
                scrollbar.scrollbar_color(SCROLLBAR_BG_COLOR)

        # The text, or a list of texts and status lines: (icon, color hex, label).
        parts = [self.text] if isinstance(self.text, str) else self.text or ()
        for part in parts:
            if not isinstance(part, str):
                self.container.add_child(self.status_line(*part))
                continue
            self.text = Label(text=part)

            self.text.set_width(lv.pct(100))
            with Stylize(self.text) as default:
                # default.text_align(lv.TEXT_ALIGN.CENTER)
                default.flex_align(main=lv.FLEX_ALIGN.CENTER)
                default.text_color(TEXT_GREY)
                # default.bg_color(GREEN, 128)
                if self.centered:
                    default.text_align(lv.TEXT_ALIGN.CENTER)

            self.container.add_child(self.text)

        if footer is not None:
            title, body = footer
            self.footer = Label(text=title, color=HIGHLIGHT_TEXT, center=centered, recolor=False)
            self.footer.set_width(lv.pct(100))
            with Stylize(self.footer) as default:
                default.pad(top=16)
            self.container.add_child(self.footer)
            self.footer_body = Label(text=body, color=TEXT_GREY, center=centered, recolor=False)
            self.footer_body.set_width(lv.pct(100))
            self.container.add_child(self.footer_body)

        self.add_child(self.container)
        self.scroll_view = self.container

    def status_line(self, icon, color_hex, text):
        color = lv.color_hex(color_hex)
        line = View(flex_flow=lv.FLEX_FLOW.ROW)
        line.set_size(lv.pct(100), lv.SIZE.CONTENT)
        with Stylize(line) as default:
            default.flex_align(main=lv.FLEX_ALIGN.CENTER if self.centered else lv.FLEX_ALIGN.START,
                               cross=lv.FLEX_ALIGN.CENTER)
            default.pad_col(4)
        line.add_child(Icon(icon, color=color))
        line.add_child(Label(text=text, color=color))
        return line

    def attach(self, group):
        super().attach(group)

        # Setup gridnav for the layout
        lv.gridnav_add(self.lvgl_root, lv.GRIDNAV_CTRL.NONE)
        group.add_obj(self.lvgl_root)  # IMPORTANT: Add this to the group AFTER setting up gridnav

        if self.require_scroll_to_end:
            self.container.lvgl_root.add_event_cb(self.update_review_status, lv.EVENT.SCROLL, None)

    async def display(self, auto_close_timeout=None):
        await super().display(auto_close_timeout)

        if self.require_scroll_to_end:
            self.refuse_cut_off_text()
            # display() sets the card header after attach(), and the header leaves the text less room.
            self.update_review_status()

    def refuse_cut_off_text(self):
        # LVGL makes a label at most LV_COORD_MAX (8191 px) tall and draws nothing below
        # that, so the end of a longer text can never be read. Near 32767 px the height
        # it measures wraps around, and the label can get no height at all.
        import common

        self.container.lvgl_root.update_layout()
        labels = [child for child in self.container.children or () if isinstance(child, Label)]
        if all(0 < label.lvgl_root.get_self_height() <= label.lvgl_root.get_content_height() for label in labels):
            return
        self.refused = True
        self.reviewed = False
        self.right_micron = None
        common.ui.set_right_micron(None)
        for child in self.container.children:
            child.add_flag(lv.obj.FLAG.HIDDEN)
        labels[0].set_text(TOO_LONG)
        labels[0].clear_flag(lv.obj.FLAG.HIDDEN)

    def update_review_status(self, event=None):
        import common

        if self.reviewed or self.refused:
            return
        self.container.lvgl_root.update_layout()
        if self.container.lvgl_root.get_scroll_bottom() <= 0:
            self.reviewed = True
            self.right_micron = self.forward_micron
            common.ui.set_right_micron(self.right_micron)

    def right_action(self, is_pressed):
        if self.require_scroll_to_end:
            self.update_review_status()
        super().right_action(is_pressed)

    def detach(self):
        if self.require_scroll_to_end:
            self.container.lvgl_root.remove_event_cb(self.update_review_status)
        lv.group_remove_obj(self.lvgl_root)
        super().detach()
