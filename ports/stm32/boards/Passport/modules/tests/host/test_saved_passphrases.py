# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: a passphrase saved to microSD opens only with the same seed in the same
card, never from a changed or partial file, and never sits on the card in plain text."""

import errno
import hashlib
import hmac as std_hmac
import io
import os
import re
import sys
import types
from pathlib import Path

import pytest


MODULES = Path(__file__).resolve().parents[2]
if str(MODULES) not in sys.path:
    sys.path.insert(0, str(MODULES))

# Seeds as SecretStash encodes 12 words.
SEED = bytes([0x80]) + bytes(range(1, 17)) + bytes(55)
OTHER_SEED = bytes([0x80]) + bytes(range(17, 33)) + bytes(55)
CARD = bytes(range(16))
OTHER_CARD = bytes(range(1, 17))
XFP, OTHER_XFP = 0x0A1B2C3D, 0x11223344
MAX_PASSPHRASE_LENGTH = int(re.search(r'^MAX_PASSPHRASE_LENGTH = (\d+)$',
                                      (MODULES / 'constants.py').read_text(), re.M).group(1))


class Aes:
    """A keystream stand-in for trezorcrypto's AES-CTR, which the host doesn't have. The
    simulator test runs the real one."""
    CTR = 4

    def __init__(self, mode, key, iv):
        assert mode == self.CTR and len(bytes(key)) == 32 and len(iv) == 16
        self.key, self.iv = bytes(key), bytes(iv)

    def encrypt(self, data):
        stream = b''.join(hashlib.sha256(self.key + self.iv + i.to_bytes(4, 'big')).digest()
                          for i in range(len(data) // 32 + 1))
        return bytes(a ^ b for a, b in zip(data, stream))

    decrypt = encrypt


class Hmac:
    SHA256, SHA512 = 0, 1

    def __init__(self, hashtype, key, message):
        digest = (hashlib.sha256, hashlib.sha512)[hashtype]
        self.value = std_hmac.new(bytes(key), bytes(message), digest).digest()

    def digest(self):
        return self.value


class Noise:
    ALL = 15

    def __init__(self):
        self.calls = []

    def random_bytes(self, buf, source):
        self.calls.append(source)
        buf[:] = os.urandom(len(buf))


class Card:
    present = True
    cid = CARD
    root = None


class CardMissingError(RuntimeError):
    pass


class CardSlot:
    def __enter__(self):
        if not Card.present:
            raise CardMissingError
        return self

    def __exit__(self, *args):
        return False

    @staticmethod
    def get_sd_root():
        return Card.root


class SecureElement:
    def __init__(self):
        self.secret = SEED
        self.fetched = []

    def fetch(self):
        secret = bytearray(self.secret)
        self.fetched.append(secret)
        return secret


class Settings:
    def __init__(self):
        self.temporary_mode = False
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)


class PowerCut(BaseException):
    pass


class Writer:
    def __init__(self, fd, write):
        self.fd, self.write = fd, write

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.fd.close()


class FlakyCard:
    """The card's file system, losing power before step cut_at. As on FAT, renaming over a
    file removes it first."""

    def __init__(self):
        self.steps, self.cut_at = 0, None

    def step(self):
        if self.steps == self.cut_at:
            raise PowerCut
        self.steps += 1

    def remove(self, path):
        self.step()
        os.remove(path)

    def rename(self, src, dst):
        if os.path.exists(dst):
            self.remove(dst)
        self.step()
        os.rename(src, dst)

    def open(self, path, mode='r'):
        fd = open(path, mode)
        if 'w' not in mode:
            return fd
        try:
            self.step()
        except PowerCut:
            fd.close()
            raise

        def write(data):
            fd.write(data[:len(data) // 2])
            self.step()
            return fd.write(data[len(data) // 2:]) + len(data) // 2
        return Writer(fd, write)


@pytest.fixture
def env(monkeypatch, tmp_path):
    wiped = []

    def blank_object(item):
        wiped.append(item)
        if isinstance(item, bytearray):
            item[:] = bytes(len(item))

    def module(name, **attrs):
        mod = types.ModuleType(name)
        mod.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, mod)
        return mod

    se, settings, noise = SecureElement(), Settings(), Noise()
    module('common', pa=se, settings=settings, noise=noise)
    module('constants', MAX_PASSPHRASE_LENGTH=MAX_PASSPHRASE_LENGTH)
    module('stash', blank_object=blank_object)
    module('trezorcrypto', aes=Aes, hmac=Hmac)
    module('uerrno', EIO=errno.EIO, ENOENT=errno.ENOENT)
    module('files', CardSlot=CardSlot, CardMissingError=CardMissingError)
    module('pyb', SDCard=lambda: types.SimpleNamespace(cid=lambda: Card.cid))
    monkeypatch.delitem(sys.modules, 'saved_passphrases', raising=False)
    monkeypatch.setattr(Card, 'present', True)
    monkeypatch.setattr(Card, 'cid', CARD)
    monkeypatch.setattr(Card, 'root', str(tmp_path))

    import saved_passphrases
    # FAT renames over an existing file, as os.replace does; Windows' os.rename doesn't.
    saved_passphrases.os = types.SimpleNamespace(remove=os.remove, rename=os.replace)
    return types.SimpleNamespace(sp=saved_passphrases, se=se, settings=settings, noise=noise, wiped=wiped,
                                 path=tmp_path / saved_passphrases.FILE_NAME, temp=tmp_path / '.passphrases.tmp')


def loaded(env):
    return [(xfp, bytes(passphrase)) for xfp, passphrase in env.sp.load()]


def snapshot(env):
    return {path: path.read_bytes() if path.exists() else None for path in (env.path, env.temp)}


def put_back(files):
    for path, data in files.items():
        if data is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(data)


def test_round_trip_newest_first(env):
    assert env.sp.load() == []
    assert env.sp.save(XFP, 'first') is True
    assert env.sp.save(OTHER_XFP, 'second passphrase') is True
    assert loaded(env) == [(OTHER_XFP, b'second passphrase'), (XFP, b'first')]

    # Saving one again moves it first, without a second copy.
    assert env.sp.save(XFP, 'first') is True
    assert loaded(env) == [(XFP, b'first'), (OTHER_XFP, b'second passphrase')]

    # A hidden file, so no microSD file picker lists it.
    assert env.sp.FILE_NAME.startswith('.')
    assert not env.temp.exists()


def test_no_passphrase_or_fingerprint_in_plain_text(env):
    env.sp.save(XFP, 'correct horse battery staple')
    data = env.path.read_bytes()
    assert b'correct horse' not in data
    assert XFP.to_bytes(4, 'big') not in data and XFP.to_bytes(4, 'little') not in data


def test_another_card_or_seed_cant_open_it(env):
    env.sp.save(XFP, 'hidden')

    Card.cid = OTHER_CARD
    with pytest.raises(ValueError):
        env.sp.load()

    Card.cid = CARD
    env.se.secret = OTHER_SEED
    with pytest.raises(ValueError):
        env.sp.load()

    env.se.secret = SEED
    assert loaded(env) == [(XFP, b'hidden')]


def test_temporary_seed_keys_its_own_file(env):
    env.settings.temporary_mode = True
    env.settings.values['temporary_seed'] = bytearray(OTHER_SEED)
    env.sp.save(XFP, 'hidden')
    assert loaded(env) == [(XFP, b'hidden')]
    assert env.se.fetched == []

    env.settings.temporary_mode = False
    with pytest.raises(ValueError):
        env.sp.load()

    # The same seed opens it, loaded as a temporary seed or stored.
    env.se.secret = OTHER_SEED
    assert loaded(env) == [(XFP, b'hidden')]


def test_any_changed_byte_is_refused(env):
    env.sp.save(XFP, 'hidden')
    data = env.path.read_bytes()
    for i in range(len(data)):
        changed = bytearray(data)
        changed[i] ^= 0x01
        env.path.write_bytes(changed)
        with pytest.raises(ValueError):
            env.sp.load()


def test_a_cut_or_padded_file_is_refused(env):
    env.sp.save(XFP, 'first')
    env.sp.save(OTHER_XFP, 'second')
    data = env.path.read_bytes()
    for size in range(len(data)):
        env.path.write_bytes(data[:size])
        with pytest.raises(ValueError):
            env.sp.load()
    env.path.write_bytes(data + b'\x00')
    with pytest.raises(ValueError):
        env.sp.load()


def test_fresh_nonce_from_the_noise_source_on_every_save(env):
    env.sp.save(XFP, 'hidden')
    first = env.path.read_bytes()
    env.sp.save(XFP, 'hidden')
    second = env.path.read_bytes()

    assert env.noise.calls == [Noise.ALL, Noise.ALL]
    assert first[1:17] != second[1:17]
    assert first[17:-32] != second[17:-32]
    assert loaded(env) == [(XFP, b'hidden')]


def test_entry_cap(env):
    for i in range(env.sp.MAX_ENTRIES):
        assert env.sp.save(i, 'passphrase {}'.format(i)) is True
    full = env.path.read_bytes()

    assert env.sp.save(XFP, 'one too many') is False
    assert env.path.read_bytes() == full

    # One already saved can still move first.
    assert env.sp.save(0, 'passphrase 0') is True
    assert len(loaded(env)) == env.sp.MAX_ENTRIES

    with pytest.raises(ValueError):
        env.sp.encode([(i, b'x') for i in range(env.sp.MAX_ENTRIES + 1)], bytes(64), bytes(16))

    # As many of the longest passphrases fit.
    env.path.unlink()
    for i in range(env.sp.MAX_ENTRIES):
        assert env.sp.save(i, 'x' * (MAX_PASSPHRASE_LENGTH - 1) + str(i)) is True
    assert len(loaded(env)) == env.sp.MAX_ENTRIES


def test_reading_asks_only_for_the_files_size(env, monkeypatch):
    # MicroPython takes all it's asked for in one piece.
    env.sp.save(XFP, 'first')
    asked = []

    class File(io.FileIO):
        def read(self, count=-1):
            asked.append(count)
            return super().read(count)

    monkeypatch.setattr(env.sp, 'open', File, raising=False)
    assert loaded(env) == [(XFP, b'first')]
    assert asked == [env.path.stat().st_size]


def test_unreadable_file_is_left_untouched(env):
    env.sp.save(XFP, 'hidden')
    Card.cid = OTHER_CARD

    def refused():
        files = snapshot(env)
        with pytest.raises(ValueError):
            env.sp.save(OTHER_XFP, 'new')
        with pytest.raises(ValueError):
            env.sp.delete((XFP, b'hidden'))
        assert snapshot(env) == files

    refused()
    # Also as the only copy left by an interrupted rename.
    env.path.rename(env.temp)
    refused()


def test_delete(env):
    env.sp.save(XFP, 'first')
    env.sp.save(OTHER_XFP, 'second')
    env.sp.delete((XFP, b'first'))
    assert loaded(env) == [(OTHER_XFP, b'second')]

    env.sp.delete((OTHER_XFP, b'second'))
    assert loaded(env) == []
    assert not env.path.exists()


def test_interrupted_write_keeps_the_list(env):
    env.sp.save(XFP, 'first')
    saved = env.path.read_bytes()

    # Cut short while writing the new copy: the old file is read.
    env.temp.write_bytes(saved[:10])
    assert loaded(env) == [(XFP, b'first')]

    # Between removing the old file and renaming the new one over it.
    env.sp.save(OTHER_XFP, 'second')
    env.path.rename(env.temp)
    assert loaded(env) == [(OTHER_XFP, b'second'), (XFP, b'first')]

    # The next save cleans up.
    env.sp.save(XFP, 'first')
    assert env.path.exists() and not env.temp.exists()


@pytest.mark.parametrize('left', ['file', 'temp copy', 'both'])
def test_a_failed_deletion_keeps_the_list(env, left):
    env.sp.save(XFP, 'first')
    if left == 'temp copy':
        env.path.rename(env.temp)
    elif left == 'both':
        env.temp.write_bytes(b'cut short')

    def remove(path):
        if os.path.exists(path):
            raise OSError(errno.EIO, 'I/O error')
        os.remove(path)
    env.sp.os = types.SimpleNamespace(remove=remove, rename=os.replace)

    with pytest.raises(OSError) as error:
        env.sp.delete((XFP, b'first'))
    assert error.value.args[0] == errno.EIO
    assert loaded(env) == [(XFP, b'first')]


@pytest.mark.parametrize('damage', [lambda data: data[:-1], lambda data: data[:9] + bytes([data[9] ^ 1]) + data[10:]],
                         ids=['short', 'changed'])
def test_a_bad_write_keeps_the_file(env, monkeypatch, damage):
    env.sp.save(XFP, 'first')
    saved = env.path.read_bytes()

    def damaging_open(path, mode='r'):
        fd = open(path, mode)
        return Writer(fd, lambda data: fd.write(damage(data))) if 'w' in mode else fd
    monkeypatch.setattr(env.sp, 'open', damaging_open, raising=False)

    with pytest.raises(OSError) as error:
        env.sp.save(OTHER_XFP, 'second')
    assert error.value.args[0] == errno.EIO
    assert env.path.read_bytes() == saved and not env.temp.exists()
    assert loaded(env) == [(XFP, b'first')]


def test_power_cuts_while_only_the_temp_copy_is_left(env, monkeypatch):
    # Cut after renaming over the file removed it.
    env.sp.save(XFP, 'first')
    env.path.rename(env.temp)
    start = snapshot(env)
    old, new = [(XFP, b'first')], [(OTHER_XFP, b'second'), (XFP, b'first')]

    card = FlakyCard()
    monkeypatch.setattr(env.sp, 'os', card)
    monkeypatch.setattr(env.sp, 'open', card.open, raising=False)

    def save(cut_at):
        card.steps, card.cut_at = 0, cut_at
        try:
            env.sp.save(OTHER_XFP, 'second')
        except PowerCut:
            return False
        return True

    # Every step of a save, then every step of the next one, recovering the temp copy
    # again where the first cut left it: a whole list after each.
    first = 0
    while True:
        put_back(start)
        if save(first):
            break
        assert loaded(env) in (old, new), first
        cut = snapshot(env)
        second = 0
        while True:
            put_back(cut)
            done = save(second)
            assert loaded(env) == new if done else loaded(env) in (old, new), (first, second)
            if done:
                break
            second += 1
        first += 1
    assert first > 2


def test_no_card(env):
    Card.present = False
    with pytest.raises(CardMissingError):
        env.sp.load()
    with pytest.raises(CardMissingError):
        env.sp.save(XFP, 'hidden')


def test_seed_keys_and_lists_are_wiped(env):
    env.sp.save(XFP, 'hidden')
    env.wiped.clear()
    env.sp.save(OTHER_XFP, 'second')

    # Both keys, and the plain text read.
    assert any(isinstance(item, bytes) and len(item) == 64 for item in env.wiped)
    assert XFP.to_bytes(4, 'big') + b'\x00\x06hidden' in env.wiped
    # The seed read from the secure element, the plain text written, the passphrase
    # read and the new one's copy: all zeros now.
    buffers = [item for item in env.wiped if isinstance(item, bytearray)]
    assert sorted(len(item) for item in buffers) == [6, 6, 24, len(SEED)]
    assert not any(any(item) for item in buffers)
    assert env.se.fetched[-1] in buffers


def test_load_returns_copies_to_wipe(env):
    env.sp.save(XFP, 'hidden')
    entries = env.sp.load()
    assert [type(passphrase) for _, passphrase in entries] == [bytearray]
    env.sp.wipe(entries)
    assert entries == [(XFP, bytearray(6))]
