# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A seed stored as an extended private key has no words, so it can't take a passphrase.
# Applying one is refused before anything changes, with the reason, and the seed still
# opens afterwards. View Seed Words says there are none to show, instead of failing to
# read the seed.

import common
import pages
import stash
import trezorcrypto
import uasyncio as asyncio
import utils

from errors import Error
from ext_settings import ExtSettings
from flows import ApplyPassphraseFlow, ViewSeedWordsFlow
from tasks import apply_passphrase_task

WORDS = stash.SecretStash.encode(seed_bits=bytes(16))
XPRV = stash.SecretStash.encode(xprv=trezorcrypto.bip32.from_seed(bytes(range(64)), 'secp256k1'))
MASTER = stash.SecretStash.encode(master_secret=bytes(range(32)))


class Seed:
    def __init__(self, secret):
        self.secret = secret
        self.fetched = []

    def is_secret_blank(self):
        return False

    def fetch(self):
        self.fetched.append(bytearray(self.secret))
        return self.fetched[-1]


def apply(passphrase):
    errors = []

    async def on_done(error):
        errors.append(error)

    asyncio.run(apply_passphrase_task(on_done, passphrase))
    assert len(errors) == 1
    return errors[0]


class UnreadableSeed(Seed):
    def fetch(self):
        raise RuntimeError('secure element')


async def spinner(text, task, args=()):
    # Stands in for spinner_task: runs the task straight through.
    result = []

    async def on_done(*vals):
        result.append(vals)

    await task(on_done, *args)
    assert len(result) == 1
    return result[0]


shown = []


def recording_page(name):
    class Page:
        def __init__(self, text=None, **kwargs):
            self.text = text

        async def show(self):
            shown.append((name, self.text))
            return True
    return Page


def view_seed_words():
    # The words View Seed Words goes on to show, or None if it ends before that, and the
    # pages it opened.
    del shown[:]
    flow = ViewSeedWordsFlow(qr_button=True)
    asyncio.run(flow.generate_words())
    assert flow.done == (flow.words is None) and not flow.result
    return flow.words, list(shown)


def enter_passphrase(passphrase):
    # The pages the passphrase flow opens as it applies one. The flow must end there.
    del shown[:]
    flow = ApplyPassphraseFlow()
    flow.passphrase = passphrase
    asyncio.run(flow.apply_passphrase())
    assert flow.done and flow.result is False
    return list(shown)


def active_wallet():
    return (stash.get_passphrase(), stash.bip39_hash, root_fingerprint(),
            common.settings.get('xfp'), common.settings.get('xpub'))


def root_fingerprint():
    with stash.SensitiveValues() as sv:
        return sv.get_xfp()


def use(secret):
    common.pa = Seed(secret)
    stash.clear_passphrase()
    stash.bip39_hash = ''
    return root_fingerprint()


originals = (common.settings, common.pa)
original_pages = (utils.spinner_task, pages.InfoPage, pages.ErrorPage)
try:
    utils.spinner_task = spinner
    pages.InfoPage = recording_page('info')
    pages.ErrorPage = recording_page('error')
    common.settings = ExtSettings(slots=[], slot_size=8192)
    for secret in (XPRV, MASTER):
        xfp = use(secret)
        assert not stash.has_seed_words()
        assert apply('one') is Error.NOT_BIP39_MODE
        assert stash.get_passphrase() == '' and stash.bip39_hash == ''
        assert root_fingerprint() == xfp

        # Clearing always works.
        assert apply('') is None
        assert root_fingerprint() == xfp

        before = active_wallet()
        assert before[3] == xfp and before[4]
        assert enter_passphrase('one') == [
            ('error', "This seed was imported without seed words, so it can't use a passphrase.")]
        assert active_wallet() == before

        assert view_seed_words() == (
            None, [('info', 'This seed was imported without seed words, so there are none to show.')])

    xfp = use(WORDS)
    assert stash.has_seed_words()
    assert not any(common.pa.fetched[-1])
    assert apply('one') is None
    assert stash.get_passphrase() == 'one' and root_fingerprint() != xfp
    assert apply('') is None
    assert root_fingerprint() == xfp
    assert view_seed_words() == (['abandon'] * 11 + ['about'], [])

    # A seed that can't be read is still an error.
    common.pa = UnreadableSeed(WORDS)
    assert view_seed_words() == (None, [('error', 'Unable to retrieve seed: secure element')])
finally:
    stash.bip39_hash = ''
    common.settings, common.pa = originals
    utils.spinner_task, pages.InfoPage, pages.ErrorPage = original_pages

return_value.write(b'OK')
