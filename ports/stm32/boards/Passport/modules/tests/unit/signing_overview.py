# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The Signing Overview: what it sums up for a transaction (CASE 'model'), how its page
# lays that out (CASE 'page'), and its setting and place in the signing flow (CASE
# 'flow'). CASE comes from test_unit.py.

import passport
import constants

if not passport.IS_COLOR:
    # As main.py does, before the card reads them.
    constants.set_gen1_constants()

import common
import lvgl as lv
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
    def __init__(self, amount, account=0, keys=1, proven=True, plan=None):
        self.amount = amount
        self.num_our_keys = keys
        self.subpaths = {bytes([n]): [XFP, 0x80000054, 0x80000001, 0x80000000 | account, 0, n]
                         for n in range(keys)}
        self.tap_subpaths = {}
        self.is_multisig = keys > 1
        self.is_segwit = True
        self.amount_proven = proven
        self.policy_spend_plan = plan


class TxIn:
    def __init__(self, sequence):
        self.nSequence = sequence


class Output:
    def __init__(self, is_change):
        self.is_change = is_change


class Plan:
    def __init__(self, policy, sequence):
        self.policy_id = policy.policy_id
        self.sequence = sequence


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
            yield index, TxIn(inp.policy_spend_plan.sequence if inp.policy_spend_plan else 0xfffffffd)

    def output_iter(self):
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
    transaction = Transaction([Input(5, keys=2, plan=Plan(policy, sequence)) for sequence in sequences], sends(1))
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
    assert overview.rows() == [('Output 1', 1, False, False), ('Change', 10, True, False), ('Fee', 1000, False, False)]
    assert overview.footer() == 'Full details follow'

    # A multisig input names its wallet.
    multisig = Transaction([Input(9, keys=2)], sends(1))
    multisig.active_multisig = type('Wallet', (), {'name': 'Vault'})
    assert Overview(multisig).sources == [['Vault', 1, 9, False]]

    # Up to 3 recipients one by one; past that, the first 2 and the rest summed. The
    # rows kept don't grow with the outputs.
    rows = Overview(Transaction([Input(10 ** 6)], sends(3))).rows()
    assert [row[0] for row in rows] == ['Output 1', 'Output 2', 'Output 3', 'Fee'], rows
    overview = Overview(Transaction([Input(10 ** 6)], sends(50, (7,))))
    assert len(overview.sends.rows) == 3
    assert overview.rows() == [('Output 1', 1, False, False), ('Output 2', 2, False, False),
                               ('+48 more', sum(range(3, 51)), False, False), ('Change', 7, True, False),
                               ('Fee', 1000, False, False)], overview.rows()
    assert overview.footer() == 'All 50 outputs follow'

    # No change, and an OP_RETURN, numbered as the review numbers its pages.
    overview = Overview(Transaction([Input(10 ** 6)], [(0, OP_RETURN, False), (5, P2WPKH, False)]))
    assert overview.rows()[:2] == [('OP_RETURN', 0, False, False), ('Output 2', 5, False, False)]
    assert overview.footer() == 'No change output'

    # A self-send: every output is ours.
    overview = Overview(Transaction([Input(10 ** 6)], sends(0, (5, 6)), self_send=True))
    assert overview.rows() == [('Self-Send 1', 5, True, False), ('Self-Send 2', 6, True, False),
                               ('Fee', 1000, False, False)]
    assert overview.footer() == 'Sending to yourself'

    # Rows with a warning in the review carry one, and the footer counts them all, even
    # one hidden in a summed row.
    warnings = [(SUSPICIOUS, (2, 'reason', 'path')), ('Big Fee', 'Large fee')]
    overview = Overview(Transaction([Input(10 ** 6)], sends(1, (5, 6)), warnings))
    assert overview.rows() == [('Output 1', 1, False, False), ('Change 1', 5, True, False),
                               ('Change 2', 6, True, True), ('Fee', 1000, False, True)], overview.rows()
    assert overview.footer() == '2 warnings follow'
    overview = Overview(Transaction([Input(10 ** 6)], sends(0, (1, 2, 3, 4)), [(SUSPICIOUS, (3, 'reason', 'path'))]))
    assert overview.rows()[2] == ('+2 more', 7, True, True)
    assert overview.footer() == '1 warning follows'

    # An unverified fee: the inputs whose amounts aren't proven, and the fee, say so.
    transaction = Transaction([Input(5), Input(6, keys=0, proven=False)], sends(1),
                              [('Unverified Fee', 'message')])
    transaction.fee_is_verified = False
    overview = Overview(transaction)
    assert overview.sources == [['Primary', 1, 5, False], ['Other wallets', 1, 6, True]]
    assert overview.rows()[-1] == ('Fee', None, False, True)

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
    transaction = Transaction([Input(5, plan=Plan(delayed, 10)), Input(5, plan=Plan(delayed, 0xfffffffd))], sends(1))
    transaction.active_policy = delayed
    assert Overview(transaction).paths == []


class Chain:
    ctype_sats = 'sats'

    def render_value(self, value):
        return '{}.{:08d}'.format(value // 10 ** 8, value % 10 ** 8), 'BTC'

    def render_address(self, script):
        return hexlify(script).decode()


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


def texts(view):
    # Every label's text, in order, and every view that holds one.
    found = []
    for child in view.children or ():
        if hasattr(child, 'text') and isinstance(child.text, str) and not child.children:
            found.append((child.text, child))
        found += texts(child)
    return found


def coords(view):
    area = lv.area_t()
    view.lvgl_root.get_coords(area)
    return area


def test_page():
    from constants import CARD_PAD_LEFT, CARD_PAD_RIGHT, CARD_PAD_BOTTOM, STATUSBAR_HEIGHT
    from display import Display
    from pages.signing_overview_page import SigningOverviewPage
    from views import Card

    common.settings = Settings({'accounts': ACCOUNTS, 'xfp': XFP})
    common.ui, common.keypad = UI(), Keypad()
    big = 2099999997690000
    warnings = [(SUSPICIOUS, (5, 'reason', 'path')), ('Big Fee', 'Large fee')]
    policy = recovery_policy()
    # Too wide for mono's box, so it takes two lines there.
    wraps = () if passport.IS_COLOR else ('Possible signing paths',)
    # (transaction, texts shown, its footer, texts not shown)
    for transaction, shown, footer, hidden in (
            # Every amount in full, even the largest, on a line of its own if need be.
            (Transaction([Input(big + 1), Input(big, account=1)], sends(5, (big,)), warnings, fee=big + 1),
             ['Primary', '1 coin', '20999999.97690001 BTC', 'Savings', '20999999.97690000 BTC', 'Output 1',
              '0.00000001', '+3 more', '0.00000012', 'Change', '20999999.97690000', 'Fee'],
             '2 warnings follow', []),
            (Transaction([Input(3 * 10 ** 6, keys=0)], sends(1)), ['Other wallets', '0.03000000 BTC'],
             'No change output', []),
            (Transaction([Input(10 ** 6)], sends(0, (5, 6)), self_send=True), ['Self-Send 1', 'Self-Send 2'],
             'Sending to yourself', []),
            # The heading says whether one path or several are possible.
            (policy_transaction(policy, (0xfffffffd,)), ['Recovery', 'Signing path', 'Spend now (1-of-1)'],
             'No change output', ['Possible signing paths']),
            (policy_transaction(policy, (10,)), ['Recovery', 'Possible signing paths'], 'No change output',
             ['Signing path'])):
        overview = Overview(transaction)
        card = Card(title='Overview')
        card.set_size(Display.WIDTH - (CARD_PAD_LEFT + CARD_PAD_RIGHT),
                      Display.HEIGHT - (CARD_PAD_BOTTOM + STATUSBAR_HEIGHT))
        card.mount(lv.scr_act())
        page = SigningOverviewPage(overview, Chain())
        try:
            card.set_page(page)
            lv.scr_act().update_layout()
            labels = texts(page)
            shown_texts = [text for text, _ in labels]
            for text in shown + [footer]:
                assert text in shown_texts, (text, shown_texts)
            for text in hidden:
                assert text not in shown_texts, (text, shown_texts)
            # Nothing runs past the right edge of the page's text, and no name, amount,
            # heading or footer wraps but those that must.
            right = coords(page.container).x2 - page.container.lvgl_root.get_style_pad_right(0)
            for text, label in labels:
                area = coords(label)
                assert area.x2 <= right, (text, area.x2, right)
                if (text in shown or text == footer) and text not in wraps:
                    root = label.lvgl_root
                    height = area.y2 - area.y1 + 1 - root.get_style_pad_top(0) - root.get_style_pad_bottom(0)
                    assert height <= root.get_style_text_font(lv.PART.MAIN).line_height, (text, height)
        finally:
            page.unmount()
            card.unmount()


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

    def __init__(self, text, **kwargs):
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
    finally:
        pages.LongTextPage, signing_overview.Overview, signing_overview_page.SigningOverviewPage = originals
        OverviewPage.fail = False


original_settings, original_ui, original_keypad = common.settings, common.ui, common.keypad
try:
    if CASE == 'model':
        test_model()
    elif CASE == 'page':
        from display import Display
        Display()
        test_page()
    else:
        uasyncio.run(test_flow())
finally:
    common.settings, common.ui, common.keypad = original_settings, original_ui, original_keypad

return_value.write(b'OK')
