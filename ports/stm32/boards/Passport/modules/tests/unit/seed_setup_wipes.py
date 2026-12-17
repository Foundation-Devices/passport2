# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Creating or importing a seed leaves no copy of it in memory once it's saved: not the
# noise and digest a new seed comes from, the mnemonic its words are joined into, the
# entropy decoded from them, nor the secret given to the secure element. A temporary
# seed's secret is the copy the settings keep, so it stays, and the seed still shows its
# words and signs. The words themselves are never wiped: one can be a string the
# firmware shares.

import common
import stash
import sys
import trezorcrypto
import uasyncio as asyncio

import flows.new_seed_flow as new_seed_module
import flows.restore_seed_flow as restore_module
from flows import NewSeedFlow, RestoreSeedFlow
from foundation import secp256k1
from predictive_utils import get_last_word
from stash import SecretStash
from tasks import get_seed_words_task, new_seed_task, save_seed_task

# The tasks package names this function after its module, so look the module up.
new_seed_task_module = sys.modules['tasks.new_seed_task']

# A BIP39 test vector. It is public, so funds sent to it get taken.
WORDS_12 = 'legal winner thank year wave sausage worth useful legal winner thank yellow'
ENTROPY_12 = b'\x7f' * 16
INVALID_12 = ['abandon'] * 12

# m/84'/0'/0'/0/0 of the test vector, derived without the code under test.
PATH = "m/84'/0'/0'/0/0"
DIGEST = bytes(range(32))
_node = trezorcrypto.bip32.from_seed(trezorcrypto.bip39.seed(WORDS_12, ''), 'secp256k1')
for _element in (0x80000054, 0x80000000, 0x80000000, 0, 0):
    _node.derive(_element)
SIGNATURE = secp256k1.sign_ecdsa(DIGEST, _node.private_key())

wiped = []
real_blank_object = stash.blank_object
real_sensitive_values = stash.SensitiveValues


def recording_blank_object(item):
    # Keeps each wiped buffer and what it read just before.
    if isinstance(item, str):
        wiped.append((item, bytes(bytearray(item.encode()))))
    elif isinstance(item, (bytes, bytearray)):
        wiped.append((item, bytes(bytearray(item))))
    real_blank_object(item)


def cleared(item):
    # Bytes and str keep the hash they were made with, which wiping in place leaves stale,
    # so == against zeros would mislead.
    if isinstance(item, str):
        return len(item) > 0 and all(ord(c) == 0 for c in item)
    return len(item) > 0 and not any(item)


def times_wiped(value):
    return len([item for item, before in wiped if before == value and cleared(item)])


def lengths_wiped(length):
    return len([item for item, before in wiped if len(before) == length and cleared(item)])


class Noise:
    ALL = 0

    def __init__(self):
        self.buffers = []

    def random_bytes(self, buf, _source):
        self.buffers.append(buf)
        for i in range(len(buf)):
            buf[i] = i + 1


class Hash:
    def __init__(self, data):
        self.hash = trezorcrypto.sha256(data)

    def digest(self):
        digest = self.hash.digest()
        Crypto.digests.append(digest)
        return digest


class Crypto:
    # trezorcrypto as new_seed_task uses it, keeping each digest it hands out.
    digests = []
    sha256 = Hash


class Pa:
    def __init__(self, fail=False):
        self.fail = fail
        self.secrets = []

    def change(self, new_secret=None):
        self.secrets.append(new_secret)
        if self.fail:
            raise RuntimeError('secure element')

    async def new_main_secret(self, secret, chain=None):
        self.secrets.append(secret)

    def reset(self):
        pass

    def login(self):
        return True


class Settings:
    def __init__(self, temporary_mode=False):
        self.temporary_mode = temporary_mode
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value

    set_volatile = set

    def save(self):
        pass

    def exit_temporary_mode(self):
        self.temporary_mode = False


class Session:
    # Stands in for stash.SensitiveValues, which would read the secret back.
    fail = False

    def __enter__(self):
        if Session.fail:
            raise ValueError('no secrets yet')
        return self

    def __exit__(self, *args):
        return False

    def capture_xpub(self, save=False):
        pass


class Page:
    def __init__(self, *args, **kwargs):
        pass

    async def show(self):
        return True


async def report(task, *args):
    # Runs a task as spinner_task does, and returns what it reported.
    reported = []

    async def on_done(*values):
        reported.append(values)

    await task(on_done, *args)
    assert len(reported) == 1
    return reported[0]


def spinner(result, calls):
    # Stands in for spinner_task: keeps the buffer the task was given, and what it held then.
    async def spinner_task(text, task, args=()):
        calls.append((args[0], bytes(bytearray(args[0]))))
        return result
    return spinner_task


async def check_new_seed_task():
    # The seed is cut from a digest of the noise. Both are wiped, and the seed is handed
    # on whole.
    noise = Noise()
    common.noise = noise
    new_seed_task_module.trezorcrypto = Crypto
    digest = trezorcrypto.sha256(bytes(range(1, 33))).digest()
    for num_words, length in ((12, 16), (24, 32)):
        seed, error = await report(new_seed_task, num_words)
        assert error is None and seed == digest[:length], num_words
        assert cleared(noise.buffers[-1]) and cleared(Crypto.digests[-1]), num_words


async def check_new_seed_flow():
    # The flow wipes the new seed once the save is done, whether or not it worked.
    seed = bytes(range(1, 17))
    for result, next_state in (((None,), 'do_backup'), ((False,), 'show_error')):
        calls = []
        new_seed_module.spinner_task = spinner(result, calls)
        flow = NewSeedFlow()
        flow.seed = bytes(bytearray(seed))
        await flow.save_seed()
        given, held = calls[0]
        assert held == seed and cleared(given) and flow.seed is None, result
        assert flow.state.__name__ == next_state, result


async def check_save_seed():
    # Nothing keeps the secret once the secure element has it, so it is wiped, also when
    # saving fails.
    stash.SensitiveValues = Session
    try:
        for fail in (False, True):
            common.pa = pa = Pa(fail)
            common.settings = Settings()
            assert await report(save_seed_task, ENTROPY_12) == ((False,) if fail else (None,))
            assert len(pa.secrets[0]) == 72 and cleared(pa.secrets[0]), fail
    finally:
        stash.SensitiveValues = real_sensitive_values


async def check_save_temporary_seed():
    # A temporary seed's secret is the one the settings keep, so it stays, even when a
    # later step fails.
    stash.SensitiveValues = Session
    try:
        for fail in (False, True):
            Session.fail = fail
            common.pa = Pa()
            common.settings = settings = Settings(temporary_mode=True)
            assert await report(save_seed_task, ENTROPY_12) == ((False,) if fail else (None,))
            assert settings.get('temporary_seed') == SecretStash.encode(seed_bits=ENTROPY_12), fail
    finally:
        stash.SensitiveValues = real_sensitive_values
        Session.fail = False


async def check_restore_seed():
    # The words are joined into a mnemonic and decoded to the entropy that is saved. Both,
    # and the buffer the entropy is decoded into, are wiped once the save is done,
    # whether or not it worked.
    restore_module.settings = Settings()
    for result, saved in (((None,), True), ((False,), False)):
        del wiped[:]
        calls = []
        restore_module.spinner_task = spinner(result, calls)
        flow = RestoreSeedFlow(autobackup=False)
        flow.seed_words = WORDS_12.split()
        await flow.validate_seed_words()
        assert flow.state.__name__ == 'valid_seed'
        await flow.valid_seed()
        assert flow.result is saved
        given, held = calls[0]
        assert held == ENTROPY_12 and cleared(given), result
        assert flow.mnemonic is None and times_wiped(WORDS_12.encode()) == 1, result
        assert lengths_wiped(33) == 1, result


async def check_invalid_mnemonic():
    # A mnemonic that fails its checksum is wiped too. Retry joins the words again.
    del wiped[:]
    flow = RestoreSeedFlow(autobackup=False)
    flow.seed_words = list(INVALID_12)
    await flow.validate_seed_words()
    assert flow.state.__name__ == 'invalid_seed'
    assert flow.mnemonic is None and times_wiped(' '.join(INVALID_12).encode()) == 1
    assert flow.seed_words == INVALID_12


async def check_temporary_seed():
    # A temporary seed imported by its words still shows its words and signs afterwards,
    # so its secret wasn't wiped.
    common.settings = settings = Settings(temporary_mode=True)
    restore_module.settings = settings
    restore_module.spinner_task = lambda text, task, args=(): report(task, *args)
    flow = RestoreSeedFlow(autobackup=False, temporary=True)
    flow.seed_words = WORDS_12.split()
    await flow.validate_seed_words()
    await flow.valid_seed()
    assert flow.result is True and settings.temporary_mode

    assert await report(get_seed_words_task) == (WORDS_12.split(), None)
    with stash.SensitiveValues() as sv:
        assert secp256k1.sign_ecdsa(DIGEST, sv.derive_path(PATH).private_key()) == SIGNATURE


async def check_seed_words():
    # Showing a seed's words: the session joins them to derive the root key, and the task
    # joins them to split them. Both mnemonics are wiped.
    common.settings = settings = Settings(temporary_mode=True)
    settings.set('temporary_seed', SecretStash.encode(seed_bits=ENTROPY_12))
    del wiped[:]
    assert await report(get_seed_words_task) == (WORDS_12.split(), None)
    assert times_wiped(WORDS_12.encode()) == 2


async def check_final_word():
    # The words joined with a guess at the final word, the entropy decoded from them, and
    # the mnemonic the final word is split from are wiped once the word is found.
    common.noise = Noise()
    del wiped[:]
    words = WORDS_12.split()[:11]
    final_word = get_last_word(words)
    assert trezorcrypto.bip39.check(' '.join(words + [final_word]))
    prefix = ' '.join(words).encode()
    assert len([item for item, before in wiped if before[:len(prefix)] == prefix and cleared(item)]) == 2
    assert lengths_wiped(16) == 1


CHECKS = (check_new_seed_task, check_new_seed_flow, check_save_seed, check_save_temporary_seed,
          check_restore_seed, check_invalid_mnemonic, check_temporary_seed, check_seed_words,
          check_final_word)

originals = (common.noise, common.pa, common.settings, new_seed_task_module.trezorcrypto,
             new_seed_module.spinner_task, restore_module.spinner_task, restore_module.SuccessPage,
             restore_module.ErrorPage, restore_module.settings)
stash.blank_object = recording_blank_object
restore_module.SuccessPage = restore_module.ErrorPage = Page
try:
    for check in CHECKS:
        asyncio.run(check())

    # No word was wiped: split from the vector again, the words read as before.
    assert ' '.join(WORDS_12.split()) == WORDS_12
finally:
    stash.blank_object = real_blank_object
    (common.noise, common.pa, common.settings, new_seed_task_module.trezorcrypto,
     new_seed_module.spinner_task, restore_module.spinner_task, restore_module.SuccessPage,
     restore_module.ErrorPage, restore_module.settings) = originals

return_value.write(b'OK')
