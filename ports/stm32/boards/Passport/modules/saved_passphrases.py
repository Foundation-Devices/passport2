# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# saved_passphrases.py - Passphrases saved to microSD, readable with this seed in this card only
#
# One hidden file at the card root: a version byte, a random nonce, the entries encrypted
# with AES-256-CTR, then an HMAC-SHA256 over all of it. Both keys come from the seed before
# any passphrase, which is what restoring starts from, and from the card's CID. A copy on
# another card, or the file read with another seed, doesn't open.

import os
from bounded_read import read_at_most
from constants import MAX_PASSPHRASE_LENGTH
from stash import blank_object
from trezorcrypto import aes, hmac
from uerrno import EIO, ENOENT

FILE_NAME = '.passphrases'
MAX_ENTRIES = 10
CANT_OPEN = ("Passport can't open the saved passphrases on this microSD card. "
             "Try another card or check that you're using the correct seed phrase.")

_VERSION = b'\x01'
_LABEL = b'Passport saved passphrases'
_NONCE_LEN = 16
_TAG_LEN = 32
# An entry is its wallet fingerprint, the passphrase's length, then the passphrase.
_ENTRY_LEN = 6
_MAX_SIZE = len(_VERSION) + _NONCE_LEN + MAX_ENTRIES * (_ENTRY_LEN + MAX_PASSPHRASE_LENGTH) + _TAG_LEN


def _keys(card_id):
    # The AES key, then the HMAC key. The caller wipes them.
    from common import pa, settings

    if settings.temporary_mode:
        # The settings own the temporary seed and wipe it when it's cleared.
        secret, owned = settings.get('temporary_seed'), False
    else:
        secret, owned = pa.fetch(), True
    try:
        if not secret or not any(secret) or not card_id:
            raise RuntimeError('No seed or card')
        return hmac(hmac.SHA512, secret, _LABEL + card_id).digest()
    finally:
        if owned:
            blank_object(secret)


def _tag(keys, body):
    return hmac(hmac.SHA256, memoryview(keys)[32:], body).digest()


def wipe(entries):
    for _, passphrase in entries:
        blank_object(passphrase)


def encode(entries, keys, nonce):
    # entries are (fingerprint, passphrase bytearray) pairs.
    if len(entries) > MAX_ENTRIES:
        raise ValueError('Too many passphrases')
    plain = bytearray(sum(_ENTRY_LEN + len(passphrase) for _, passphrase in entries))
    i = 0
    for xfp, passphrase in entries:
        j = i + _ENTRY_LEN + len(passphrase)
        plain[i:i + 4] = xfp.to_bytes(4, 'big')
        plain[i + 4:i + _ENTRY_LEN] = len(passphrase).to_bytes(2, 'big')
        plain[i + _ENTRY_LEN:j] = passphrase
        i = j
    try:
        body = _VERSION + nonce + aes(aes.CTR, memoryview(keys)[:32], nonce).encrypt(plain)
    finally:
        blank_object(plain)
    return body + _tag(keys, body)


def decode(data, keys):
    # All the entries, or ValueError for a file that isn't whole, isn't for this seed and
    # card, or was changed. The caller wipes them. Passphrases are bytearrays: a str decoded
    # from bytes shares their memory, so wiping the bytes would clear it.
    end = len(data) - _TAG_LEN
    if not len(_VERSION) + _NONCE_LEN <= end <= _MAX_SIZE - _TAG_LEN or data[:1] != _VERSION:
        raise ValueError('Not a passphrase file')
    diff = 0
    for a, b in zip(_tag(keys, data[:end]), data[end:]):
        diff |= a ^ b
    if diff:
        raise ValueError('Wrong seed or card, or changed')

    plain = aes(aes.CTR, memoryview(keys)[:32], data[1:1 + _NONCE_LEN]).decrypt(data[1 + _NONCE_LEN:end])
    view = memoryview(plain)
    entries = []
    try:
        i = 0
        while i < len(plain):
            length = int.from_bytes(plain[i + 4:i + _ENTRY_LEN], 'big')
            j = i + _ENTRY_LEN + length
            if len(entries) == MAX_ENTRIES or not 0 < length <= MAX_PASSPHRASE_LENGTH or j > len(plain):
                raise ValueError('Bad entry')
            entries.append((int.from_bytes(plain[i:i + 4], 'big'), bytearray(view[i + _ENTRY_LEN:j])))
            i = j
    except BaseException:
        wipe(entries)
        raise
    finally:
        blank_object(plain)
    return entries


def _path(suffix=''):
    from files import CardSlot
    return '{}/{}{}'.format(CardSlot.get_sd_root(), FILE_NAME, suffix)


def _read(keys):
    # The path read and its entries. Renaming over the file removes it first, so the new
    # copy may be all that's left.
    for path in (_path(), _path('.tmp')):
        try:
            with open(path, 'rb') as fd:
                data = read_at_most(fd, _MAX_SIZE + 1)
        except OSError as e:
            if e.args[0] != ENOENT:
                raise
            continue
        return path, decode(data, keys)
    return None, []


def _remove(path):
    try:
        os.remove(path)
    except OSError as e:
        if e.args[0] != ENOENT:
            raise


def _write(entries, keys):
    from common import noise

    path, temp = _path(), _path('.tmp')
    if not entries:
        # The temp copy goes first: while the file is there, it is the one read.
        _remove(temp)
        _remove(path)
        return

    nonce = bytearray(_NONCE_LEN)
    noise.random_bytes(nonce, noise.ALL)
    data = encode(entries, keys, nonce)
    # The old file stays whole until the new one is.
    with open(temp, 'wb') as fd:
        written = fd.write(data)
    with open(temp, 'rb') as fd:
        whole = written == len(data) and fd.read(len(data) + 1) == data
    if not whole:
        os.remove(temp)
        raise OSError(EIO)
    os.rename(temp, path)


def _card_keys():
    import pyb
    return _keys(pyb.SDCard().cid())


def load():
    # The entries on the inserted card. Raises CardMissingError without a card, and
    # ValueError when its file doesn't open. The caller wipes them.
    from files import CardSlot

    with CardSlot():
        keys = _card_keys()
        try:
            return _read(keys)[1]
        finally:
            blank_object(keys)


def _update(change):
    # change() returns the entries to write, or None to leave the file as it is. A file
    # that doesn't open raises ValueError and is left as it is.
    from files import CardSlot

    with CardSlot():
        keys = _card_keys()
        entries = []
        try:
            found, entries = _read(keys)
            new = change(entries)
            if new is None:
                return False
            if found == _path('.tmp'):
                # Writing the new copy there would cut short the only whole one.
                os.rename(found, _path())
            _write(new, keys)
            return True
        finally:
            wipe(entries)
            blank_object(keys)


def save(xfp, passphrase):
    # Puts it first. False when the card already holds MAX_ENTRIES others.
    # A copy: str.encode() shares the str's memory, and the passphrase stays applied.
    data = bytearray(passphrase.encode())

    def change(entries):
        others = [entry for entry in entries if entry[1] != data]
        return None if len(others) >= MAX_ENTRIES else [(xfp, data)] + others

    try:
        return _update(change)
    finally:
        blank_object(data)


def delete(entry):
    _update(lambda entries: [other for other in entries if other != entry])
