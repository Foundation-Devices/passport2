# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: copying a PSBT to flash, from microSD or from QR codes, always reports a result."""

import asyncio
import base64
import binascii
import io
import runpy
import sys
import types
from pathlib import Path

import pytest


MODULES = Path(__file__).resolve().parents[2]
PSBT = b'psbt\xff' + bytes(range(40))


class CardMissingError(RuntimeError):
    pass


class Error:
    PSBT_TOO_LARGE = 'too large'
    PSBT_INVALID = 'invalid'
    MICROSD_CARD_MISSING = 'card missing'


class BadDecoder:
    def more(self, data):
        raise ValueError('bad encoding')


class Streamer:
    # Like utils.DecodeStreamer: skips whitespace and decodes whole groups.
    def __init__(self):
        self.runt = b''

    def more(self, data):
        self.runt += bytes(ch for ch in bytes(data) if not chr(ch).isspace())
        here = len(self.runt) - len(self.runt) % self.mod
        if here:
            yield self.a2b(self.runt[:here])
            self.runt = self.runt[here:]


class HexStreamer(Streamer):
    mod = 2
    a2b = staticmethod(binascii.a2b_hex)


class Base64Streamer(Streamer):
    mod = 4
    a2b = staticmethod(binascii.a2b_base64)


# Each test runs for a file on microSD and for data scanned from QR codes.
@pytest.fixture(params=['microSD', 'QR'])
def task(request, monkeypatch, tmp_path):
    written = bytearray()
    card = {'missing': False}

    class CardSlot:
        def __enter__(self):
            if card['missing']:
                raise CardMissingError()
            return self

        def __exit__(self, *args):
            return False

    class SFFile:
        def __init__(self, offset, max_size):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        async def erase(self):
            pass

        def write(self, data):
            written.extend(data)

    stubs = {
        'public_constants': types.SimpleNamespace(MAX_TXN_LEN=1024),
        'errors': types.SimpleNamespace(Error=Error),
        'files': types.SimpleNamespace(CardSlot=CardSlot, CardMissingError=CardMissingError),
        'sffile': types.SimpleNamespace(SFFile=SFFile),
        'utils': types.SimpleNamespace(HexStreamer=BadDecoder, Base64Streamer=BadDecoder,
                                       HexWriter='hex', Base64Writer='base64'),
        'uio': io,
        'passport': types.SimpleNamespace(mem=types.SimpleNamespace(tmp_buf=bytearray(16))),
    }
    for name, stub in stubs.items():
        monkeypatch.setitem(sys.modules, name, stub)

    module = runpy.run_path(str(MODULES / 'tasks/copy_psbt_to_external_flash_task.py'))

    def run(contents):
        results = []

        async def on_done(*result):
            results.append(result)

        if request.param == 'microSD':
            path = tmp_path / 'tx.psbt'
            path.write_bytes(contents)
            copy = module['copy_psbt_file_to_external_flash_task'](on_done, None, str(path), 0)
        else:
            copy = module['copy_psbt_to_external_flash_task'](on_done, None, contents, 0)
        asyncio.run(copy)
        return results

    return types.SimpleNamespace(run=run, written=written, card=card, source=request.param)


@pytest.mark.parametrize('contents', [
    b'',                                   # empty
    b'\xef\xbb\xbf' + PSBT,                # leading BOM
    b'  ' + PSBT,                          # leading whitespace
    b'not a psbt at all',
    b'70736274ff' + b'zz' * 20,            # hex prefix, then bad hex
    b'cHNidP' + b'!' * 20,                 # base64 prefix, then bad base64
])
def test_unreadable_psbt_is_reported_invalid(task, contents):
    assert task.run(contents) == [(0, None, Error.PSBT_INVALID)]


def test_missing_card_is_reported(task):
    if task.source != 'microSD':
        pytest.skip('only a file needs the card')
    task.card['missing'] = True
    assert task.run(PSBT) == [(0, None, Error.MICROSD_CARD_MISSING)]


def test_oversized_psbt_is_reported(task):
    assert task.run(PSBT + bytes(2048)) == [(0, None, Error.PSBT_TOO_LARGE)]


def test_binary_psbt_is_copied(task):
    [(length, encoder, error)] = task.run(PSBT)
    assert (length, error) == (len(PSBT), None)
    assert encoder(b'x') == b'x'
    assert bytes(task.written) == PSBT


@pytest.mark.parametrize('contents', [
    binascii.b2a_hex(PSBT) + b'\r\n',
    base64.b64encode(PSBT) + b'\n',
])
def test_encoded_psbt_reports_its_exact_length(task, contents):
    # The size estimate for hex and base64 is too large. Loading a PSBT reads back
    # exactly the reported length, so it must be the decoded PSBT's.
    sys.modules['utils'].HexStreamer = HexStreamer
    sys.modules['utils'].Base64Streamer = Base64Streamer
    [(length, _, error)] = task.run(contents)
    assert (length, error) == (len(PSBT), None)
    assert bytes(task.written) == PSBT
