# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# signing_overview_chart.py - Lays out the Signing Overview: coins flow into one line
# with the total in it, and the outputs branch off that line.
#
# With more rows than fit, the first screen sums them: each source is above it, and below
# it is a line of its own that each output branches off. Everything is placed once, but the
# shapes of the outputs below are only made when they're drawn: all of them at once take
# more memory than mono has to spare.

import passport
from micropython import const
from styles.colors import (BLACK_HEX, CHARCOAL_HEX, COPPER_HEX, FLOW_END_HEX, FLOW_FEE_HEX, FLOW_OWN_HEX,
                           FLOW_TOTAL_HEX, HIGHLIGHT_TEXT_HEX, LIGHT_GREY_HEX, TEXT_GREY_HEX, WHITE_HEX)

# Shapes, as tuples:
RECT = const(0)     # x1, y1, x2, y2, color, color it fades to or None, whether downwards
ARC = const(1)      # center x, center y, radius, width, first angle, degrees, colors
LINE = const(2)     # x1, y1, x2, y2, color
ARROW = const(3)    # x and y of its tip, height, color
TEXT = const(4)     # x, y, text, color
ICON = const(5)     # x, y, name, color

LINE_HEIGHT = const(17)
SOURCE_PITCH = const(43)
OUTPUT_PITCH = const(36)
STRAND_WIDTH = const(26)
# The warnings, below the part that scrolls.
STRIP_HEIGHT = const(22)
# From the right edge to the left of the scrollbar.
SCROLLBAR_ROOM = const(11)
# The heading of the outputs below the first screen.
HEADING_HEIGHT = const(28)
# The sats icon and the space after it.
SATS_WIDTH = const(11)
# The curve of a strand: how far down it is, in 64ths, at each x.
STRAND = ((0, 0), (5, 4), (9, 15), (13, 32), (17, 49), (21, 60), (STRAND_WIDTH, 64))

# Radius of the turns, from one row to the next, whether the fee is on one line.
LAYOUTS = ((11, 37, False), (9, 35, False), (9, 35, True), (8, 34, False), (8, 34, True), (7, 33, False), (7, 33, True))

SOLID = const(0)
HOLLOW = const(1)
DOTS = const(2)

UNVERIFIED = 'Unverified'


def mix(a, b, t):
    # From a, at 0, to b, at 1.
    if t <= 0 or a == b:
        return a
    if t >= 1:
        return b
    color = 0
    for shift in (16, 8, 0):
        start = a >> shift & 255
        color |= round(start + ((b >> shift & 255) - start) * t) << shift
    return color


def shares(values, width):
    # Each one's true share of the width. Unverified values can't be compared, so then
    # all count the same.
    total = 0 if None in values else sum(values)
    if not total:
        return [width / len(values)] * len(values)
    return [value * width / total for value in values]


class Row:
    def __init__(self, row, render):
        self.label, self.value, self.own, self.warn = row
        self.amount = render(self.value)
        self.bad = self.warn or self.value is None
        self.fee = self.label == 'Fee'
        # Colour is never alone: a warning has an icon, and our own a checkmark. On mono
        # the line itself tells them apart.
        self.icon_width = 21 if self.bad else 17 if self.own else 0
        self.end = COPPER_HEX if self.bad else FLOW_OWN_HEX if self.own else FLOW_FEE_HEX if self.fee else FLOW_END_HEX
        self.style = SOLID if passport.IS_COLOR else HOLLOW if self.own else DOTS if self.fee else SOLID


class Chart:
    def __init__(self, overview, chain, text_width, width, height):
        # height: what shows at once.
        def render(value):
            return UNVERIFIED if value is None else chain.render_value(value)[0]

        self.render = render
        # As on the review pages: an icon before sats, any other unit after the amount.
        unit = chain.render_value(0)[1]
        self.unit = '' if unit == chain.ctype_sats else ' ' + unit
        self.text_width = text_width
        self.width = width
        # The colors of the turns, which share them.
        self.fades = {}
        # (top, bottom, shapes) of parts of the page, to draw only those on screen. For a
        # row below the first screen, its index instead of its shapes: listed() makes them.
        self.bands = []
        self.strip = None
        self.view = height
        if overview.warnings:
            self.add_strip(overview.footer())
            self.view -= STRIP_HEIGHT

        rows, self.below = overview.rows()
        self.rows = [Row(row, render) for row in rows]
        self.sources = [(name, coins, total, None if unverified else total, render(None if unverified else total))
                        for name, coins, total, unverified in overview.sources]
        self.coins = sum(source[1] for source in self.sources)
        self.place(overview)

        total = overview.total()
        self.total_color = COPPER_HEX if total is None else FLOW_TOTAL_HEX
        self.add_sources()
        self.add_total(render(total))
        self.add_outputs()
        if self.below:
            self.add_list('Outputs' if not self.below[0][2] else 'Self-Sends' if overview.self_send else 'Change')
        if overview.paths is not None:
            self.add_paths(overview.paths)
        elif not overview.warnings and overview.footer() and self.view - self.height >= 26:
            self.band()
            self.centered(width // 2, self.view - 20, overview.footer(), TEXT_GREY_HEX)
            self.height = self.view
        self.height = max(self.height, self.home + self.view if self.home else 0)

    # Placing the rows

    def place(self, overview):
        # Every amount has its unit if there's room, or none has: only the total then.
        if not self.place_rows(overview, True):
            self.place_rows(overview, False)

    def place_rows(self, overview, units):
        # Whether they fit.
        self.units = units
        wide = max(self.amount_width(source[4], units) for source in self.sources)
        for rows in (self.rows, (Row(row, self.render) for row in self.below)):
            for row in rows:
                wide = max(wide, self.amount_width(row.amount, units), self.text_width(row.label) + row.icon_width)
        if self.below:
            # The row that sums them has a chevron after its name.
            wide = max(wide, self.text_width(self.rows[-1].label) + self.rows[-1].icon_width + 20)
        if units and self.width - wide < 40:
            return False
        fee = [row for row in self.rows if row.fee][0]
        one_line = self.text_width('Fee') + 6 + self.amount_width(fee.amount, units) + fee.icon_width
        # The trunk gives way to a wide amount.
        self.trunk, self.gap = (20, 6) if self.width - wide >= 52 else (16, 4)
        # Leaving room for a small turn and an arrow.
        may_short = self.width - one_line >= self.trunk + self.gap + 12

        # The first screen starts at home.
        self.home = 0
        self.source_y = []
        if len(self.sources) > 1:
            for name, coins, _, _, _ in self.sources:
                self.source_y.append(self.home)
                self.home += SOURCE_PITCH + (LINE_HEIGHT if self.is_wide(name, coins) else 0)
            self.home += 14
        self.summary = '{} sources'.format(len(self.sources)), self.coins_text(self.coins)
        flat = self.home and self.text_width(''.join(self.summary)) + 34 <= self.width - self.trunk - 6

        # Roomy if it fits, else closer together, with the fee on one line if there's room.
        for radius, pitch, short in LAYOUTS:
            # With paths, always on one line, so that their heading is on the first screen.
            if short and not may_short or not short and may_short and overview.paths is not None:
                continue
            self.radius, self.short = radius, short
            self.bend = self.home + (21 + self.trunk // 2 if flat else 14 + 2 * radius + self.trunk)
            y = self.bend + self.trunk // 2 + 6
            row_y = []
            for row in self.rows:
                row_y.append(y)
                y += pitch - (LINE_HEIGHT if short and row.fee else 0)
            end = y - pitch + 31
            if end - self.home <= self.view and (short or not units or overview.paths is None):
                break
        else:
            if units:
                return False
        self.flat = flat

        # What's left over goes between the rows.
        spare = 0
        if overview.paths is None:
            spare = min(3, max(0, self.view - 2 - end + self.home) // len(self.rows))
        self.row_y = [y + spare * i for i, y in enumerate(row_y)]
        end += spare * (len(self.rows) - 1)
        text_x = self.width - max(wide, one_line if self.short else 0) - 1
        if (self.below or self.home) and not passport.IS_COLOR:
            # Mono's scrollbar never fades: clear of it, unless the amounts are too wide.
            text_x = max(min(text_x, self.trunk + self.gap + 12), text_x - SCROLLBAR_ROOM)
        self.text_x = min(self.trunk + 44, text_x)
        self.more_y = max(end + 8, self.home + self.view) + HEADING_HEIGHT
        if self.below:
            end = self.more_y + OUTPUT_PITCH * len(self.below) - 1
        self.height = end
        return True

    def amount_width(self, amount, units):
        if units and amount != UNVERIFIED:
            return self.text_width(amount + self.unit) + (0 if self.unit else SATS_WIDTH)
        return self.text_width(amount)

    def coins_text(self, coins):
        return '{} coin{}'.format(coins, '' if coins == 1 else 's')

    def is_wide(self, name, coins):
        # A long name leaves no room for its coins, which then get a line below.
        return self.text_width(name) + self.text_width(self.coins_text(coins)) + self.trunk + 20 >= self.width

    def fit(self, name, width):
        # Only names are ever cut, never amounts.
        if self.text_width(name) <= width:
            return name
        while name and self.text_width(name + '...') > width:
            name = name[:-1]
        return name + '...'

    # Adding shapes

    def band(self):
        self.bands.append([1 << 14, -1, []])

    def add(self, top, bottom, *shape):
        band = self.bands[-1]
        band[0] = min(band[0], top)
        band[1] = max(band[1], bottom)
        band[2].append(shape)

    def text(self, x, y, text, color):
        self.add(y, y + LINE_HEIGHT + 3, TEXT, x, y, text, color)

    def centered(self, x, y, text, color):
        self.text(x - self.text_width(text) // 2, y, text, color)

    def amount(self, x, y, amount, color, units):
        if units and amount != UNVERIFIED:
            amount += self.unit
            if not self.unit:
                # The icon has 2 empty columns on its left.
                self.add(y, y + LINE_HEIGHT, ICON, x - 2, y, 'ICON_SATS', color)
                x += SATS_WIDTH
        self.text(x, y, amount, color)

    def rect(self, x1, y1, x2, y2, color, to=None, down=False):
        if x2 >= x1 and y2 >= y1:
            self.add(y1, y2, RECT, x1, y1, x2, y2, color, None if to == color else to, down)

    def level(self, x1, x2, y, width, color, to, style=SOLID):
        # A straight piece, y its middle.
        top = y - width // 2
        if style == DOTS:
            for x in range(x1, x2 + 1, 6):
                self.rect(x, top, min(x + 2, x2), top + width - 1, color)
            return
        self.rect(x1, top, x2, top + width - 1, color, to)
        if style == HOLLOW:
            core = max(1, width // 3)
            top += (width - core) // 2
            self.rect(x1, top, x2, top + core - 1, WHITE_HEX)

    def turn(self, x, y, radius, width, angle, degrees, color, to, style=SOLID):
        # A quarter turn, from angle on, one arc per color.
        count = 4 if style == DOTS else 1 if color == to else 6 if width > 8 else 4
        key = color, to, count
        if key not in self.fades:
            self.fades[key] = tuple(None if style == DOTS and i % 2 else mix(color, to, (i + 0.5) / count)
                                    for i in range(count))
        top, bottom = (y, y + radius) if angle in (0, 90) else (y - radius, y)
        self.add(top - 1, bottom + 1, ARC, x, y, radius, width, angle, degrees, self.fades[key])
        if style == HOLLOW:
            core = max(1, width // 3)
            self.add(top, bottom, ARC, x, y, radius - (width - core) // 2, core, angle, degrees, (WHITE_HEX,))

    def strands(self, coins, x, y, width, room, most):
        # A strand for each coin, up to seven, gathering into the line. most: their height.
        count = min(coins, 7)
        if count < 2 or room < 22:
            return x
        spread = min(count * 4, most)
        for i in range(count):
            t = i / (count - 1) - 0.5
            start, end = round(t * spread), round(t * max(0, width - 2))
            last = 0
            # Too short a way down to show a curve: straight.
            curve = STRAND if abs(end - start) > 3 else (STRAND[0], STRAND[-1])
            for (x1, _), (x2, part) in zip(curve, curve[1:]):
                down = round((end - start) * part / 64)
                self.add(y + start + min(last, down) - 2, y + start + max(last, down) + 2,
                         LINE, x + x1, y + start + last, x + x2, y + start + down, FLOW_END_HEX)
                last = down
        return x + STRAND_WIDTH

    def chevron(self, x, y, up=False):
        # After a name: it sums others, which are further up or down.
        d = -3 if up else 3
        self.add(y - 5, y + 5, LINE, x, y - d, x + 6, y + d, FLOW_END_HEX)
        self.add(y - 5, y + 5, LINE, x + 6, y + d, x + 12, y - d, FLOW_END_HEX)

    # The parts of the page

    def add_strip(self, text):
        # Below the part that scrolls, so that warnings are on the first screen. Its
        # positions are its own.
        self.band()
        self.rect(4, 0, self.width - 5, 0, LIGHT_GREY_HEX)
        x = (self.width - self.text_width(text) - 23) // 2
        self.add(2, 21, ICON, x, 2, 'ICON_WARNING', COPPER_HEX)
        self.text(x + 23, 4, text, COPPER_HEX)
        self.strip, self.bands = self.bands, []

    def add_sources(self):
        total, trunk = self.total_color, self.trunk
        outer = self.radius + trunk
        right = self.width - 2              # Just past the line down the right side.
        stop = self.bend - trunk // 2 - self.radius     # Where it starts to turn.
        self.band()
        if len(self.sources) == 1:
            # Its amount is the total, which shows once, in the line across.
            name, coins, _, value, _ = self.sources[0]
            coins_text = self.coins_text(coins)
            name = self.fit(name, right - outer - 38)
            end = COPPER_HEX if value is None else FLOW_END_HEX
            self.text(2, self.home + 1, name, TEXT_GREY_HEX if value is not None else COPPER_HEX)
            self.text(2, self.home + 18, coins_text, TEXT_GREY_HEX)
            x = 2 + max(self.text_width(name), self.text_width(coins_text)) + 8
            y = self.home + 14
            x = self.strands(coins, x, y, trunk, right - outer - x, 26)
            middle, late = mix(FLOW_END_HEX, total, 0.4), mix(FLOW_END_HEX, total, 0.7)
            self.level(x, right - outer, y, trunk, end, middle)
            self.turn(right - outer, stop, outer, trunk, 270, 90, middle, late)
            self.turn(right - outer, stop, outer, trunk, 0, 90, late, total)
            return

        def hue(y):
            return mix(FLOW_END_HEX, total, min(1, max(0, 0.25 + 0.55 * (y - 27) / max(1, stop - 27))))

        offset = 0
        parts = shares([source[3] for source in self.sources], trunk)
        for i, (name, coins, _, value, amount) in enumerate(self.sources):
            if i:
                self.band()
            y = 1 + self.source_y[i]
            width = max(2, round(parts[i]))
            x2 = right - round(offset)
            if i == len(parts) - 1:
                width = max(2, x2 - (right - trunk))
            offset += parts[i]
            unverified = value is None
            coins_text = self.coins_text(coins)
            self.text(2, y, self.fit(name, self.width - trunk - 12), COPPER_HEX if unverified else TEXT_GREY_HEX)
            if self.is_wide(name, coins):
                self.text(2, y + 34, coins_text, TEXT_GREY_HEX)
            else:
                self.text(right - 1 - trunk - 5 - self.text_width(coins_text), y, coins_text, TEXT_GREY_HEX)
            self.amount(2, y + LINE_HEIGHT, amount, COPPER_HEX if unverified else CHARCOAL_HEX, self.units)

            middle = y + 27
            outer_i = self.radius + width
            x_turn, y_turn = x2 - outer_i, middle - width // 2 + outer_i
            style = DOTS if unverified and not passport.IS_COLOR else SOLID
            x = 2 + self.amount_width(amount, self.units) + self.gap
            # Clear of the text above.
            x = self.strands(coins, x, middle, width, x_turn - x, 20)
            start = COPPER_HEX if unverified else FLOW_END_HEX
            end = hue(y_turn)
            late = mix(start, end, 0.6)
            self.level(x, x_turn, middle, width, start, late, style)
            self.turn(x_turn, y_turn, outer_i, width, 270, 90, late, end, style)
            self.rect(x2 - width, y_turn, x2 - 1, stop, end, hue(stop), True)

        # The first screen's own summary, beside the line that comes in from above.
        self.band()
        self.text(2, self.home + 1, self.summary[0], TEXT_GREY_HEX)
        x = 2 + self.text_width(self.summary[0])
        self.chevron(x + 7, self.home + 9, up=True)
        if self.flat:
            self.text(x + 28, self.home + 1, self.summary[1], TEXT_GREY_HEX)
        else:
            self.text(2, self.home + 18, self.summary[1], TEXT_GREY_HEX)
        self.turn(right - outer, stop, outer, trunk, 0, 90, hue(stop), total)

    def add_total(self, amount):
        # The line across, with the whole transaction in it.
        color, trunk = self.total_color, self.trunk
        outer = self.radius + trunk
        x1, x2, top = 2 + outer, self.width - 2 - outer, self.bend - trunk // 2
        self.rect(x1, top, x2, top + trunk - 1, color)
        self.turn(x1, top + outer, outer, trunk, 180, 90, color, color)
        # It may run a little into the turns, less so in the narrower line.
        units = self.amount_width(amount, True) <= x2 - x1 + (24 if trunk == 20 else 16)
        self.amount((x1 + x2) // 2 - self.amount_width(amount, units) // 2, self.bend - 9, amount, WHITE_HEX, units)

    def add_outputs(self):
        # Down the left side. The first one leaves from the line's right edge.
        self.tip = self.text_x - self.gap
        # Beside the widest amounts there's only room for a small turn.
        self.small_radius = min(self.radius, self.tip - 2 - self.trunk - 6)
        if self.small_radius < 3:
            self.small_radius, self.tip = 3, self.text_x - 2
        self.remaining = self.trunk
        self.reached = self.bend - self.trunk // 2 + self.radius + self.trunk
        self.line_color = self.total_color

        parts = shares([row.value for row in self.rows], self.trunk)
        for i, (row, part, y) in enumerate(zip(self.rows, parts, self.row_y)):
            self.band()
            after = self.branch(row, y, part, i == len(parts) - 1, self.short and row.fee)
        if self.below:
            self.chevron(after + 7, y + 9)

    def add_list(self, heading):
        # The rows that the last one on the first screen sums, off a line of their own.
        y = self.more_y - HEADING_HEIGHT
        self.band()
        self.rect(4, y + 2, self.width - 5, y + 2, LIGHT_GREY_HEX)
        self.centered(self.width // 2, y + 6, heading, HIGHLIGHT_TEXT_HEX)
        self.line_color = FLOW_OWN_HEX if self.below[0][2] else FLOW_END_HEX
        self.parts = shares([row[1] for row in self.below], self.trunk)
        for i in range(len(self.below)):
            y, _, reached = self.before(i)
            self.bands.append((min(reached, y - 2), y + 2 * LINE_HEIGHT + 3, i))

    def before(self, i):
        # Where a row below the first screen goes, and what the ones above it left of the line.
        y = self.more_y + OUTPUT_PITCH * i
        remaining, reached = self.trunk, self.more_y - 4
        for part in self.parts[:i]:
            remaining -= part
        if i:
            # All of them are ours, or none is.
            hollow = self.below[0][2] and not passport.IS_COLOR
            reached = max(reached, self.turn_y(y - OUTPUT_PITCH + 17, self.line_width(self.parts[i - 1], hollow)))
        return y, remaining, reached

    def listed(self, i):
        # The shapes of a row below the first screen.
        self.bands = []
        self.band()
        y, self.remaining, self.reached = self.before(i)
        self.branch(Row(self.below[i], self.render), y, self.parts[i], i == len(self.below) - 1)
        return self.bands[0][2]

    def name(self, row, y):
        # The icon, if any, then the name. The icon says what the color also says.
        x = self.text_x
        if row.bad:
            self.add(y - 2, y + 18, ICON, x - 1, y - 2, 'ICON_WARNING', COPPER_HEX)
        elif row.own:
            self.add(y - 2, y + 18, ICON, x - 3, y - 2, 'ICON_SMALL_CHECKMARK', HIGHLIGHT_TEXT_HEX)
        x += row.icon_width
        self.text(x, y, row.label, COPPER_HEX if row.bad else TEXT_GREY_HEX)
        return x + self.text_width(row.label)

    def line_width(self, part, hollow):
        # Wide enough for a hollow line on mono.
        return max(5 if hollow else 2, round(part))

    def turn_y(self, middle, width):
        # Where a branch leaves the line down the left side.
        return middle - width // 2 - self.small_radius

    def branch(self, row, y, part, last, one_line=False):
        # Returns where its name ends.
        line = self.line_color
        width = self.line_width(part, row.style == HOLLOW)
        middle = y + (8 if one_line else 17)
        x1 = 2 if last else 2 + max(0, round(self.remaining - part))
        outer = self.small_radius + width
        x_turn, y_turn = x1 + outer, self.turn_y(middle, width)
        if y_turn >= self.reached:
            self.rect(2, self.reached, 1 + max(2, round(self.remaining), x1 - 2 + width), y_turn, line)
        head = max(4, width // 2 + 3)
        half = mix(line, row.end, 0.5)
        # From below its end, up to the line down the left side.
        self.turn(x_turn, y_turn, outer, width, 180, -90, line, half, row.style)
        self.level(x_turn, self.tip - head, middle, width, half, row.end, row.style)
        self.add(middle - head, middle + head, ARROW, self.tip, middle, head, row.end)
        self.height = max(self.height, middle + head + 1)
        after = self.name(row, y)
        color = COPPER_HEX if row.bad else CHARCOAL_HEX
        if one_line:
            self.amount(after + 6, y, row.amount, color, self.units)
        else:
            self.amount(self.text_x, y + LINE_HEIGHT, row.amount, color, self.units)
        self.reached = max(self.reached, y_turn)
        self.remaining -= part
        return after

    def add_paths(self, paths):
        y = self.height + 11
        self.band()
        self.rect(4, y - 5, self.width - 5, y - 5, LIGHT_GREY_HEX)
        self.centered(self.width // 2, y, 'Possible signing paths' if len(paths) > 1 else 'Signing path',
                      HIGHLIGHT_TEXT_HEX)
        for path in paths or ('None',):
            for line in self.wrap(path):
                y += LINE_HEIGHT
                self.centered(self.width // 2, y, line, TEXT_GREY_HEX if paths else COPPER_HEX)
        self.height = y + LINE_HEIGHT

    def wrap(self, text):
        lines = ['']
        for word in text.split(' '):
            joined = lines[-1] + ' ' + word if lines[-1] else word
            if self.text_width(joined) <= self.width - 8:
                lines[-1] = joined
            else:
                lines.append(self.fit(word, self.width - 8))
        return lines
