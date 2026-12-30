# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# signing_overview_page.py - The Signing Overview, shown before a transaction's review pages

import lvgl as lv
import passport
from micropython import const
from pages import LongTextPage
from signing_overview_chart import ARC, ARROW, ICON, LINE, RECT, STRIP_HEIGHT, TEXT, Chart
from views import View

FONT = lv.font_montserrat_16 if passport.IS_COLOR else lv.font_montserrat_16_mono
# Wider than any text, so that none wraps.
WIDEST = const(999)
# The rows summed on the first screen whose shapes are kept: as many as can show at once.
MOST_KEPT = const(8)


def text_width(text):
    size = lv.point_t()
    lv.txt_get_size(size, text, FONT, 0, 0, WIDEST, lv.TEXT_FLAG.NONE)
    return size.x


class Drawing(View):
    # Draws a chart's shapes, on top of the view's background.
    def __init__(self, bands, width, height, listed=None, fold=None):
        # listed: makes the shapes of a band that has an index instead.
        # fold: the index of the band that sums those after it, which show once unfolded.
        super().__init__()
        self.bands = bands
        self.listed = listed
        self.fold = fold
        self.unfolded = False
        self.kept = {}
        self.set_size(width, height)
        self.set_no_scroll()
        # Not in the way of the keys, which scroll the page.
        self.clear_flag(lv.obj.FLAG.CLICKABLE | lv.obj.FLAG.CLICK_FOCUSABLE)

        # Drawing uses these again and again, as it runs several times per scroll step.
        self.coords = lv.area_t()
        self.area = lv.area_t()
        self.points = [lv.point_t() for _ in range(3)]
        self.rect_dsc = lv.draw_rect_dsc_t()
        self.arc_dsc = lv.draw_arc_dsc_t()
        self.line_dsc = lv.draw_line_dsc_t()
        self.label_dsc = lv.draw_label_dsc_t()
        self.img_dsc = lv.draw_img_dsc_t()
        for dsc in (self.rect_dsc, self.arc_dsc, self.line_dsc, self.label_dsc, self.img_dsc):
            dsc.init()
        self.line_dsc.width = 2
        self.label_dsc.font = FONT
        self.img_dsc.recolor_opa = 255
        self.colors = {}

    def mount(self, lvgl_parent):
        super().mount(lvgl_parent)
        # Goes away with the view.
        self.lvgl_root.add_event_cb(self.on_draw, lv.EVENT.DRAW_MAIN, None)

    def on_draw(self, event):
        # An exception must not leave this callback: it would skip the rest of LVGL's redraw.
        driver = lv.disp_get_default().driver
        try:
            if not passport.IS_COLOR:
                # Else LVGL inks every pixel an edge touches, however little.
                driver.antialiasing = 0
            clip = event.get_clip_area()
            self.lvgl_root.get_coords(self.coords)
            x, y = self.coords.x1, self.coords.y1
            for i, (top, bottom, shapes) in enumerate(self.bands):
                if self.shows(i) and y + top <= clip.y2 and y + bottom >= clip.y1:
                    for shape in self.shapes(shapes):
                        self.draw(shape, x, y, clip)
        except Exception as e:
            print('Signing Overview: {}'.format(e))
            import qalog
            qalog.log('OVERVIEW ERROR', repr(e))
        finally:
            if not passport.IS_COLOR:
                driver.antialiasing = 1

    def shows(self, i):
        return self.fold is None or i < self.fold or (i > self.fold) == self.unfolded

    def shapes(self, shapes):
        if isinstance(shapes, list):
            return shapes
        index = shapes
        if index not in self.kept:
            if len(self.kept) == MOST_KEPT:
                # The furthest one is off the screen.
                self.kept.pop(max(self.kept, key=lambda kept: abs(kept - index)))
            try:
                shapes = self.listed(index)
            except MemoryError:
                self.kept.clear()
                shapes = self.listed(index)
            self.kept[index] = shapes
        return self.kept[index]

    def color(self, hex_color):
        color = self.colors.get(hex_color)
        if color is None:
            color = self.colors[hex_color] = lv.color_hex(hex_color)
        return color

    def place(self, x1, y1, x2, y2):
        area = self.area
        area.x1, area.y1, area.x2, area.y2 = x1, y1, x2, y2
        return area

    def draw(self, shape, x, y, clip):
        kind = shape[0]
        if kind == RECT:
            _, x1, y1, x2, y2, color, to, down = shape
            dsc = self.rect_dsc
            dsc.bg_color = self.color(color)
            dsc.bg_grad_dir = lv.GRAD_DIR.NONE if to is None else lv.GRAD_DIR.VER if down else lv.GRAD_DIR.HOR
            if to is not None:
                dsc.bg_grad_color = self.color(to)
            lv.draw_rect(self.place(x + x1, y + y1, x + x2, y + y2), clip, dsc)
        elif kind == ARC:
            _, center_x, center_y, radius, width, angle, degrees, colors = shape
            dsc = self.arc_dsc
            dsc.width = width
            for i, color in enumerate(colors):
                if color is None:
                    continue
                start = angle + round(i * degrees / len(colors))
                end = angle + round((i + 1) * degrees / len(colors))
                if start > end:
                    start, end = end, start
                dsc.color = self.color(color)
                # A degree over the next one, so that no gap shows between them.
                lv.draw_arc(x + center_x, y + center_y, radius, max(0, start - 1), end + 1, clip, dsc)
        elif kind == LINE:
            _, x1, y1, x2, y2, color = shape
            start, end = self.points[:2]
            start.x, start.y, end.x, end.y = x + x1, y + y1, x + x2, y + y2
            self.line_dsc.color = self.color(color)
            lv.draw_line(start, end, clip, self.line_dsc)
        elif kind == ARROW:
            _, tip_x, tip_y, height, color = shape
            tip, above, below = self.points
            tip.x, tip.y = x + tip_x, y + tip_y
            above.x, above.y = tip.x - height, tip.y - height
            below.x, below.y = tip.x - height, tip.y + height
            dsc = self.rect_dsc
            dsc.bg_color = self.color(color)
            dsc.bg_grad_dir = lv.GRAD_DIR.NONE
            lv.draw_triangle(self.points, clip, dsc)
        elif kind == TEXT:
            _, text_x, text_y, text, color = shape
            text_x, text_y = x + text_x, y + text_y
            self.label_dsc.color = self.color(color)
            lv.draw_label(self.place(text_x, text_y, text_x + WIDEST, text_y + FONT.line_height), clip,
                          self.label_dsc, text, None)
        elif kind == ICON:
            _, icon_x, icon_y, name, color = shape
            icon = getattr(lv, name)
            icon_x, icon_y = x + icon_x, y + icon_y
            self.img_dsc.recolor = self.color(color)
            lv.draw_img(self.place(icon_x, icon_y, icon_x + icon.header.w - 1, icon_y + icon.header.h - 1), clip, icon,
                        self.img_dsc)


class SigningOverviewPage(LongTextPage):
    # The review pages that follow show everything, so this one needn't be read to its end.
    def __init__(self, overview, chain, card_header=None):
        import constants
        from display import Display

        super().__init__(card_header=card_header, centered=True, margins=0)
        # The room under the card's header, which is set once the page is on screen.
        border = constants.CARD_BORDER_WIDTH + (0 if passport.IS_COLOR else constants.CARD_OUTER_MONO_BORDER_WIDTH)
        width = Display.WIDTH - constants.CARD_PAD_LEFT - constants.CARD_PAD_RIGHT - \
            2 * (constants.CARD_BORDER_WIDTH + border)
        height = constants.CARD_CONTENT_HEIGHT_WITH_HEADER - border
        chart = Chart(overview, chain, text_width, width, height)
        self.home = self.scroll_y = chart.opens_at
        self.flow = Drawing(chart.bands, width, chart.height, chart.listed, chart.fold)
        self.container.add_child(self.flow)
        if chart.strip:
            self.add_child(Drawing(chart.strip, width, STRIP_HEIGHT))

    def on_scroll(self, event):
        # Stops at the summary on the way, up or down. Below it, the outputs take the place
        # of the row that sums them.
        root = self.container.lvgl_root
        y = root.get_scroll_y()
        if (y - self.home) * (self.scroll_y - self.home) < 0:
            root.scroll_to_y(self.home, lv.ANIM.OFF)
            return
        self.scroll_y = y
        self.flow.unfolded = y > self.home

    def go_home(self):
        # The summary, which has the sources above it and the outputs below it.
        self.container.lvgl_root.update_layout()
        self.container.lvgl_root.scroll_to_y(self.home, lv.ANIM.OFF)

    def mount(self, lvgl_parent):
        super().mount(lvgl_parent)
        # Goes away with the view.
        self.container.lvgl_root.add_event_cb(self.on_scroll, lv.EVENT.SCROLL, None)
        self.go_home()

    async def display(self, auto_close_timeout=None):
        await super().display(auto_close_timeout)
        # Again, as display() sets the card's header, which shortens the page.
        self.go_home()
