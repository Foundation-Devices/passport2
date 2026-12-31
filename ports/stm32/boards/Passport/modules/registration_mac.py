# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# registration_mac.py - Seed-keyed MACs over multisig wallets and wallet policies
#
# The settings in external flash are encrypted with a key from the serial number, so
# whoever can rewrite that flash could swap a registered wallet's keys. A registration
# is used only when its MAC, keyed from the seed, matches.

try:
    from trezorcrypto import hmac

    def _new_hmac(key):
        return hmac(hmac.SHA256, key)
except ImportError:  # pragma: no cover - CPython host tests
    import hashlib
    import hmac as _std_hmac

    def _new_hmac(key):
        return _std_hmac.new(bytes(key), digestmod=hashlib.sha256)

try:
    from ubinascii import hexlify, unhexlify
except ImportError:  # pragma: no cover - CPython host tests
    from binascii import hexlify, unhexlify

VERIFIED = 0
# Saved without a MAC, before this check: used again once the user keeps it.
HELD = 1
# Its MAC doesn't match: changed since it was saved. Never used.
REFUSED = 2

_LABEL = b'Passport registration MAC'


def _wipe(buf):
    try:
        from stash import blank_object
    except ImportError:  # pragma: no cover - CPython host tests
        return
    blank_object(buf)


def _hmac(key, pieces):
    mac = _new_hmac(key)
    for piece in pieces:
        mac.update(piece)
    return mac.digest()


def _encode(fields):
    # Typed and length-prefixed, so two different lists of fields never encode the same. In
    # pieces, to be hashed in order: together they take a free block as long as the record.
    pieces = []
    for field in fields:
        if isinstance(field, int):
            kind = b'i'
        elif isinstance(field, str):
            kind = b's'
        else:
            raise TypeError(field)
        data = str(field).encode()
        pieces.append(kind + len(data).to_bytes(4, 'big'))
        pieces.append(data)
    return pieces


class RegistrationKey:
    # HMAC-SHA256 keyed with the seed's raw secret, the one the backup code comes from.
    # It's the secret before any BIP39 passphrase, so a passphrase session checks the
    # same MACs. Derived on first use, wiped on exit.

    def __init__(self, secret=None, settings=None):
        # A given secret stays the caller's to wipe.
        self.secret = secret
        self.settings = settings
        self.key = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        if self.key is not None:
            _wipe(self.key)
            self.key = None
        return False

    def _mac(self, pieces):
        if self.key is None:
            secret, owned = self.secret, False
            if secret is None:
                settings = self.settings
                if settings is None:
                    from common import settings
                if getattr(settings, 'temporary_mode', False):
                    # The settings own the temporary seed and wipe it when it's cleared.
                    secret = settings.get('temporary_seed')
                else:
                    from common import pa
                    secret, owned = pa.fetch(), True
            try:
                if not secret or not any(secret):
                    raise ValueError('No seed')
                self.key = _hmac(secret, (_LABEL,))
            finally:
                if owned:
                    _wipe(secret)
        return _hmac(self.key, pieces)

    def sign(self, item):
        # The record to save for a MultisigWallet or MiniscriptPolicy, with its MAC.
        item.mac = hexlify(self._mac(_encode(item.mac_fields()))).decode()
        return item.serialize()

    def state(self, item):
        if item.mac is None:
            return HELD
        try:
            expected = unhexlify(item.mac)
            pieces = _encode(item.mac_fields())
        except MemoryError:
            # It says nothing about the record.
            raise
        except Exception:
            return REFUSED
        # A failure to read the seed raises: it says nothing about the record.
        actual = self._mac(pieces)
        diff = len(actual) ^ len(expected)
        for a, b in zip(actual, expected):
            diff |= a ^ b
        return VERIFIED if diff == 0 else REFUSED
