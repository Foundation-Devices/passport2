# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The details of a child seed made in the Key Manager show its fingerprint: the one a
# wallet shows once the seed's words are entered there, so the two can be matched.

import common
import pages
import trezorcrypto
import utils
from display import Display
from flows import ViewDerivedKeyDetailsFlow
from stash import SecretStash
from tasks import bip85_seed
from utils import xfp2str

# BIP85 test vectors: the master key, and the words it derives at index 0.
XPRV = ('xprv9s21ZrQH143K2LBWUUQRFXhucrQqBpKdRRxNVq2zBqsx8HVqFk2uYo8km'
        'baLLHRdqtQpUm98uKfu3vca1LqdGhUtyoFnCNkfmXRyPXLjbKb')
XPRV_VERSION = 0x0488ADE4
WORDS = {
    12: 'girl mad pet galaxy egg matter matrix prison refuse sense ordinary nose',
    24: 'puppy ocean match cereal symbol another shed magic wrap hammer bulb intact gadget '
        'divorce twin tonight reason outdoor destroy simple truth cigar social volcano',
}
TN = {12: 1, 24: 0}
NOSTR_TN = 2


def wallet_xfp(words):
    # As a wallet gets it from the words, with no passphrase.
    seed = trezorcrypto.bip39.seed(words, '')
    return trezorcrypto.bip32.from_seed(seed, 'secp256k1').my_fingerprint()


class Settings:
    # What SensitiveValues reads: a temporary seed, and no passphrase.
    temporary_mode = True

    def __init__(self, seed):
        self.values = {'temporary_seed': seed}

    def get(self, key, default=None):
        return self.values.get(key, default)


spinner_calls = []


async def spinner(text, task, args=()):
    # Stands in for spinner_task: runs the task straight through. The real one only
    # finishes once the task calls on_done.
    spinner_calls.append(text)
    result = []

    async def on_done(*vals):
        result.extend(vals)

    await task(on_done, *args)
    assert result, 'the task never called on_done'
    return tuple(result)


class Page:
    # Stands in for LongTextPage and keeps what the flow asked it to show.
    shown = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    async def show(self):
        Page.shown.append(self.kwargs)
        return True


class ErrorPage:
    shown = []

    def __init__(self, text=None, **kwargs):
        self.text = text

    async def show(self):
        ErrorPage.shown.append(self.text)
        return True


encoded = []


def recording_encode(seed_bits=None, master_secret=None, xprv=None):
    # SecretStash.encode, keeping what went in and came out so their wiping can be checked.
    secret = original_encode(seed_bits=seed_bits, master_secret=master_secret, xprv=xprv)
    encoded.append((seed_bits, secret))
    return secret


def failing_encode(seed_bits=None, master_secret=None, xprv=None):
    encoded.append((seed_bits, None))
    raise MemoryError()


def wiped(value):
    return not any(value)


def run(coro):
    try:
        while True:
            coro.send(None)
    except StopIteration as done:
        return done.value


def details(tn):
    key = {'name': 'Child', 'index': 0, 'tn': tn, 'xfp': 0, 'hidden': False}
    flow = ViewDerivedKeyDetailsFlow(context=key)
    Page.shown.clear()
    ErrorPage.shown.clear()
    encoded.clear()
    run(flow.show_overview())
    return flow.result


original_settings = common.settings
original_spinner = utils.spinner_task
original_page = pages.LongTextPage
original_error_page = pages.ErrorPage
original_encode = SecretStash.encode
try:
    root = trezorcrypto.bip32.deserialize(XPRV, XPRV_VERSION, False)
    common.settings = Settings(SecretStash.encode(xprv=root))

    for num_words in (12, 24):
        assert trezorcrypto.bip39.from_data(bip85_seed(num_words, 0)) == WORDS[num_words]

    utils.spinner_task = spinner
    pages.LongTextPage = Page
    pages.ErrorPage = ErrorPage
    SecretStash.encode = staticmethod(recording_encode)

    for num_words in (12, 24):
        assert details(TN[num_words]) is True
        assert len(Page.shown) == 1 and not ErrorPage.shown
        text = Page.shown[0]['text']
        assert 'Fingerprint' in text, text
        assert text.endswith('\n' + xfp2str(wallet_xfp(WORDS[num_words]))), text
        # The child seed and its encoding are wiped once the fingerprint is read.
        assert len(encoded) == 1
        (seed, secret) = encoded[0]
        assert len(seed) == num_words * 4 // 3 and wiped(seed) and wiped(secret)
    assert len(spinner_calls) == 2

    # A Nostr key has no words, so no fingerprint and nothing to wait for.
    assert details(NOSTR_TN) is True
    page = Page.shown[0]
    assert 'Fingerprint' not in page['text']
    assert len(spinner_calls) == 2

    # Running out of memory while encoding the child seed still wipes it, ends the
    # spinner and shows an error instead of the details.
    SecretStash.encode = staticmethod(failing_encode)
    assert details(TN[12]) is False
    assert not Page.shown and len(ErrorPage.shown) == 1
    assert ErrorPage.shown[0].startswith('Unable to retrieve the fingerprint'), ErrorPage.shown
    assert len(spinner_calls) == 3
    assert len(encoded) == 1
    (seed, _secret) = encoded[0]
    assert len(seed) == 16 and wiped(seed)
finally:
    SecretStash.encode = staticmethod(original_encode)
    utils.spinner_task = original_spinner
    pages.LongTextPage = original_page
    pages.ErrorPage = original_error_page
    common.settings = original_settings

# The page shows no left button, so the left button must not close it.
Display()
page = pages.LongTextPage(**page)
page.left_action(True)
page.left_action(False)
assert not page.done and page.result is None
page.right_action(True)
page.right_action(False)
assert page.result is True

return_value.write(b'OK')
