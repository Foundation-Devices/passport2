# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The Signing Overview: what it sums up for a transaction (CASE 'model'), how its page
# lays that out (CASE 'page', 'long-page' and 'longest-page'), and its setting and place in the
# signing flow (CASE 'flow'). CASE comes from test_unit.py.

import passport
import constants

if not passport.IS_COLOR:
    # As main.py does, before the card reads them.
    constants.set_gen1_constants()

import common
import lvgl as lv
import microns
import pages
import signing_overview
import uasyncio
from flows.sign_psbt_common_flow import SignPsbtCommonFlow
from serializations import CTxOut
from ubinascii import hexlify
from signing_overview import Overview
from wallet_policy import MiniscriptPolicy

XFP = 0x0adac573
ACCOUNTS = [{'name': 'Primary', 'acct_num': 0, 'xfp': XFP}, {'name': 'Savings', 'acct_num': 1, 'xfp': XFP}]
P2WPKH = b'\x00\x14' + b'\x22' * 20
OP_RETURN = b'\x6a\x04memo'
OWNED_KEY = (
    "[4ba43603/84'/0'/0']"
    'xpub6CFtfy4QXsEUW5CtgE7mZe1Lvs15Yw7ctjdyaDRy89JdhtyM1wFf8uY2BdyJ3JmAFfrHdw77hEit1ebVXxB2dytGAvq9mmQJ2c83G1q8P7A'
)
FOREIGN_KEY = (
    "[8dfc9b34/84'/0'/0']"
    'xpub6DCej1mg88MtuioUhGkKje5aJMMFbUswXEcrqt46xGCtwy48Q6D5YaFrhWykLp4ZeqM6XpeXxWuudr7EZkmMT4abxjZRMEhFRBw4SRmjTzY'
)
SUSPICIOUS = 'Suspicious Change Outputs'


class Settings:
    def __init__(self, values=None):
        self.values = dict(values or {})

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


class Input:
    def __init__(self, amount, account=0, keys=1, proven=True, policy_sequence=None):
        self.amount = amount
        self.num_our_keys = keys
        self.subpaths = {bytes([n]): [XFP, 0x80000054, 0x80000001, 0x80000000 | account, 0, n]
                         for n in range(keys)}
        self.tap_subpaths = {}
        self.is_multisig = keys > 1
        self.is_segwit = True
        self.amount_proven = proven
        # An input of a P2WSH policy signs in no leaf.
        self.policy_leaves = None if policy_sequence is None else ()
        self.sequence = 0xfffffffd if policy_sequence is None else policy_sequence


class TxIn:
    def __init__(self, sequence):
        self.nSequence = sequence


class Output:
    def __init__(self, is_change):
        self.is_change = is_change


class Transaction:
    my_xfp = XFP
    active_policy = None
    active_multisig = None
    fee_is_verified = True
    txn_version = 2
    lock_time = 0

    def __init__(self, inputs, outputs, warnings=(), self_send=False, fee=1000):
        # outputs: (value, script, is_change)
        self.inputs = inputs
        self.txouts = [CTxOut(value, script) for value, script, _ in outputs]
        self.outputs = [Output(change) for _, _, change in outputs]
        self.warnings = list(warnings)
        self.self_send = self_send
        self.fee = fee

    def input_iter(self):
        for index, inp in enumerate(self.inputs):
            yield index, TxIn(inp.sequence)

    def output_iter(self, scripts=None):
        for index, txout in enumerate(self.txouts):
            yield index, txout

    def calculate_fee(self):
        return self.fee


def sends(count, change=()):
    return [(index + 1, P2WPKH, False) for index in range(count)] + [(value, P2WPKH, True) for value in change]


def recovery_policy():
    # Its recovery path waits for 10 blocks.
    return MiniscriptPolicy('Recovery', 'BTC', 'wsh(or_d(pk(@0/**),and_v(v:pk(@1/**),older(10))))',
                            (OWNED_KEY, FOREIGN_KEY), (0,))


def policy_transaction(policy, sequences):
    transaction = Transaction([Input(5, keys=2, policy_sequence=sequence) for sequence in sequences], sends(1))
    transaction.active_policy = policy
    return transaction


def test_model():
    common.settings = Settings({'accounts': ACCOUNTS, 'xfp': XFP})

    # One box per source in the order seen, whatever the number of inputs. Account 7
    # isn't registered, and the last input has no key of ours.
    inputs = [Input(1000 + index, account=index % 2) for index in range(197)]
    inputs += [Input(5, account=7), Input(6, account=7), Input(70, keys=0)]
    overview = Overview(Transaction(inputs, sends(1, (10,))))
    assert overview.sources == [
        ['Primary', 99, sum(1000 + index for index in range(0, 197, 2)), False],
        ['Savings', 98, sum(1000 + index for index in range(1, 197, 2)), False],
        ['Other accounts', 2, 11, False],
        ['Other wallets', 1, 70, False]], overview.sources
    assert overview.paths is None
    assert overview.rows() == (
        [('Output 1', 1, False, False), ('Change', 10, True, False), ('Fee', 1000, False, False)], [])
    assert overview.total() == sum(1000 + index for index in range(197)) + 81
    assert overview.footer() is None

    # A multisig input names its wallet.
    multisig = Transaction([Input(9, keys=2)], sends(1))
    multisig.active_multisig = type('Wallet', (), {'name': 'Vault'})
    assert Overview(multisig).sources == [['Vault', 1, 9, False]]

    # Up to 3 rows on the first screen. Past that it sums the recipients, after the change
    # and the fee, and lists them below.
    overview = Overview(Transaction([Input(10 ** 6)], sends(2)))
    assert [row[0] for row in overview.rows()[0]] == ['Output 1', 'Output 2', 'Fee'] and not overview.rows()[1]
    rows, below = Overview(Transaction([Input(10 ** 6)], sends(3))).rows()
    assert rows == [('Fee', 1000, False, False), ('3 outputs', 6, False, False)], rows
    assert below == [('Output {}'.format(value), value, False, False) for value in (1, 2, 3)], below
    # Up to 30 are listed; past that, the first 29 and the rest summed. The rows kept
    # don't grow with the outputs.
    rows, below = Overview(Transaction([Input(10 ** 6)], sends(30, (7,)))).rows()
    assert rows == [('Change', 7, True, False), ('Fee', 1000, False, False), ('30 outputs', 465, False, False)], rows
    assert len(below) == 30 and below[-1] == ('Output 30', 30, False, False), below
    overview = Overview(Transaction([Input(10 ** 6)], sends(50, (7, 8))))
    assert len(overview.sends.rows) == 30
    rows, below = overview.rows()
    assert rows == [('2 x Change', 15, True, False), ('Fee', 1000, False, False),
                    ('50 outputs', 1275, False, False)], rows
    assert len(below) == 30 and below[-2:] == [('Output 29', 29, False, False),
                                               ('+21 more', sum(range(30, 51)), False, False)], below
    # One recipient and much change: the change is what's listed.
    rows, below = Overview(Transaction([Input(10 ** 6)], sends(1, (5, 6)))).rows()
    assert rows == [('Output 1', 1, False, False), ('Fee', 1000, False, False), ('2 x Change', 11, True, False)], rows
    assert below == [('Change 1', 5, True, False), ('Change 2', 6, True, False)], below

    # No change, and an OP_RETURN, numbered as the review numbers its pages.
    overview = Overview(Transaction([Input(10 ** 6)], [(0, OP_RETURN, False), (5, P2WPKH, False)]))
    assert overview.rows()[0][:2] == [('OP_RETURN', 0, False, False), ('Output 2', 5, False, False)]
    assert overview.footer() == 'No change output'

    # A self-send: every output is ours.
    overview = Overview(Transaction([Input(10 ** 6)], sends(0, (5, 6)), self_send=True))
    assert overview.rows() == ([('Self-Send 1', 5, True, False), ('Self-Send 2', 6, True, False),
                                ('Fee', 1000, False, False)], [])
    assert overview.footer() == 'Sending to yourself'
    rows, below = Overview(Transaction([Input(10 ** 6)], sends(0, (5, 6, 7)), self_send=True)).rows()
    assert rows == [('Fee', 1000, False, False), ('3 Self-Sends', 18, True, False)], rows
    assert [row[0] for row in below] == ['Self-Send 1', 'Self-Send 2', 'Self-Send 3'], below

    # Rows with a warning in the review carry one, and the footer counts them all, even
    # one hidden in a summed row.
    warnings = [(SUSPICIOUS, (2, 'reason', 'path')), ('Big Fee', 'Large fee')]
    overview = Overview(Transaction([Input(10 ** 6)], sends(1, (5, 6)), warnings))
    rows, below = overview.rows()
    assert rows == [('Output 1', 1, False, False), ('Fee', 1000, False, True), ('2 x Change', 11, True, True)], rows
    assert below == [('Change 1', 5, True, False), ('Change 2', 6, True, True)], below
    assert overview.footer() == '2 warnings follow'
    overview = Overview(Transaction([Input(10 ** 6)], sends(0, [1] * 40), [(SUSPICIOUS, (39, 'reason', 'path'))]))
    rows, below = overview.rows()
    assert rows[-1] == ('40 x Change', 40, True, True), rows
    assert below[0] == ('Change 1', 1, True, False) and below[-1] == ('+11 more', 11, True, True), below
    assert overview.footer() == '1 warning follows'

    # An unverified fee: the inputs whose amounts aren't proven, and the fee, say so.
    transaction = Transaction([Input(5), Input(6, keys=0, proven=False)], sends(1),
                              [('Unverified Fee', 'message')])
    transaction.fee_is_verified = False
    overview = Overview(transaction)
    assert overview.sources == [['Primary', 1, 5, False], ['Other wallets', 1, 6, True]]
    assert overview.rows()[0][-1] == ('Fee', None, False, True) and overview.total() is None

    # A policy: the paths its inputs can use, as the policy pages name them.
    policy = recovery_policy()
    for sequences, paths in (((0xfffffffd,), ['Spend now (1-of-1)']),
                             ((10,), ['Spend now (1-of-1)', 'After about 1 hour 40 minutes (1-of-1)']),
                             ((0xfffffffd, 10), ['Spend now (1-of-1)', 'After about 1 hour 40 minutes (1-of-1)'])):
        overview = Overview(policy_transaction(policy, sequences))
        assert overview.paths == paths, overview.paths
        assert overview.sources == [['Recovery', len(sequences), 5 * len(sequences), False]]
    # A path every input can't use: the transaction can't be valid.
    delayed = MiniscriptPolicy('Delayed', 'BTC', 'wsh(and_v(v:pk(@0/**),older(10)))', (OWNED_KEY,), (0,))
    transaction = Transaction([Input(5, policy_sequence=10), Input(5, policy_sequence=0xfffffffd)], sends(1))
    transaction.active_policy = delayed
    assert Overview(transaction).paths == []


class Chain:
    ctype_sats = 'sats'

    def render_value(self, value):
        return '{}.{:08d}'.format(value // 10 ** 8, value % 10 ** 8), 'BTC'

    def render_address(self, script):
        return hexlify(script).decode()


class SatsChain(Chain):
    def render_value(self, value):
        return str(value), self.ctype_sats


class UI:
    page = None

    def set_page(self, page):
        self.page = page

    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        pass

    def set_more_below(self, more_below):
        pass


class Keypad:
    def set_active_page(self, page):
        pass


def coords(view):
    area = lv.area_t()
    view.lvgl_root.get_coords(area)
    return area


def pixels():
    # Reads the screen as drawn. The simulator draws all of it into one buffer, two bytes
    # a pixel on colour and a bit on mono.
    from display import Display

    lv.scr_act().invalidate()
    lv.refr_now(None)
    line = Display.LINE_SIZE_BYTES
    data = lv.disp_get_default().driver.draw_buf.buf1.__dereference__(line * Display.HEIGHT)
    if passport.IS_COLOR:
        return lambda x, y: data[y * line + x * 2] | data[y * line + x * 2 + 1] << 8
    return lambda x, y: data[y * line + (x >> 3)] >> (7 - (x & 7)) & 1


def check_texts(drawing):
    # Its texts, in order. Each is whole on the page, clear of the others that show with it.
    if drawing.fold is None:
        return texts_showing(drawing)
    folded = texts_showing(drawing)
    drawing.unfolded = True
    unfolded = texts_showing(drawing)
    drawing.unfolded = False
    return folded + [text for text in unfolded if text not in folded]


def texts_showing(drawing):
    from pages.signing_overview_page import text_width
    from signing_overview_chart import TEXT

    boxes = []
    for i, (top, bottom, shapes) in enumerate(drawing.bands):
        for shape in drawing.shapes(shapes) if drawing.shows(i) else ():
            if shape[0] == TEXT:
                _, x, y, text, _ = shape
                # From the top of its capitals to its baseline.
                box = x, y + 3, x + text_width(text) - 1, y + 13
                assert 0 <= box[0] and box[2] < drawing.width and 0 <= box[1] and box[3] < drawing.height, (text, box)
                assert top <= y and bottom >= y + 17, (text, top, bottom)
                for other, (x1, y1, x2, y2) in boxes:
                    assert box[2] < x1 or x2 < box[0] or box[3] < y1 or y2 < box[1], (text, other)
                boxes.append((text, box))
    return [text for text, _ in boxes]


def check_line(chart, area, view):
    # One line runs down the left side to the last row, past the first ones of the summary,
    # without a gap.
    from styles.colors import WHITE_HEX

    last = len(chart.below) - 1
    y, _, _ = chart.before(last)
    width = chart.line_width(chart.parts[last], chart.below[last][2] and not passport.IS_COLOR)
    top = max(view.y1, area.y1 + chart.bend + chart.trunk // 2 + chart.radius)
    end = min(view.y2, area.y1 + chart.turn_y(y + 17, width))
    pixel = pixels()
    assert top < area.y1 + chart.row_y[-1] < end, (top, chart.row_y, end)
    white = lv.color_hex(WHITE_HEX).full if passport.IS_COLOR else 1
    assert all(pixel(area.x1 + 2, y) != white for y in range(top, end))


def test_page(case):
    # In one run, all the transactions take too long for the simulator's time limit. So
    # 'long-page' has those with rows below the first screen, except for the longest one,
    # 'longest-page'. 'page' has the others.
    from constants import CARD_PAD_LEFT, CARD_PAD_RIGHT, CARD_PAD_BOTTOM, STATUSBAR_HEIGHT
    from display import Display
    from pages import signing_overview_page
    from signing_overview_chart import ARROW, ICON, RECT, STRIP_HEIGHT, TEXT, Chart
    from styles.colors import FLOW_TOTAL_HEX, WHITE_HEX
    from views import Card

    common.settings = Settings({'accounts': ACCOUNTS, 'xfp': XFP})
    common.ui, common.keypad = UI(), Keypad()
    # What the drawing reports: LVGL can't take an exception.
    errors = []
    signing_overview_page.print = errors.append
    charts = []

    def chart(*args):
        charts.append(Chart(*args))
        return charts[-1]
    signing_overview_page.Chart = chart
    big = 2099999997690000
    warnings = [(SUSPICIOUS, (5, 'reason', 'path')), ('Big Fee', 'Large fee')]
    policy = recovery_policy()
    unverified = Transaction([Input(5, keys=0, proven=False)], sends(1), [('Unverified Fee', 'message')])
    unverified.fee_is_verified = False
    in_sats = Transaction([Input(5 * 10 ** 6)], [(32 * 10 ** 5, P2WPKH, False), (1798240, P2WPKH, True)], fee=1760)
    # (transaction, all of its texts, in order, or some; its warnings; whether it scrolls)
    for transaction, shown, footer, scrolls in (
            (Transaction([Input(5 * 10 ** 6)], [(32 * 10 ** 5, P2WPKH, False), (1798240, P2WPKH, True)], fee=1760),
             ['Primary', '1 coin', '0.05000000 BTC', 'Output 1', '0.03200000 BTC', 'Change', '0.01798240 BTC', 'Fee',
              '0.00001760 BTC'], None, False),
            (in_sats, ['5000000', '3200000', '1798240', '1760'], None, False),
            # Every amount in full, even the largest, which leave no room for the unit.
            (Transaction([Input(big + 1), Input(big, account=1)], sends(5, (big,)), warnings, fee=big + 1),
             ['Primary', '1 coin', '20999999.97690001', 'Savings', '1 coin', '20999999.97690000', '2 sources',
              '2 coins', '41999999.95380001', 'Change', '20999999.97690000', 'Fee', '20999999.97690001', '5 outputs',
              '0.00000015', 'Output 1', '0.00000001', 'Output 2', '0.00000002', 'Output 3', '0.00000003',
              'Output 4', '0.00000004', 'Output 5', '0.00000005'], '2 warnings follow', True),
            # The footer that isn't a warning, where there's room for it.
            (Transaction([Input(3 * 10 ** 6, keys=0)], sends(1)),
             ['Other wallets', '0.03000000 BTC'] + (['No change output'] if passport.IS_COLOR else []), None, False),
            (Transaction([Input(10 ** 6) for _ in range(212)], sends(0, (5, 6)), self_send=True),
             ['212 coins', 'Self-Send 1', 'Self-Send 2'], None, False),
            (unverified, ['Unverified', 'Output 1', '0.00000001 BTC', 'Fee', 'Unverified'], '1 warning follows',
             False),
            (Transaction([Input(10 ** 9)], sends(150)), ['150 outputs', '0.00011325 BTC', 'Output 29', '+121 more',
                                                         '0.00010890 BTC'], None, True),
            # Much change: that's what is listed.
            (Transaction([Input(10 ** 6)], sends(1, (5, 6))), ['2 x Change', 'Change 1', 'Change 2'], None, True),
            # The heading says whether one path or several are possible.
            (policy_transaction(policy, (0xfffffffd,)), ['Recovery', 'Signing path', 'Spend now (1-of-1)'], None,
             not passport.IS_COLOR),
            (policy_transaction(policy, (10,)), ['Recovery', 'Possible signing paths', 'Spend now (1-of-1)'], None,
             True)):
        overview = Overview(transaction)
        long = bool(overview.rows()[1])
        if case != ('longest-page' if len(transaction.outputs) > 100 else 'long-page' if long else 'page'):
            continue
        card = Card(title='Overview')
        card.set_pos(CARD_PAD_LEFT, STATUSBAR_HEIGHT)
        card.set_size(Display.WIDTH - (CARD_PAD_LEFT + CARD_PAD_RIGHT),
                      Display.HEIGHT - (CARD_PAD_BOTTOM + STATUSBAR_HEIGHT))
        card.mount(lv.scr_act())
        chain = SatsChain() if transaction is in_sats else Chain()
        page = signing_overview_page.SigningOverviewPage(overview, chain)
        group = lv.group_create()
        try:
            card.set_page(page)
            lv.scr_act().update_layout()
            page.attach(group)
            # Forward works at once, without scrolling to the end.
            assert page.right_micron is microns.Forward and page.reviewed

            flow = page.container.children[0]
            found = check_texts(flow)
            assert [text for text in found if text in shown] == shown, (shown, found)
            assert ('Signing path' in shown) == ('Signing path' in found), found
            first = [shape for _, _, shapes in flow.bands if isinstance(shapes, list) for shape in shapes]
            # Every row of the first screen has an arrow, also the one that sums others.
            assert sum(shape[0] == ARROW for shape in first) == len(overview.rows()[0])
            # In sats, each amount has the icon, as on the review pages.
            icons = [shape for shape in first if shape[0] == ICON and shape[3] == 'ICON_SATS']
            assert len(icons) == (len(shown) if transaction is in_sats else 0), icons

            # It fills the page, down to the warnings, which stay on screen.
            root = page.container.lvgl_root
            whole, view, area = coords(page), coords(page.container), coords(flow)
            assert (area.x1, area.x2) == (whole.x1, whole.x2), (area.x1, area.x2, whole.x1, whole.x2)
            assert view.y2 - view.y1 + 1 == charts[-1].view, (view.y1, view.y2, charts[-1].view)
            if footer:
                strip = page.children[1]
                assert check_texts(strip) == [footer]
                bottom = coords(strip)
                assert bottom.y2 - bottom.y1 + 1 == STRIP_HEIGHT
                assert bottom.y1 == view.y2 + 1 and bottom.y2 == whole.y2, (bottom.y1, view.y2, bottom.y2, whole.y2)
            else:
                assert len(page.children) == 1 and view.y2 == whole.y2

            # It opens on the summary, below the sources if several. The line with the
            # total is on it, in its colour, and beside it the page is white.
            assert root.get_scroll_y() == page.home, (root.get_scroll_y(), page.home)
            assert (page.home > 0) == (len(overview.sources) > 1)
            # The row that sums the others shows whole, instead of them.
            assert not flow.unfolded and (flow.fold is not None) == long
            if long:
                lowest = max(shape[2] for shape in flow.bands[flow.fold][2] if shape[0] == TEXT)
                assert area.y1 + lowest + 13 <= view.y2, (area.y1, lowest, view.y2)
            total = [shape for _, _, shapes in flow.bands if isinstance(shapes, list) for shape in shapes
                     if shape[0] == RECT and shape[5] == FLOW_TOTAL_HEX and shape[3] - shape[1] > 60]
            if overview.total() is not None:
                x, y = area.x1 + total[0][1], area.y1 + total[0][2]
                pixel = pixels()
                assert view.y1 <= y < view.y2
                # Its top edge, as the largest amount fills the rest.
                assert pixel(x, y) == lv.color_hex(FLOW_TOTAL_HEX).full, pixel(x, y)
                white = lv.color_hex(WHITE_HEX).full if passport.IS_COLOR else 1
                assert pixel(whole.x1, view.y1 + 1) == white, pixel(whole.x1, view.y1 + 1)

            # The keys scroll all of it, drawing it without an error, and always stop at the
            # summary. Below that, the summed rows take the place of their sum. They are made
            # as they come on screen, and only a few are kept, however many there are: enough
            # for all those on screen, which are then made once. Not back up all of a long list:
            # that takes too long.
            passes = [(lv.KEY.UP, root.get_scroll_top), (lv.KEY.DOWN, root.get_scroll_bottom)]
            for key, left in passes + (passes[:1] if len(charts[-1].below) < 10 else []):
                assert key == lv.KEY.UP or (left() > 0) == scrolls, left()
                stops = [root.get_scroll_y()]
                for _ in range(60):
                    if left() <= 0:
                        break
                    before = left()
                    group.send_data(key)
                    assert left() < before, before
                    stops.append(root.get_scroll_y())
                    assert flow.unfolded == (stops[-1] > page.home), (stops, page.home)
                    if long and key == lv.KEY.DOWN and stops[-2:-1] == [page.home]:
                        check_line(charts[-1], coords(flow), view)
                    lv.refr_now(None)
                    y = coords(flow).y1
                    on_screen = [shapes for i, (top, bottom, shapes) in enumerate(flow.bands)
                                 if flow.shows(i) and not isinstance(shapes, list) and
                                 y + top <= view.y2 and y + bottom >= view.y1]
                    assert all(index in flow.kept for index in on_screen), (on_screen, flow.kept)
                    assert len(flow.kept) <= signing_overview_page.MOST_KEPT, len(flow.kept)
                assert left() <= 0 and page.home in stops, (left(), stops, page.home)
                if long and key == lv.KEY.DOWN:
                    assert len(charts[-1].below) - 1 in flow.kept, flow.kept
            below = len(charts[-1].below)
            assert below == sum(not isinstance(shapes, list) for _, _, shapes in flow.bands)

            # If there's no room for one, the kept ones make room.
            if below:
                failures = [MemoryError()]

                def full(index):
                    if failures:
                        raise failures.pop()
                    return charts[-1].listed(index)
                flow.listed = full
                flow.kept.pop(0, None)
                assert flow.shapes(0) and not failures and list(flow.kept) == [0], flow.kept
            assert not errors, errors
            assert lv.disp_get_default().driver.antialiasing
        finally:
            page.detach()
            page.unmount()
            card.unmount()
            group._del()
    del signing_overview_page.print
    signing_overview_page.Chart = Chart


class ReviewFlow(SignPsbtCommonFlow):
    def __init__(self, transaction):
        super().__init__(0)
        self.psbt = transaction
        self.chain = Chain()
        self.state = self.verify_change
        self.signed = False

    async def sign_transaction(self):
        self.signed = True
        self.set_result('signed')


# The stubs only record what the flow does, and the test checks it after each run: the
# flow catches errors, so an assertion inside a stub could go unseen.
class ReviewPage:
    shown = []
    responses = []
    # Texts whose page there's no room for, the first time.
    no_room = []

    def __init__(self, text, **kwargs):
        if text in self.no_room:
            self.no_room.remove(text)
            raise MemoryError('no room for the page')
        self.shown.append(text)

    async def show(self):
        # Cancels at an unexpected page, which is in shown.
        return self.responses.pop(0) if self.responses else None


class OverviewPage(ReviewPage):
    fail = False

    def __init__(self, overview, chain, card_header=None):
        if self.fail:
            raise MemoryError('no room for the overview')
        self.shown.append('overview' if isinstance(overview, Overview) and card_header == {'title': 'Overview'}
                          else (overview, card_header))


# Each transaction the flow built an overview of, in the run.
built = []


def stand_in(build):
    # In place of Overview: records the call, then builds.
    def overview(psbt):
        built.append(psbt)
        return build(psbt)
    return overview


async def run_flow(transaction, setting, responses):
    common.settings = Settings({'accounts': ACCOUNTS, 'xfp': XFP} if setting is None else
                               {'accounts': ACCOUNTS, 'xfp': XFP, 'signing_overview': setting})
    flow = ReviewFlow(transaction)
    ReviewPage.shown, ReviewPage.responses = [], list(responses)
    common.ui = UI()
    built.clear()
    result = await flow.run()
    assert not ReviewPage.responses
    return result, ReviewPage.shown


async def test_flow():
    import menus
    from pages import SettingPage
    from pages import signing_overview_page

    # Settings > Advanced > Signing Overview, under Security Words: Show or Don't Show,
    # off unless chosen.
    common.settings = Settings()
    items = menus.advanced_menu()
    labels = [item['label'] for item in items]
    item = items[labels.index('Signing Overview')]
    assert labels.index('Signing Overview') == labels.index('Security Words') + 1
    assert item['page'] is SettingPage
    args = item['args']
    assert args['setting_name'] == 'signing_overview' and args['default_value'] is False
    assert [(option['label'], option['value']) for option in args['options']] == [('Show', True), ("Don't Show", False)]
    assert args['text'] == 'Show a summary of each transaction before its details when signing.'
    page = SettingPage(**args)
    assert page.get_setting() is False
    assert page.text_view.text == args['text']
    page.save_setting(True)
    assert common.settings.get('signing_overview') is True

    transaction = Transaction([Input(10 ** 6)], sends(2))
    original_settings = common.settings
    common.settings = Settings()
    review = [text for text, _ in ReviewFlow(transaction).review_pages()]
    common.settings = original_settings
    originals = pages.LongTextPage, signing_overview.Overview, signing_overview_page.SigningOverviewPage
    pages.LongTextPage = ReviewPage
    signing_overview_page.SigningOverviewPage = OverviewPage
    signing_overview.Overview = stand_in(originals[1])
    try:
        # Off, as by default: the review is as it was, and no overview is even made.
        for setting in (None, False):
            assert await run_flow(transaction, setting, [True] * len(review)) == ('signed', review)
            assert not built
            assert await run_flow(transaction, setting, [True, False, False]) == (None, review[:2] + review[:1])
            assert not built

        # On: the overview, made once, comes first. Back from the first review page goes
        # to it, and back from it cancels.
        assert await run_flow(transaction, True, [True] * (len(review) + 1)) == ('signed', ['overview'] + review)
        assert built == [transaction]
        # An empty page took its place, so its memory was free for the first review page.
        assert type(common.ui.page) is pages.Page
        assert await run_flow(transaction, True, [False]) == (None, ['overview'])
        assert common.ui.page is None
        assert await run_flow(transaction, True, [True, False, False]) == (None, ['overview', review[0], 'overview'])
        assert built == [transaction]

        # An error in the overview skips it and leaves the review as it was.
        def broken(psbt):
            raise ValueError('broken')
        signing_overview.Overview = stand_in(broken)
        assert await run_flow(transaction, True, [True] * len(review)) == ('signed', review)
        assert built == [transaction]
        signing_overview.Overview = stand_in(originals[1])
        OverviewPage.fail = True
        assert await run_flow(transaction, True, [True] * len(review)) == ('signed', review)
        assert built == [transaction]
        assert await run_flow(transaction, True, [True, False, False]) == (None, review[:2] + review[:1])
        assert built == [transaction]
        OverviewPage.fail = False

        # No room for a review page after the overview: it goes on from that page without
        # the overview, instead of ending there.
        for text in review:
            ReviewPage.no_room = [text]
            assert await run_flow(transaction, True, [True] * (len(review) + 1)) == ('signed', ['overview'] + review)
            assert not ReviewPage.no_room and built == [transaction]
    finally:
        pages.LongTextPage, signing_overview.Overview, signing_overview_page.SigningOverviewPage = originals
        OverviewPage.fail = False


original_settings, original_ui, original_keypad = common.settings, common.ui, common.keypad
try:
    if CASE == 'model':
        test_model()
    elif CASE in ('page', 'long-page', 'longest-page'):
        from display import Display
        Display()
        test_page(CASE)
    else:
        uasyncio.run(test_flow())
finally:
    common.settings, common.ui, common.keypad = original_settings, original_ui, original_keypad

return_value.write(b'OK')
