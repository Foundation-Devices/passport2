# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Exercise message review and signing without keys or interactive pages.

import chains
import pages
import stash
import utils
import uasyncio as asyncio
import flows.sign_electrum_message_flow as electrum
from flows.health_check_common_flow import HealthCheckCommonFlow
from public_constants import AF_CLASSIC, AF_P2TR, AF_P2WPKH, AF_P2WPKH_P2SH, AFC_SCRIPT


class MockReviewPage:
    texts = []

    def __init__(self, text, **kwargs):
        assert kwargs['require_scroll_to_end']
        self.texts.append((text, kwargs['footer']))

    async def show(self):
        return True


class MockQuestionPage:
    texts = []

    def __init__(self, text, **kwargs):
        self.texts.append(text)

    async def show(self):
        return True


class MockSensitiveValues:
    def __enter__(self):
        self.chain = self
        return self

    def __exit__(self, *args):
        pass

    def derive_path(self, path):
        return path

    def address(self, node, addr_type):
        # As the chains do, for an address that several keys share.
        assert not addr_type & AFC_SCRIPT
        return '1BoatSLRHtKNngkdXEeobR76b53LETtpyT'


class MockFlow:
    subpath = "m/44'/0'/0'/0/0"
    addr_type = 0
    normal_signing = True
    do_sign = 'sign-electrum'
    sign_health_check = 'sign-microsd'
    show_signed = 'show-signed'
    format_signature = 'format-signature'
    bip322_request = None

    def goto(self, state, **kwargs):
        self.next_state = state

    def set_result(self, result):
        raise AssertionError('Unexpected rejection')


def check_paths():
    # The signing page always gives the path, and warns unless it is an address of a
    # standard account on the active network.
    address = '1BoatSLRHtKNngkdXEeobR76b53LETtpyT'
    cases = (
        ("m/44'/0'/0'/0/0", 'BTC'),
        ("m/49'/0'/7'/1/20", 'BTC'),
        ("m/84'/0'/0'/0/0", 'BTC'),
        ("m/86'/0'/0'/1/5", 'BTC'),
        ("m/84'/1'/0'/0/0", 'TBTC'),
        ("m/83696968'/39'/0'/12'/0'", None),    # BIP85
        ("m/44'/1237'/0'/0/0", None),           # Nostr
        ("m/48'/0'/0'/2'/0/0", None),           # Multisig
        ("m/84'/2'/0'/0/0", None),
        ("m/84/0'/0'/0/0", None),
        ("m/84'/0'/0/0/0", None),
        ("m/84'/0'/0'/2/0", None),
        ("m/84'/0'/0'/0'/0", None),
        ("m/84'/0'/0'/0/0'", None),
        ("m/84'/0'/0'", None),
        ("m/84'/0'/0'/0/0/0", None),
        ('m', None),
        ('', None),
    )
    current_chain = chains.current_chain
    try:
        for ctype in ('BTC', 'TBTC'):
            chain = chains.get_chain(ctype)
            chains.current_chain = lambda: chain
            for path, standard in cases:
                text = utils.sign_message_question(address, path)
                assert utils.stylize_address(address) in text
                assert text.endswith('\n' + (path or 'm')), text
                warned = "This path isn't in a standard %s account." % chain.name in text
                assert warned == (standard != ctype), (path, ctype)
    finally:
        chains.current_chain = current_chain


signed_messages = []


async def mock_sign_spinner(label, task, args):
    assert task is electrum.sign_text_file_task
    signed_messages.append(args[0])
    return (b'signature', args[3], None)


async def check_electrum_address_types():
    # A message by QR is signed with the address of its path's key. A multisig wallet's
    # key has no address of its own type, so it signs with its classic one.
    for path, addr_type in (("m/44'/0'/0'/0/0", AF_CLASSIC),
                            ("m/49'/0'/0'/0/0", AF_P2WPKH_P2SH),
                            ("m/84'/0'/0'/0/0", AF_P2WPKH),
                            ("m/86'/0'/0'/0/0", AF_P2TR),
                            ("m/48'/0'/0'/1'/0/0", AF_CLASSIC),
                            ("m/48'/0'/0'/2'/0/0", AF_CLASSIC),
                            ("m/45'/0/0/0", AF_CLASSIC)):
        flow = MockFlow()
        flow.subpath = path
        flow.message = 'message'
        await electrum.SignElectrumMessageFlow.show_message(flow)
        assert flow.next_state == flow.do_sign
        assert flow.addr_format == addr_type, path


async def run_tests():
    check_paths()
    original_text_page = pages.LongTextPage
    original_question_page = pages.LongQuestionPage
    original_electrum_text_page = electrum.LongTextPage
    original_electrum_question_page = electrum.LongQuestionPage
    original_sensitive_values = stash.SensitiveValues
    original_spinner = utils.spinner_task
    original_electrum_spinner = electrum.spinner_task
    original_current_chain = chains.current_chain
    try:
        # This test runs without settings, which hold the network.
        chains.current_chain = lambda: chains.get_chain('BTC')
        pages.LongTextPage = electrum.LongTextPage = MockReviewPage
        pages.LongQuestionPage = electrum.LongQuestionPage = MockQuestionPage
        stash.SensitiveValues = MockSensitiveValues
        utils.spinner_task = electrum.spinner_task = mock_sign_spinner

        cases = (
            ('trailing space ', 'trailing space '),
            ('leading and interior\nwhitespace', 'leading and interior\nwhitespace'),
            ('I approve A' + '\n' * 40 + 'and B', 'I approve A' + '\n' * 40 + 'and B'),
            ('\nfirst\n\nsecond\n', '\nfirst\n\nsecond\n'),
            ('first\r\n#ff0000 second#\r\n', 'first\r\n##ff0000 second##\r\n'),
            ('literal # and ## hashes', 'literal ## and #### hashes'),
            ('#ff0000 red#', '##ff0000 red##'),
            ('before #00ff00 green# after #', 'before ##00ff00 green## after ##'),
        )
        await check_electrum_address_types()
        for message, displayed in cases:
            for is_electrum in (True, False):
                flow = MockFlow()
                flow.message = flow.text = message
                MockReviewPage.texts = []
                MockQuestionPage.texts = []
                before = len(signed_messages)
                if is_electrum:
                    await electrum.SignElectrumMessageFlow.show_message(flow)
                    assert flow.next_state == flow.do_sign
                else:
                    await HealthCheckCommonFlow.show_message(flow)
                    assert flow.next_state == flow.sign_health_check
                warning = None
                if message.endswith(' ') or message.endswith('\n'):
                    warning = ('This message ends with whitespace.', 'It will be included in the signature.')
                assert MockReviewPage.texts == [('\n' + displayed, warning)]
                assert len(MockQuestionPage.texts) == 1
                assert MockQuestionPage.texts[0].endswith('\n' + flow.subpath)
                assert len(signed_messages) == before
                assert flow.message == flow.text == message
                if is_electrum:
                    await electrum.SignElectrumMessageFlow.do_sign(flow)
                else:
                    await HealthCheckCommonFlow.sign_health_check(flow)
                assert len(signed_messages) == before + 1
                assert signed_messages[-1] == message
        return_value.write(b'OK')
    finally:
        pages.LongTextPage = original_text_page
        pages.LongQuestionPage = original_question_page
        electrum.LongTextPage = original_electrum_text_page
        electrum.LongQuestionPage = original_electrum_question_page
        stash.SensitiveValues = original_sensitive_values
        utils.spinner_task = original_spinner
        electrum.spinner_task = original_electrum_spinner
        chains.current_chain = original_current_chain


asyncio.run(run_tests())
