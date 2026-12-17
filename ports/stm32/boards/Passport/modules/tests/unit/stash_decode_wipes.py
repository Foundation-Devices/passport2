# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Decoding a word seed makes a mnemonic and a master seed on the way to its root key,
# and returns neither, so it wipes both, also when a later step fails. It returns the
# seed bits only with the root, so a failed decode wipes them too, and a master secret
# the same way. A session whose decode fails wipes the secret it fetched from the secure
# element, but never one it doesn't own.

import common
import stash
import trezorcrypto
from stash import SecretStash

# A BIP39 test vector. It is public, so funds sent to it get taken.
WORDS_12 = 'legal winner thank year wave sausage worth useful legal winner thank yellow'
ENTROPY_12 = b'\x7f' * 16
MASTER = bytes(range(1, 33))
STEPS = ('from_data', 'seed', 'from_seed')


class Failed(Exception):
    pass


class Steps:
    # The buffer each step was given: the seed bits, the mnemonic, then the master seed.
    given = {}
    fail_at = None


def step(name, real, *args):
    Steps.given[name] = args[0]
    if name == Steps.fail_at:
        raise Failed(name)
    return real(*args)


class Bip39:
    @staticmethod
    def from_data(data):
        return step('from_data', trezorcrypto.bip39.from_data, data)

    @staticmethod
    def seed(mnemonic, passphrase, progress):
        return step('seed', trezorcrypto.bip39.seed, mnemonic, passphrase, progress)


class Bip32:
    HDNode = trezorcrypto.bip32.HDNode

    @staticmethod
    def from_seed(seed, curve):
        return step('from_seed', trezorcrypto.bip32.from_seed, seed, curve)


class Crypto:
    # trezorcrypto as stash uses it, failing at the step asked for.
    bip39 = Bip39
    bip32 = Bip32


def decode(secret, fail_at=None):
    Steps.given = {}
    Steps.fail_at = fail_at
    try:
        return SecretStash.decode(secret)
    except Failed:
        return None


class Pa:
    # Stands in for the secure element, keeping each secret it hands out.
    def __init__(self):
        self.fetched = []

    def is_secret_blank(self):
        return False

    def fetch(self):
        self.fetched.append(bytearray(words_secret))
        return self.fetched[-1]


class Settings:
    def __init__(self, temporary_seed=None):
        self.temporary_mode = temporary_seed is not None
        self.values = {'temporary_seed': temporary_seed}

    def get(self, key, default=None):
        return self.values.get(key, default)


def session(fail_at=None, secret=None):
    # Opens a SensitiveValues session, and returns its root key's fingerprint.
    Steps.given = {}
    Steps.fail_at = fail_at
    try:
        with stash.SensitiveValues(secret=secret) as sv:
            xfp = sv.node.my_fingerprint()
    except Failed:
        return None
    return xfp


def cleared(item):
    # A str keeps the hash it was made with, which wiping in place leaves stale, so ==
    # against zeros would mislead.
    if isinstance(item, str):
        return len(item) > 0 and all(ord(c) == 0 for c in item)
    return len(item) > 0 and not any(item)


def fingerprint(seed):
    return trezorcrypto.bip32.from_seed(seed, 'secp256k1').my_fingerprint()


WORDS_XFP = fingerprint(trezorcrypto.bip39.seed(WORDS_12, ''))
MASTER_XFP = fingerprint(MASTER)
words_secret = SecretStash.encode(seed_bits=ENTROPY_12)
master_secret = SecretStash.encode(master_secret=MASTER)
secrets = (bytes(words_secret), bytes(master_secret))

originals = (common.pa, common.settings)
real_trezorcrypto = stash.trezorcrypto
stash.trezorcrypto = Crypto
try:
    # Each step fails in turn: everything made before it is wiped.
    for fail_at in STEPS:
        assert decode(words_secret, fail_at) is None, fail_at
        made = STEPS[:STEPS.index(fail_at) + 1]
        assert sorted(Steps.given) == sorted(made), fail_at
        for name in made:
            assert cleared(Steps.given[name]), (fail_at, name)

    # Nothing is wiped before its last use: the root is right. Only the seed bits stay.
    mode, raw, node = decode(words_secret)
    assert mode == 'words' and node.my_fingerprint() == WORDS_XFP
    assert raw is Steps.given['from_data'] and raw == ENTROPY_12
    assert cleared(Steps.given['seed']) and cleared(Steps.given['from_seed'])

    assert decode(master_secret, 'from_seed') is None
    assert cleared(Steps.given['from_seed'])

    mode, raw, node = decode(master_secret)
    assert mode == 'master' and node.my_fingerprint() == MASTER_XFP
    assert raw is Steps.given['from_seed'] and raw == MASTER

    # The secrets belong to the caller, so they are left as they were.
    assert (bytes(words_secret), bytes(master_secret)) == secrets

    # A session wipes the secret it fetched, also when decoding it fails.
    common.pa = pa = Pa()
    common.settings = Settings()
    assert session('seed') is None and cleared(pa.fetched[-1])
    assert session() == WORDS_XFP and cleared(pa.fetched[-1])

    # The settings own a temporary seed's secret, and a caller the one it passes in, so a
    # failed session leaves both as they were.
    temporary_seed = bytearray(words_secret)
    common.settings = Settings(temporary_seed)
    assert session('seed') is None and temporary_seed == words_secret
    passed_in = bytearray(words_secret)
    assert session('seed', passed_in) is None and passed_in == words_secret
    assert len(pa.fetched) == 2
finally:
    stash.trezorcrypto = real_trezorcrypto
    common.pa, common.settings = originals

return_value.write(b'OK')
