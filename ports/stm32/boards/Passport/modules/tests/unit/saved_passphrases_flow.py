# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Saving a passphrase to microSD after confirming its fingerprint, loading it from the
# list, refusing one whose fingerprint doesn't match, cancelling, and deleting one. The
# passphrase is really applied and the file really encrypted; the pages and the card slot
# are replaced. A passphrase that wasn't active yet brings the question about its wallet's
# multisig wallets and policies.

import common
import files
import flows
import pages
import pyb
import saved_passphrases
import stash
import uasyncio as asyncio
import uos
import utils
from errors import Error
from ext_settings import ExtSettings
from flows import flow as flow_module
from passport import Noise
from tasks import apply_passphrase_task
from utils import xfp2str

# abandon ... about
SECRET = stash.SecretStash.encode(seed_bits=bytes(16))
BASE_XFP = stash.SecretStash.decode(SECRET)[2].my_fingerprint()
HIDDEN_XFP = stash.SecretStash.decode(SECRET, 'hidden')[2].my_fingerprint()
ROOT = '/tmp/saved_passphrases_sd'
PATH = ROOT + '/' + saved_passphrases.FILE_NAME
EXPLAINER = ('Type with care. All passphrases are valid.\n\nPassport clears your passphrase when you shut '
             'down. You can save an encrypted copy to microSD to restore it later.')
SAVE_QUESTION = ('Save this passphrase to microSD?\n\nYour passphrase will be encrypted. Anyone with your seed '
                 'phrase and this original card can restore it.\n\nKeep a separate backup in case the card is '
                 'lost or damaged.')
events = []
answers = []
failing_clear = []


class Seed:
    def is_secret_blank(self):
        return False

    def fetch(self):
        return bytearray(SECRET)


class MockPage:
    def __init__(self, text=None, card_header=None, options=None, **kwargs):
        self.options = options
        events.append((type(self).__name__, text or (card_header or {}).get('title'),
                       [option['label'] for option in options] if options else None))

    async def show(self):
        answer = answers.pop(0)
        if callable(answer):
            answer = answer()
        if self.options is None or answer is None:
            return answer
        return self.options[answer]['value']


class MockUI:
    active_card_idx = 0

    def update_cards(self, **kwargs):
        events.append(('update cards',))

    def start_card_task(self, **kwargs):
        pass


class MockCardSlot:
    present = True

    def __enter__(self):
        if not MockCardSlot.present:
            raise files.CardMissingError
        return self

    def __exit__(self, *args):
        return False

    @staticmethod
    def get_sd_root():
        return ROOT


class OtherCard:
    def cid(self):
        return b'another sd card!'


async def mock_spinner_task(text, task, args=(), **kwargs):
    if failing_clear and text == 'Clearing passphrase':
        return (Error.NOT_BIP39_MODE,)
    result = []

    async def on_done(*args):
        result.extend(args)

    await task(on_done, *args)
    return tuple(result)


async def no_wait(self):
    pass


async def mock_review():
    events.append(('review', common.settings.get('xfp')))


def reraise(e):
    raise e


def saved():
    entries = saved_passphrases.load()
    try:
        return [(xfp, bytes(passphrase)) for xfp, passphrase in entries]
    finally:
        saved_passphrases.wipe(entries)


async def run(flow, *script):
    events.clear()
    answers[:] = script
    result = await flow.run()
    assert answers == [], (answers, events)
    return result


def page(name, text=None, labels=None):
    return (name, text, labels)


def on_card():
    contents = []
    for path in (PATH, PATH + '.tmp'):
        try:
            with open(path, 'rb') as fd:
                contents.append(fd.read())
        except OSError:
            contents.append(None)
    return contents


async def cancel_load():
    # Back out of the actions and the list, or skip inserting a card: the wallet stays.
    wallet = stash.get_passphrase(), common.settings.get('xfp')
    assert await run(flows.RestorePassphraseFlow(), 0, None, None) is False
    MockCardSlot.present = False
    try:
        assert await run(flows.RestorePassphraseFlow(), False) is False
    finally:
        MockCardSlot.present = True
    assert events == [page('InsertMicroSDPage')], events
    assert (stash.get_passphrase(), common.settings.get('xfp')) == wallet


async def run_tests():
    hidden_label = xfp2str(HIDDEN_XFP)
    loaded = page('SuccessPage', 'Passphrase loaded.\n\nFingerprint: ' + hidden_label)

    # Save: offered once the fingerprint is confirmed.
    assert await run(flows.ApplyPassphraseFlow(), True, 'hidden', True, True, True) is True
    assert events[:3] == [page('InfoPage', EXPLAINER), page('TextInputPage', 'Enter Passphrase'),
                          page('QuestionPage', 'Passphrase applied.\n\nFingerprint correct?\n\n' + hidden_label)]
    assert events[3:] == [page('LongQuestionPage', SAVE_QUESTION),
                          page('SuccessPage', 'Passphrase saved to microSD.'), ('review', HIDDEN_XFP),
                          ('update cards',)], events
    assert saved() == [(HIDDEN_XFP, b'hidden')]
    with open(PATH, 'rb') as fd:
        assert b'hidden' not in fd.read()
    # Saving wiped its own copy, not the applied passphrase.
    assert stash.get_passphrase() == 'hidden'

    # Without a card: say so, and the passphrase stays applied without saving.
    MockCardSlot.present = False
    try:
        assert await run(flows.ApplyPassphraseFlow(), True, 'skipped', True, True, False) is True
    finally:
        MockCardSlot.present = True
    assert events[4:] == [page('InsertMicroSDPage'), ('review', common.settings.get('xfp')), ('update cards',)], events
    assert stash.get_passphrase() == 'skipped'
    assert saved() == [(HIDDEN_XFP, b'hidden')]

    # Load: the fingerprint matches the saved one.
    assert await run(flows.RestorePassphraseFlow(), 0, 0, True) is True
    assert events == [page('ChooserPage', 'Saved Passphrases', [hidden_label]),
                      page('ChooserPage', None, ['Load', 'Delete']), loaded, ('review', HIDDEN_XFP),
                      ('update cards',)], events
    assert stash.get_passphrase() == 'hidden'
    assert common.settings.get('xfp') == HIDDEN_XFP
    # Loaded again while it's active, it has been asked already.
    assert await run(flows.RestorePassphraseFlow(), 0, 0, True) is True
    assert events[2:] == [loaded, ('update cards',)], events
    await cancel_load()

    # Refused: a passphrase saved with another fingerprint is cleared, and the page says
    # whether that worked.
    saved_passphrases.save(BASE_XFP + 1, 'mismatch')
    mismatch_label = xfp2str(BASE_XFP + 1)
    mismatch = "The wallet fingerprint doesn't match the saved fingerprint ({}).\n\n".format(mismatch_label)
    failing_clear.append(True)
    try:
        assert await run(flows.RestorePassphraseFlow(), 0, 0, True) is True
    finally:
        failing_clear.clear()
    not_cleared = 'Fingerprint mismatch.\nExpected: {}\n\nRestart Passport to clear the passphrase.'.format(
        mismatch_label)
    assert events[2:] == [page('ErrorPage', not_cleared), ('review', common.settings.get('xfp')),
                          ('update cards',)], events
    assert stash.get_passphrase() == 'mismatch'

    assert await run(flows.RestorePassphraseFlow(), 0, 0, True) is True
    assert events[0] == page('ChooserPage', 'Saved Passphrases', [mismatch_label, hidden_label]), events
    assert events[2:] == [page('ErrorPage', mismatch + 'No passphrase is active.'), ('update cards',)], events
    assert stash.get_passphrase() == ''
    assert common.settings.get('xfp') == BASE_XFP
    await cancel_load()

    # Delete one, then back out of the list.
    assert await run(flows.RestorePassphraseFlow(), 0, 1, True, None) is False
    question = 'Delete the saved passphrase for wallet {} from this microSD card?\n\nThis cannot be undone.'.format(
        mismatch_label)
    assert events[2:] == [page('QuestionPage', question),
                          page('ChooserPage', 'Saved Passphrases', [hidden_label])], events
    assert saved() == [(HIDDEN_XFP, b'hidden')]

    # Another card can't open the file. Loading or saving there leaves it untouched, also
    # when that card goes in while Passport asks for one.
    contents = on_card()
    real_card = pyb.SDCard

    def insert_other_card():
        pyb.SDCard = OtherCard
        MockCardSlot.present = True
        return True

    try:
        pyb.SDCard = OtherCard
        assert await run(flows.RestorePassphraseFlow(), True) is False
        assert events == [page('ErrorPage', saved_passphrases.CANT_OPEN)], events

        pyb.SDCard = real_card
        MockCardSlot.present = False
        assert await run(flows.ApplyPassphraseFlow(passphrase='hidden'), True, True, insert_other_card, True) is True
        assert events[1:] == [page('LongQuestionPage', SAVE_QUESTION), page('InsertMicroSDPage'),
                              page('ErrorPage', saved_passphrases.CANT_OPEN), ('review', HIDDEN_XFP),
                              ('update cards',)], events
    finally:
        pyb.SDCard = real_card
        MockCardSlot.present = True
    assert on_card() == contents and contents[1] is None

    # Deleting the last passphrase removes the file.
    assert await run(flows.RestorePassphraseFlow(), 0, 1, True) is True
    assert on_card() == [None, None]
    assert await run(flows.RestorePassphraseFlow(), True) is False
    assert events == [page('ErrorPage', 'No passphrases are saved on this microSD card.')], events

    return_value.write(b'OK')


replacements = [
    (common, 'pa', Seed()),
    (common, 'settings', ExtSettings(slots=[], slot_size=8192)),
    (common, 'ui', MockUI()),
    (common, 'noise', Noise()),
    (utils, 'spinner_task', mock_spinner_task),
    (utils, 'start_task', lambda task: None),
    (flows, 'review_registrations', mock_review),
    (flows.Flow, 'wait_to_die', no_wait),
    (flow_module, 'handle_fatal_error', reraise),
    (files, 'CardSlot', MockCardSlot),
] + [(pages, name, type(name, (MockPage,), {}))
     for name in ('InfoPage', 'TextInputPage', 'QuestionPage', 'LongQuestionPage', 'SuccessPage',
                  'ErrorPage', 'ChooserPage', 'InsertMicroSDPage')]
originals = [(module, name, getattr(module, name)) for module, name, _ in replacements]
try:
    for module, name, replacement in replacements:
        setattr(module, name, replacement)
    try:
        uos.mkdir(ROOT)
    except OSError:
        pass
    asyncio.run(run_tests())
finally:
    for module, name, original in originals:
        setattr(module, name, original)
    for name in (PATH, PATH + '.tmp'):
        try:
            uos.remove(name)
        except OSError:
            pass
    uos.rmdir(ROOT)
