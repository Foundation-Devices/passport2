# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The Signing Overview shows what the review pages show: for a single-key wallet, a
# multisig wallet and a wallet policy, its coins and totals are the inputs', and its
# amounts, fee, total and warnings are those of the pages that follow it. CASE comes
# from test_unit.py.
#
# - single-sig: made with embit, testnet, for the BIP39 test vector seed (abandon x11
#   about). Three inputs of account 0 at m/84'/1'/0'/0/0-2 and one of account 1 at
#   m/84'/1'/1'/0/0, each with its previous transaction. One output pays another wallet,
#   one is change at m/84'/1'/0'/1/0, and the fee is 1000 sats.
# - multisig: the 2-of-2 P2WSH wallet of psbt_other_wallet_single_key.py, case
#   multisig-first.
# - policy: the 'Recovery' policy of wallet_policy_psbt.py, whose input has only its
#   witness UTXO, so the fee is unverified.
# - every-output: made with embit as single-sig. Two inputs of account 0 at
#   m/84'/1'/0'/0/0-1. Five recipients of five script types, with two change outputs at
#   m/84'/1'/0'/1/0-1 among them, and a fee of 1000 sats. The overview lists only some
#   recipients, and the review pages after it, with the overview on or off, show every
#   output on a page of its own, change included, with its amount and full address.

import uasyncio
from ubinascii import a2b_base64, unhexlify
from uio import BytesIO

import common
import flows
import history
import pages
import stash
from flows import sign_psbt_common_flow
from flows.sign_psbt_common_flow import FEE_WARNINGS, SignPsbtCommonFlow, render_amount
from pages import signing_overview_page
from multisig_wallet import MultisigWallet
from psbt import psbtObject
from public_constants import AF_P2WSH
from registration_mac import RegistrationKey
from signing_overview import Overview
from wallet_policy import MiniscriptPolicy


class MemorySettings:
    def __init__(self):
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


SEED = unhexlify('5eb00bbddcf069084889a8ab9155568165f5c453ccb85e70811aaed6f6da5fc1'
                 '9a5ac40b389cd370d086206dec8aa6c43daea6690f20ad3d8d48b2d2ce9e38e4')
XFP = int.from_bytes(unhexlify('73c5da0a'), 'little')
SINGLE_SIG_PSBT = (
    'cHNidP8BAOwCAAAABP0GijNXAcScyss3f+6+ybNssrghD65UoO2qjGstng9VAAAAAAD9////F7sanWA5EHzTFVcF/SbH9QuO'
    '8wPGHz3kDPLKJdqlIA0AAAAAAP3///8VV9citTMVZtShYoIgdgEsnNdH27nlZKvlXIlOW4lZoAAAAAAA/f///wLOZAjjNIsq'
    'jfeRqOBj9TYcjwHqNhoN8YF1QkYQHJ19AAAAAAD9////AqC7DQAAAAAAFgAUIiIiIiIiIiIiIiIiIiIiIiIiIiJIUwUAAAAA'
    'ABYAFC80qhzwClOwVaKRoDp9RfCmmItSAAAAAAABAFICAAAAAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAAAA'
    'AAD/////ASChBwAAAAAAFgAU0MSj7wnpl7bpnjl+UY/j5BoRjKEAAAAAAQEfIKEHAAAAAAAWABTQxKPvCemXtumeOX5Rj+Pk'
    'GhGMoSIGAuerJTe11J6XAwmq4G6eSfNs4cn+u9ROyODRzKC0+cMZGHPF2gpUAACAAQAAgAAAAIAAAAAAAAAAAAABAFICAAAA'
    'AQICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAAAAAAD/////AYAaBgAAAAAAFgAUb6AWUAo8anN+uyYOLdyni6kj'
    'RVgAAAAAAQEfgBoGAAAAAAAWABRvoBZQCjxqc367Jg4t3KeLqSNFWCIGA+7tIFppAi/tSmKgJFfzaZsZwGv3S/gBrMbZroS8'
    'FqnhGHPF2gpUAACAAQAAgAAAAIAAAAAAAQAAAAABAFICAAAAAQMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAAAA'
    'AAD/////AaCGAQAAAAAAFgAUM0kk6vRugG6Gs1N6EvgVlQMNc6cAAAAAAQEfoIYBAAAAAAAWABQzSSTq9G6AboazU3oS+BWV'
    'Aw1zpyIGAjORk8NM2OyyHr1Ir2Tq1x14ITRw1h1ydPkySJ1rohvTGHPF2gpUAACAAQAAgAAAAIAAAAAAAgAAAAABAFICAAAA'
    'AQQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEAAAAAAD/////AZDQAwAAAAAAFgAUD6F0YcaOwiQaTEpe33mcvi+P'
    'tEkAAAAAAQEfkNADAAAAAAAWABQPoXRhxo7CJBpMSl7feZy+L4+0SSIGAkrI2mQw7Bw9fbHAHryybwNzA6KFZVh7dqJ1zV0o'
    'ba3gGHPF2gpUAACAAQAAgAEAAIAAAAAAAAAAAAAAIgIDXUnszVTQCZ5DZ2J3x6bUYl1hHaiKXfSb+VF6d5Gnd6UYc8XaClQA'
    'AIABAACAAAAAgAEAAAAAAAAAAA=='
)
MULTISIG_PSBT = (
    'cHNidP8BAHsCAAAAAk1oN9alh7c8YXi/mKDvA7RCAIKbWZNNjL+ItmZRMYmdAAAAAAD/////u11s9yqStbksPGrQEl3b'
    'iqogAPxZ6ftsmW0bjhdr8hcAAAAAAP////8BuIIBAAAAAAAWABQ9oKR+hY1VFQMorVCszfwtT9sNXAAAAAAAAQBeAgAA'
    'AAF3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3d3dwAAAAAA/////wFAnAAAAAAAACIAID5uOjm1SdiqsuPDLwHv'
    'BXDRt9FwVw1Pq1nFWIL8d54VAAAAAAEBK0CcAAAAAAAAIgAgPm46ObVJ2Kqy48MvAe8FcNG30XBXDU+rWcVYgvx3nhUi'
    'AgMLkO0uhrrX8qT+l2m7QX17qcqhEkgH2/s2Lfvutl5+AUgwRQIhALYE0M65igPTzw7lM3Mw3I2kd+kYvGkdNPi+YP5N'
    'dUcuAiB7AmagjWNEdgFQ2zL74A0YV09Vx61WUmyj1cqVOES7rwEBAwQBAAAAAQVHUiEDC5DtLoa61/Kk/pdpu0F9e6nK'
    'oRJIB9v7Ni377rZefgEhA6qTtqcO0hZYry+vzHNEzMW/8HA82HK9nZ8Ggl4C8hRcUq4iBgMLkO0uhrrX8qT+l2m7QX17'
    'qcqhEkgH2/s2Lfvutl5+ARxzxdoKMAAAgAEAAIAAAACAAgAAgAAAAAAAAAAAIgYDqpO2pw7SFlivL6/Mc0TMxb/wcDzY'
    'cr2dnwaCXgLyFFwcuGiN8TAAAIABAACAAAAAgAIAAIAAAAAAAAAAAAABAF4CAAAAAYiIiIiIiIiIiIiIiIiIiIiIiIiI'
    'iIiIiIiIiIiIiIiIAAAAAAD/////AWDqAAAAAAAAIgAgJiV2c+wOu51NvVohlhZFWm3K2THzOe3jt+T33YteXCsAAAAA'
    'AQErYOoAAAAAAAAiACAmJXZz7A67nU29WiGWFkVabcrZMfM57eO35Pfdi15cKwEFR1IhAo9DY89LkXlnRGmOzk/PH8zt'
    'S6Q51C34LPpDlMPZFTm+IQNolXLiiw/tqdaYHAI32eXe2/7BbecUP2gKAu1dFZ91h1KuIgYDaJVy4osP7anWmBwCN9nl'
    '3tv+wW3nFD9oCgLtXRWfdYccc8XaCjAAAIABAACAAAAAgAIAAIAAAAAAAQAAACIGAo9DY89LkXlnRGmOzk/PH8ztS6Q5'
    '1C34LPpDlMPZFTm+HLhojfEwAACAAQAAgAAAAIACAACAAAAAAAEAAAAAAA=='
)
MULTISIG_XPUBS = (
    (XFP, "m/48'/1'/0'/2'",
     'tpubDFH9dgzveyD8zTbPUFuLrGmCydNvxehyNdUXKJAQN8x4aZ4j6UZqGfnqFrD4NqyaTVGKbvEW54tsvPTK2UoSbCC1PJY8iCNiwTL3RWZEheQ'),
    (int.from_bytes(unhexlify('b8688df1'), 'little'), "m/48'/1'/0'/2'",
     'tpubDEfobrrtptRTbKf4gysDhoabneABDTAcdj3Vbn4XwPsLE2pmqpizSPRG6zHsbAMuiSgWmWPsYCLHTKTPpyrGJ5rAoTpKoQNZcxodiPf2tSJ'),
)
POLICY_KEYS = (
    "[4ba43603/84'/0'/0']"
    'xpub6CFtfy4QXsEUW5CtgE7mZe1Lvs15Yw7ctjdyaDRy89JdhtyM1wFf8uY2BdyJ3JmAFfrHdw77hEit1ebVXxB2dytGAvq9mmQJ2c83G1q8P7A',
    "[8dfc9b34/84'/0'/0']"
    'xpub6DCej1mg88MtuioUhGkKje5aJMMFbUswXEcrqt46xGCtwy48Q6D5YaFrhWykLp4ZeqM6XpeXxWuudr7EZkmMT4abxjZRMEhFRBw4SRmjTzY',
)
POLICY_PSBT = (
    'cHNidP8BAH0CAAAAARERERERERERERERERERERERERERERERERERERERERERAAAAAAD+////AkCcAAAAAAAAFgAU+VKOB0Yx'
    'CX/JIFOUnH4pv76pmxt45gAAAAAAACIAIBQNx0qU+iLrkj8cwktB0/JDXPxgHaxHJwQE4AX2biNHAAAAAAABASughgEAAAAA'
    'ACIAIL1vQENUdKouleK1JZzGQSakjVf6Edv+C09oOEzkGPG7AQVLIQIE4W+zgtYA9gyHBVoH0QTwDeJv4cIajiUN0zWuRHEp'
    'RqxzZCEDSfcwW2+LRqxR53wkQyso0V56ZmcmEN1Bu9w0JUgxjnmtWrJoIgYCBOFvs4LWAPYMhwVaB9EE8A3ib+HCGo4lDdM1'
    'rkRxKUYYS6Q2A1QAAIAAAACAAAAAgAAAAAAFAAAAIgYDSfcwW2+LRqxR53wkQyso0V56ZmcmEN1Bu9w0JUgxjnkYjfybNFQA'
    'AIAAAACAAAAAgAAAAAAFAAAAAAABAUshApWOxM8od+Dx3R9ioG/Vi/Iebvd7cMCz/x1xixzhgZj6rHNkIQPVlFife7kL+nve'
    'D8adbK1Lq/DMwLoDlx/GFT0kj8ql/q1asmgiAgKVjsTPKHfg8d0fYqBv1YvyHm73e3DAs/8dcYsc4YGY+hhLpDYDVAAAgAAA'
    'AIAAAACAAQAAAAYAAAAiAgPVlFife7kL+nveD8adbK1Lq/DMwLoDlx/GFT0kj8ql/hiN/Js0VAAAgAAAAIAAAACAAQAAAAYA'
    'AAAA'
)

BATCH_PSBT = (
    'cHNidP8BAP1RAQIAAAAC0Cnw1uh2YK8uGCfxLokr3ahEqMHSBagkO77B+xk2Hi8AAAAAAP3///952Skj2l+WkuDSfIOlQBEU'
    'fcl+jTg0ItIXhGrsY8JWDAAAAAAA/f///weghgEAAAAAABYAFDExMTExMTExMTExMTExMTExMTEx4JMEAAAAAAAWABQvNKoc'
    '8ApTsFWikaA6fUXwppiLUrCtAQAAAAAAIlEgeb5mfvncu6xVoGKVzocLBwKb/NstzijZWfKBWxb4F5jA1AEAAAAAABepFDMz'
    'MzMzMzMzMzMzMzMzMzMzMzMzh1gJAwAAAAAAFgAUs5ELcFvbnMB2UyD8QJboZehK0sjQ+wEAAAAAABl2qRQ0NDQ0NDQ0NDQ0'
    'NDQ0NDQ0NDQ0NIis4CICAAAAAAAiACA1NTU1NTU1NTU1NTU1NTU1NTU1NTU1NTU1NTU1NTU1NQAAAAAAAQBSAgAAAAEFBQUF'
    'BQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQAAAAAA/////wFgrgoAAAAAABYAFNDEo+8J6Ze26Z45flGP4+QaEYyhAAAA'
    'AAEBH2CuCgAAAAAAFgAU0MSj7wnpl7bpnjl+UY/j5BoRjKEiBgLnqyU3tdSelwMJquBunknzbOHJ/rvUTsjg0cygtPnDGRhz'
    'xdoKVAAAgAEAAIAAAACAAAAAAAAAAAAAAQBSAgAAAAEGBgYGBgYGBgYGBgYGBgYGBgYGBgYGBgYGBgYGBgYGBgAAAAAA////'
    '/wGAGgYAAAAAABYAFG+gFlAKPGpzfrsmDi3cp4upI0VYAAAAAAEBH4AaBgAAAAAAFgAUb6AWUAo8anN+uyYOLdyni6kjRVgi'
    'BgPu7SBaaQIv7UpioCRX82mbGcBr90v4AazG2a6EvBap4RhzxdoKVAAAgAEAAIAAAACAAAAAAAEAAAAAACICA11J7M1U0Ame'
    'Q2did8em1GJdYR2oil30m/lReneRp3elGHPF2gpUAACAAQAAgAAAAIABAAAAAAAAAAAAACICA/N/lge+RmFRCIX0+WCVTa38'
    'CvkepyL+KTXKOcHlTClIGHPF2gpUAACAAQAAgAAAAIABAAAAAQAAAAAAAA=='
)
# Its outputs in order: each one's review page title, amount and address.
BATCH_OUTPUTS = (
    ('Output 1/5', 100000, 'tb1qxycnzvf3xycnzvf3xycnzvf3xycnzvf3sk893r'),
    ('Change Amount 1/2', 300000, 'tb1q9u62588spffmq4dzjxsr5l297znf3z6j5p2688'),
    ('Output 2/5', 110000, 'tb1p0xlxvlhemja6c4dqv22uapctqupfhlxm9h8z3k2e72q4k9hcz7vq47zagq'),
    ('Output 3/5', 120000, '2MwuwnWHKuPv74ExQ17YvwboZ5yMGwqUamA'),
    ('Change Amount 2/2', 199000, 'tb1qkwgskuzmmwwvqajnyr7yp9hgvh5y45kg8wvdmd'),
    ('Output 4/5', 130000, 'mkGyyDnacBPmvsj184My5JAdanNNtLUEu7'),
    ('Output 5/5', 140000, 'tb1qx56n2df4x56n2df4x56n2df4x56n2df4x56n2df4x56n2df4x56sm4lw6p'),
)


class SeedSecrets:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def derive_path(self, path, register=True):
        from trezorcrypto import bip32
        from utils import str_to_keypath

        node = bip32.from_seed(SEED, 'secp256k1')
        for index in str_to_keypath(0, path)[1:]:
            node.derive(index)
        return node


class Seed:
    # The Secure Element's secret, which keys each registration's MAC.
    def fetch(self):
        return bytearray(range(1, 73))


class NoValueCache:
    @staticmethod
    def record_amounts(entries):
        pass


class UI:
    def set_page(self, page):
        pass


class ReviewFlow(SignPsbtCommonFlow):
    def __init__(self, psbt):
        super().__init__(0)
        self.psbt = psbt


class SigningFlow(ReviewFlow):
    # From the change check to the question before signing.
    def __init__(self, psbt):
        super().__init__(psbt)
        self.state = self.verify_change

    async def sign_transaction(self):
        self.set_result(True)


class ReviewPage:
    # Each page shown, in order: the overview, or a review page's text.
    shown = []

    def __init__(self, text, **kwargs):
        self.shown.append(plain(text))

    async def show(self):
        return True


class OverviewPage(ReviewPage):
    def __init__(self, overview, chain, card_header=None):
        self.shown.append(overview)


async def run_now(text, task, args=(), **kwargs):
    # The change check, without its spinner.
    result = []

    async def on_done(*values):
        result.extend(values)
    await task(on_done, *args)
    return result


class PolicyPages:
    # What the policy's signing pages say.
    texts = []

    def __init__(self, page_class, page_args):
        PolicyPages.texts = [args['text'] for args in page_args]

    async def run(self):
        return True


def plain(page):
    # A page's text as shown: its texts and status lines, without colour commands. A
    # command is "#rrggbb text#", and "##" is a literal '#'.
    text = '\n'.join([page] if isinstance(page, str) else [part if isinstance(part, str) else part[2] for part in page])
    shown = []
    index = 0
    while index < len(text):
        if text[index] != '#':
            shown.append(text[index])
            index += 1
        elif text[index + 1:index + 2] == '#':
            shown.append('#')
            index += 2
        elif text[index + 7:index + 8] == ' ' and all(char in '0123456789abcdef' for char in text[index + 1:index + 7]):
            index += 8
        else:
            index += 1
    return ''.join(shown)


async def read(psbt_base64, multisig=None):
    # As validate_psbt_task() does.
    psbt = psbtObject.read_psbt(BytesIO(a2b_base64(psbt_base64)))
    psbt.active_multisig = multisig
    await psbt.validate()
    psbt.consider_inputs()
    psbt.find_signed_wallet()
    psbt.consider_keys()
    psbt.consider_timelocks()
    psbt.consider_outputs()
    return psbt


async def check(psbt, sources, paths=None):
    overview = Overview(psbt)
    assert overview.sources == sources, overview.sources
    # Every input once, and every amount.
    assert sum(source[1] for source in overview.sources) == psbt.num_inputs
    assert sum(source[2] for source in overview.sources) == psbt.total_value_in

    flow = ReviewFlow(psbt)
    pages = [plain(text) for text, _ in flow.review_pages()]

    def page(title):
        found = [text for text in pages if title in text]
        assert len(found) == 1, (title, pages)
        return found[0]

    sent = 0
    rows, below = overview.rows()
    assert not below, 'Every output is shown here'
    for label, value, own, warn in rows:
        if label == 'Fee':
            continue
        title = 'Change Amount' if label == 'Change' else label + '/'
        assert render_amount(flow.chain, value) in page(title), (label, pages)
        if not own:
            sent += value
    assert sent + sum(value for label, value, own, _ in rows if own) == psbt.total_value_out

    fee = [text for text in pages if 'Network Fee' in text]
    if overview.fee is None:
        assert psbt.calculate_fee() is None or not psbt.fee_is_verified
        assert all('Unverified' in text for text in fee)
    else:
        assert overview.fee == psbt.calculate_fee()
        # The fee, and the total: what is sent and the fee.
        assert all(render_amount(flow.chain, overview.fee) in text and
                   render_amount(flow.chain, sent + overview.fee) in text for text in fee), fee

    # Each warning the footer counts is on a page: under the fee, or one of its own.
    notes = sum(label in text for text in fee for label in FEE_WARNINGS)
    assert overview.fee_warn == bool(notes)
    others = overview.warnings - notes
    for index in range(others):
        page('Warning {}/{}'.format(index + 1, others))
    assert not [text for text in pages if 'Warning {}/'.format(others + 1) in text]

    assert overview.paths == paths, overview.paths
    if paths:
        original = flows.SeriesOfPagesFlow
        flows.SeriesOfPagesFlow = PolicyPages
        try:
            await flow.show_policy_authorization()
        finally:
            flows.SeriesOfPagesFlow = original
        text = '\n'.join(PolicyPages.texts)
        for name in paths:
            assert name in text, (name, text)
    return overview


async def every_output(settings):
    settings.set('chain', 'TBTC')
    settings.set('xfp', XFP)
    psbt = await read(BATCH_PSBT)
    assert not psbt.warnings, psbt.warnings
    originals = pages.LongTextPage, signing_overview_page.SigningOverviewPage, sign_psbt_common_flow.spinner_task
    pages.LongTextPage, signing_overview_page.SigningOverviewPage = ReviewPage, OverviewPage
    sign_psbt_common_flow.spinner_task = run_now
    try:
        shown = {}
        for setting in (False, True):
            settings.set('signing_overview', setting)
            ReviewPage.shown = []
            assert await SigningFlow(psbt).run()
            shown[setting] = ReviewPage.shown
    finally:
        pages.LongTextPage, signing_overview_page.SigningOverviewPage, sign_psbt_common_flow.spinner_task = originals

    # On, the overview comes first and sums up the outputs. The pages after it are the same
    # as with it off.
    overview = shown[True][0]
    rows, below = overview.rows()
    assert rows == [('2 x Change', 499000, True, False), ('Fee', 1000, False, False),
                    ('5 outputs', 600000, False, False)], rows
    assert [row[:2] for row in below] == [('Output {}'.format(index + 1), 100000 + 10000 * index) for index in range(5)]
    review = shown[False]
    assert shown[True][1:] == review
    # Each output on a page of its own, with its title, amount and full address. Change
    # is verified.
    chain = ReviewFlow(psbt).chain
    seen = []
    for title, value, address in BATCH_OUTPUTS:
        found = [index for index, text in enumerate(review)
                 if address in text.replace(' ', '').replace('\n', '')]
        assert len(found) == 1, (address, review)
        text = review[found[0]]
        assert title in text and render_amount(chain, value) in text, (title, text)
        if title.startswith('Change'):
            assert 'Verified' in text, text
        seen += found
    assert len(set(seen)) == len(BATCH_OUTPUTS)


async def run_test():
    settings = common.settings
    if CASE == 'every-output':
        await every_output(settings)
    elif CASE == 'single-sig':
        settings.set('chain', 'TBTC')
        settings.set('xfp', XFP)
        settings.set('accounts', [{'name': 'Savings', 'acct_num': 1, 'xfp': XFP}])
        psbt = await read(SINGLE_SIG_PSBT)
        overview = await check(psbt, [['Primary', 3, 1000000, False], ['Savings', 1, 250000, False]])
        assert overview.rows() == ([('Output 1', 900000, False, False), ('Change', 349000, True, False),
                                    ('Fee', 1000, False, False)], []), overview.rows()
        assert overview.footer() is None
    elif CASE == 'multisig':
        settings.set('chain', 'TBTC')
        settings.set('xfp', XFP)
        wallet = MultisigWallet('Vault', (2, 2), MULTISIG_XPUBS, -1, addr_fmt=AF_P2WSH, chain_type='TBTC')
        psbt = await read(MULTISIG_PSBT, wallet)
        overview = await check(psbt, [['Vault', 2, 100000, False]])
        assert overview.rows() == (
            [('Output 1', 99000, False, False), ('Fee', 1000, False, False)], []), overview.rows()
        assert overview.footer() == 'No change output'
    else:
        policy = MiniscriptPolicy('Recovery', 'BTC', 'wsh(or_d(pk(@0/**),and_v(v:pk(@1/**),older(10))))',
                                  POLICY_KEYS, (0,))
        settings.set('chain', 'BTC')
        settings.set('xfp', 53912651)
        with RegistrationKey() as key:
            settings.set('wallet_policies', [key.sign(policy)])
        psbt = await read(POLICY_PSBT)
        # Its sequence disables relative timelocks, so only the path without one is usable.
        overview = await check(psbt, [['Recovery', 1, 100000, True]], ['Spend now (1-of-1)'])
        assert overview.rows() == ([('Output 1', 40000, False, False), ('Change', 59000, True, False),
                                    ('Fee', None, False, True)], []), overview.rows()
        assert overview.footer() == '1 warning follows'


originals = (common.settings, common.ui, common.pa, stash.SensitiveValues, history.OutptValueCache,
             history.verify_amount)
common.settings = MemorySettings()
common.ui = UI()
common.pa = Seed()
stash.SensitiveValues = SeedSecrets
history.OutptValueCache = NoValueCache
history.verify_amount = lambda *args: None
try:
    uasyncio.run(run_test())
finally:
    (common.settings, common.ui, common.pa, stash.SensitiveValues, history.OutptValueCache,
     history.verify_amount) = originals

return_value.write(b'OK')
