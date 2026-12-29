# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Importing a seed by its words warns about repeat words only once the words make a
# valid seed. A seed with a wrong word goes straight to the invalid seed page, since
# accepting a risk for a seed that can't be saved means nothing. Cancel on the warning
# restarts word entry from the first word, and saves nothing. A scanned SeedQR gets the
# same warning, and goes back to the scanner instead.

import uasyncio as asyncio
from trezorcrypto import bip39

import flows.restore_seed_flow as restore_module
from data_codecs.qr_type import QRType
from flows import RestoreSeedFlow
from utils import InputMode

# BIP39 test vectors. They are public, so funds sent to them get taken.
REPEATS = ['abandon'] * 11 + ['about']
NO_REPEATS = 'jelly better achieve collect unaware mountain thought cargo oxygen act hood bridge'.split()
INVALID_REPEATS = ['abandon'] * 12

shown = []
answers = {}
saved = []


class Page:
    # Records what was shown, and answers with the next scripted result for its type.
    def __init__(self, text=None, start_index=None, **kwargs):
        self.text = text
        self.start_index = start_index

    async def show(self):
        name = type(self).__name__
        shown.append((name, self.start_index if name == 'PredictiveTextInputPage' else self.text))
        if not answers.get(name):
            raise AssertionError('unexpected {} after {}'.format(name, shown))
        return answers[name].pop(0)

    run = show


class ErrorPage(Page):
    pass


class PredictiveTextInputPage(Page):
    pass


class QuestionPage(Page):
    pass


class SuccessPage(Page):
    pass


class RandomFinalWordFlow(Page):
    pass


class Settings:
    temporary_mode = False

    def exit_temporary_mode(self):
        pass


async def spinner_task(text, task, args=()):
    saved.append(bytes(bytearray(args[0])))
    return (None,)


def typed(words, last_word=False):
    # What word entry returns: the words, their prefixes, whether to generate the last
    # word, and the keypad mode.
    return (words, [], last_word, InputMode.NUMERIC)


def is_warning(entry):
    return entry[0] == 'ErrorPage' and 'repeat words' in entry[1]


def is_invalid(entry):
    return entry[0] == 'ErrorPage' and 'is invalid' in entry[1]


async def run(seed_format, words=None, **scripted):
    # Runs the flow from word entry, or from a scanned SeedQR's words, to its result.
    del shown[:]
    del saved[:]
    answers.clear()
    answers.update(scripted)
    flow = RestoreSeedFlow(autobackup=False)
    flow.seed_format = seed_format
    if words is None:
        flow.seed_length = seed_format
        flow.validate_text = 'Seed phrase'
        flow.state = flow.enter_seed_words
    else:
        async def scan_qr():
            shown.append(('ScanQR', None))
            flow.set_result(None)

        flow.validate_text = 'SeedQR'
        flow.seed_words = list(words)
        flow.prev_states = [scan_qr]
        flow.state = flow.validate_seed_words
    for _ in range(20):
        if flow.done:
            break
        await flow.state()
    assert flow.done and flow.mnemonic is None
    assert not any(answers.values()), answers
    return flow.result


async def check_invalid_seed():
    # Typed words that fail the checksum: the invalid seed page, then Cancel.
    entered = typed(list(INVALID_REPEATS))
    assert await run(12, PredictiveTextInputPage=[entered], ErrorPage=[None],
                     QuestionPage=[True]) is False
    assert not any(is_warning(entry) for entry in shown), shown
    assert is_invalid(shown[1]) and saved == []


async def check_valid_seed_with_repeats():
    # The warning shows before the save, and Continue saves the seed.
    entered = typed(list(REPEATS))
    assert await run(12, PredictiveTextInputPage=[entered], ErrorPage=[True],
                     SuccessPage=[True]) is True
    assert [entry[0] for entry in shown] == ['PredictiveTextInputPage', 'ErrorPage', 'SuccessPage']
    assert is_warning(shown[1]) and saved == [bytes(16)]


async def check_final_word():
    # A generated final word completes a valid seed, so its repeats still warn.
    entered = typed(REPEATS[:11], last_word=True)
    assert await run(12, PredictiveTextInputPage=[entered], RandomFinalWordFlow=['about'],
                     ErrorPage=[True], SuccessPage=[True]) is True
    assert is_warning(shown[2]) and saved == [bytes(16)]


async def check_cancel_warning():
    # Cancel on the warning restarts word entry at the first word, also when entry had
    # moved on to the last word.
    entered = [typed(REPEATS[:11], last_word=True), typed(list(REPEATS)), typed(None)]
    assert await run(12, PredictiveTextInputPage=entered, RandomFinalWordFlow=[None],
                     ErrorPage=[False], QuestionPage=[True]) is False
    assert [entry[1] for entry in shown if entry[0] == 'PredictiveTextInputPage'] == [0, 11, 0]
    assert is_warning(shown[3]) and saved == []


async def check_valid_seed_without_repeats():
    entered = typed(list(NO_REPEATS))
    assert await run(12, PredictiveTextInputPage=[entered], SuccessPage=[True]) is True
    assert [entry[0] for entry in shown] == ['PredictiveTextInputPage', 'SuccessPage']
    assert bip39.from_data(saved[0]) == ' '.join(NO_REPEATS)


async def check_seed_qr():
    for seed_format in (QRType.SEED_QR, QRType.COMPACT_SEED_QR):
        # Continue saves the scanned seed.
        assert await run(seed_format, REPEATS, ErrorPage=[True], SuccessPage=[True]) is True
        assert [entry[0] for entry in shown] == ['ErrorPage', 'SuccessPage']
        assert is_warning(shown[0]) and saved == [bytes(16)]

        # Cancel goes back to the scanner, not to word entry.
        assert await run(seed_format, REPEATS, ErrorPage=[False]) is None
        assert [entry[0] for entry in shown] == ['ErrorPage', 'ScanQR']
        assert is_warning(shown[0]) and saved == []

        # So does Retry after an invalid seed.
        assert await run(seed_format, INVALID_REPEATS, ErrorPage=[True]) is None
        assert [entry[0] for entry in shown] == ['ErrorPage', 'ScanQR']
        assert is_invalid(shown[0]) and saved == []

        assert await run(seed_format, NO_REPEATS, SuccessPage=[True]) is True
        assert [entry[0] for entry in shown] == ['SuccessPage']


NAMES = ('ErrorPage', 'PredictiveTextInputPage', 'QuestionPage', 'SuccessPage',
         'RandomFinalWordFlow', 'spinner_task', 'settings')
originals = [getattr(restore_module, name) for name in NAMES]
for name, stub in zip(NAMES, (ErrorPage, PredictiveTextInputPage, QuestionPage, SuccessPage,
                              RandomFinalWordFlow, spinner_task, Settings())):
    setattr(restore_module, name, stub)
try:
    for check in (check_invalid_seed, check_valid_seed_with_repeats, check_final_word,
                  check_cancel_warning, check_valid_seed_without_repeats, check_seed_qr):
        asyncio.run(check())
finally:
    for name, original in zip(NAMES, originals):
        setattr(restore_module, name, original)

return_value.write(b'OK')
