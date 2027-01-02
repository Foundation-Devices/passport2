# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# page.py

from animations.constants import TRANSITION_DIR_POP, TRANSITION_DIR_PUSH
import lvgl as lv
from utils import handle_fatal_error
from views import View
from uasyncio import sleep_ms
from styles import Stylize
import common


class Page(View):
    # QA build: status and long-text pages log their text to the microSD card.
    qa_text = False

    def __init__(self, card_header=None, statusbar=None, left_micron=None, right_micron=None,
                 flex_flow=lv.FLEX_FLOW.COLUMN, extend_timeout=False):
        super().__init__(flex_flow=flex_flow)

        self.card_header = card_header
        self.prev_card_header = None
        self.statusbar = statusbar
        self.prev_statusbar = None
        self.left_micron = left_micron
        self.right_micron = right_micron
        self.extend_timeout = extend_timeout
        # The view a page's text scrolls in, if it can be taller than the screen
        self.scroll_view = None

        self.done = False
        self.result = None
        self.auto_close_timer = None

        self.set_width(lv.pct(100))
        with Stylize(self) as default:
            default.flex_fill()

    def mount(self, lvgl_parent):
        super().mount(lvgl_parent)
        common.ui.set_left_micron(self.left_micron)
        common.ui.set_right_micron(self.right_micron)
        if self.scroll_view is not None:
            # The events go away with the view when the page unmounts.
            scroll_root = self.scroll_view.lvgl_root
            scroll_root.add_event_cb(self.update_more_below, lv.EVENT.SCROLL, None)
            scroll_root.add_event_cb(self.update_more_below, lv.EVENT.LAYOUT_CHANGED, None)

    def unmount(self):
        super().unmount()

    def attach(self, group):
        common.keypad.set_active_page(self)

        # If auto-shutdown is enabled, set its floor at 5 minutes while displaying the QR code
        if self.extend_timeout:
            five_minutes = 5 * 60
            permanent_timeout = common.settings.get('shutdown_timeout', five_minutes)
            if permanent_timeout > 0 and permanent_timeout < five_minutes:
                common.settings.set_volatile('shutdown_timeout', five_minutes)
        super().attach(group)
        if self.scroll_view is not None:
            self.scroll_view.lvgl_root.update_layout()
            self.update_more_below()

    def detach(self):
        super().detach()
        if self.scroll_view is not None:
            common.ui.set_more_below(False)
        if self.extend_timeout:
            common.settings.clear_volatile('shutdown_timeout')
        common.keypad.set_active_page(None)

    def update_more_below(self, event=None):
        # Only the attached page owns the footer: a page leaving still has its view.
        if self.is_attached():
            common.ui.set_more_below(self.scroll_view.lvgl_root.get_scroll_bottom() > 0)

    def left_action(self, is_pressed):
        # print('Page.right_action()')
        if not is_pressed and self.left_micron:
            self.set_result(False)

    def right_action(self, is_pressed):
        # print('Page.right_action()')
        if not is_pressed and self.right_micron:
            self.set_result(True)

    # By default, returns None so caller can differentiate between user pressing a button to back out
    # vs. backing out due to the timeout.
    #
    # Pages can override this if they need to set a different result.
    def on_auto_close(self, timer):
        if self.auto_close_timer is not None:
            self.auto_close_timer._del()
            self.auto_close_timer = None
            # print('Set result to None')
            self.set_result(None)

    # This only pushes the page to the screen without polling
    async def display(self, auto_close_timeout=None):
        from common import ui
        import qalog
        qa_text = qalog.text_of(self) if self.qa_text else None

        if ui.get_active_page() is None:
            ui.set_page(self)
        elif common.page_transition_dir == TRANSITION_DIR_PUSH:
            ui.push_page(self)
        elif common.page_transition_dir == TRANSITION_DIR_POP:
            ui.pop_page(self)
        else:  # TRANSITION_DIR_REPLACE
            ui.set_page(self)

        self.result = None
        self.done = False

        # Setup timer for auto-close if requested
        if auto_close_timeout is not None:
            self.auto_close_timer = lv.timer_create(self.on_auto_close, auto_close_timeout, None)
        else:
            self.auto_close_timer = None

        # Set the custom card title if caller gave one
        if self.card_header is not None:
            self.prev_card_header = common.ui.set_card_header(**self.card_header)

        if self.statusbar is not None:
            self.prev_statusbar = common.ui.set_statusbar(**self.statusbar)

        try:
            title = common.ui.get_card_header().get('title')
        except Exception:
            title = None
        qalog.log('PAGE', '{} [{}] {}'.format(type(self).__name__, title, qa_text or ''))
        if qalog.has_circle(self):
            qalog.start_circle()

    def restore_statusbar_and_card_header(self):
        # Restore statusbar if we overrode it
        if self.prev_statusbar is not None:
            common.ui.set_statusbar(**self.prev_statusbar)

        # Restore card title if we overrode it
        if self.prev_card_header is not None:
            common.ui.set_card_header(**self.prev_card_header, force_all=True)

    async def show(self, auto_close_timeout=None):
        import qalog
        await self.display(auto_close_timeout)

        g = self.poll_for_done()
        while True:
            try:
                next(g)
                await sleep_ms(10)
            except StopIteration as result:
                # The result is of type StopIteration, so we need to reach in and get the actual value

                self.restore_statusbar_and_card_header()

                if qalog.has_circle(self):
                    qalog.end_circle(self)
                qalog.log('KEY', '{} -> {}'.format(type(self).__name__, qalog.result_of(self, result.value)))
                qalog.page_ended(self)
                if self.qa_text or type(self).__name__ == 'FilePickerPage':
                    qalog.flush()
                return result.value
            except Exception as e:
                handle_fatal_error(e)

    def poll_for_done(self):
        while not self.done:
            yield None
        return self.result

    def set_result(self, result):
        # print('Page.set_result({})'.format(result))
        self.result = result
        self.done = True

    def back(self):
        # print('Page.back()')
        self.done = True
        self.result = None
