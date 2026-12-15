# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: how a signed PSBT is shown as QR codes, after signing from microSD or from QR codes."""

import asyncio
import binascii
import errno
import importlib.util
import io
import sys
import types
from pathlib import Path

import pytest


MODULES = Path(__file__).resolve().parents[2]
SIGNED = b'psbt\xff' + bytes(range(64))
TOO_LARGE = ('error', 'PSBT is too large to show as QR codes.')


class SignedPsbt:
    def __init__(self, data=SIGNED):
        self.data = data

    def is_complete(self):
        return False

    def serialize(self, fd):
        fd.write(self.data)


class FixedBytesIO(io.BytesIO):
    # Like foundation.FixedBytesIO: writing past the end of its buffer raises OSError.
    def __init__(self, buf):
        super().__init__()
        self.size = len(buf)

    def write(self, data):
        if self.tell() + len(data) > self.size:
            raise OSError(errno.EFBIG, 'EFBIG')
        return super().write(data)


class HexWriter:
    # Like utils.HexWriter, for a PSBT file in hex.
    def __init__(self, fd):
        self.fd = fd

    def __enter__(self):
        self.fd.__enter__()
        return self

    def __exit__(self, *args):
        self.fd.write(b'\r\n')
        return self.fd.__exit__(*args)

    def write(self, data):
        self.fd.write(binascii.hexlify(data))


class Base64Writer:
    # Like utils.Base64Writer: the last bytes of a length that isn't a multiple of 3 are
    # only written as it closes.
    def __init__(self, fd):
        self.fd = fd
        self.runt = b''

    def __enter__(self):
        self.fd.__enter__()
        return self

    def __exit__(self, *args):
        if self.runt:
            self.fd.write(binascii.b2a_base64(self.runt))
        self.fd.write(b'\r\n')
        return self.fd.__exit__(*args)

    def write(self, data):
        data = self.runt + data
        whole = len(data) - len(data) % 3
        self.runt = data[whole:]
        self.fd.write(binascii.b2a_base64(data[:whole])[:-1])


def binary(fd):
    return fd


class Value:
    PSBT = 'psbt'
    BYTES = 'bytes'


def load(monkeypatch, name, path):
    spec = importlib.util.spec_from_file_location(name, MODULES / path)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def signing(monkeypatch, tmp_path):
    """Runs the signing flows with the pages, the copy to flash, the review and the card
    replaced. The pages return their scripted results in turn."""
    events = []
    results = {'success': [], 'qr': [], 'error': []}
    mem = types.SimpleNamespace(psbt_output=bytearray(1024), MAX_QR_VERSION=13)
    # The flow splits the path at '/'.
    picked = (tmp_path / 'tx.psbt').as_posix()
    signing = types.SimpleNamespace(events=events, mem=mem, encoder=binary, picked=picked, signed=SIGNED,
                                    saved=tmp_path / 'tx-part.psbt')

    class Page:
        def __init__(self, event, results):
            events.append(event)
            self.results = results

        async def show(self):
            return self.results.pop(0)

    class LongTextPage(Page):
        def __init__(self, text, card_header, left_micron, right_micron, **kwargs):
            super().__init__(('success', card_header['title'], left_micron, right_micron), results['success'])

    class ShowQRPage(Page):
        def __init__(self, qr_type, qr_data, right_micron, left_micron='Back'):
            super().__init__(('qr', qr_type, qr_data, left_micron, right_micron), results['qr'])

    class ErrorPage(Page):
        # Its right micron unless scripted.
        def __init__(self, text, **kwargs):
            super().__init__(('error', text), results['error'] or [True])

    async def spinner_task(text, task, args=()):
        return (len(signing.signed), signing.encoder, None)

    class SignPsbtCommonFlow:
        def __init__(self, psbt_len):
            pass

        async def run(self):
            return SignedPsbt(signing.signed)

    class FilePickerFlow:
        def __init__(self, **kwargs):
            pass

        async def run(self):
            return ('tx.psbt', picked, False)

    class ScanQRFlow:
        def __init__(self, **kwargs):
            pass

        async def run(self):
            return SIGNED

    class SaveToMicroSDFlow:
        def __init__(self, filename, write_fn=None, data=None, **kwargs):
            self.path = tmp_path / filename
            self.write_fn = write_fn
            self.data = data

        async def run(self):
            events.append(('save', self.path.name))
            if self.data is None:
                self.write_fn(str(self.path))
            else:
                self.path.write_bytes(self.data)
            return True

    def reraise(e):
        raise e

    stubs = {
        'animations': types.ModuleType('animations'),
        'animations.constants': types.SimpleNamespace(
            TRANSITION_DIR_REPLACE=0, TRANSITION_DIR_POP=1, TRANSITION_DIR_PUSH=2),
        'common': types.SimpleNamespace(page_transition_dir=None),
        'tasks': types.SimpleNamespace(copy_psbt_file_to_external_flash_task=None,
                                       copy_psbt_to_external_flash_task=None),
        'public_constants': types.SimpleNamespace(TXN_INPUT_OFFSET=0, DIR_TRANSACTIONS='transactions'),
        'errors': types.SimpleNamespace(Error=types.SimpleNamespace(
            PSBT_TOO_LARGE='too large', PSBT_OVERSIZED='oversized', QR_TOO_LARGE='QR too large')),
        'pages': types.SimpleNamespace(LongTextPage=LongTextPage, ShowQRPage=ShowQRPage, ErrorPage=ErrorPage,
                                       YesNoChooserPage=None),
        'microns': types.SimpleNamespace(ScanQR='ScanQR', Checkmark='Checkmark', MicroSD='MicroSD',
                                         Cancel='Cancel'),
        'lvgl': types.SimpleNamespace(LARGE_ICON_SUCCESS=None),
        'styles': types.ModuleType('styles'),
        'styles.colors': types.SimpleNamespace(DEFAULT_LARGE_ICON_COLOR=None, WHITE=None, BLACK=None),
        'files': types.SimpleNamespace(securely_blank_file=lambda path: events.append(('blank', path))),
        'psbt_display': types.SimpleNamespace(format_signed_psbt_message=lambda *paths: 'Updated PSBT'),
        'foundation': types.SimpleNamespace(FixedBytesIO=FixedBytesIO, ur=types.SimpleNamespace(
            Value=Value, new_psbt=lambda data: ('psbt', bytes(data)))),
        'passport': types.SimpleNamespace(mem=mem),
        'data_codecs': types.ModuleType('data_codecs'),
        'data_codecs.qr_type': types.SimpleNamespace(QRType=types.SimpleNamespace(QR='QR', UR2='UR2')),
        'utils': types.SimpleNamespace(handle_fatal_error=reraise, spinner_task=spinner_task,
                                       get_folder_path=lambda folder: folder, Base64Writer=Base64Writer),
        'views': types.ModuleType('views'),
        'views.view': types.SimpleNamespace(View=object),
        'ubinascii': binascii,
    }
    for name, stub in stubs.items():
        monkeypatch.setitem(sys.modules, name, stub)
    # The QR code capacity is the view's own.
    load(monkeypatch, 'views.qrcode', 'views/qrcode.py')

    flows = types.ModuleType('flows')
    monkeypatch.setitem(sys.modules, 'flows', flows)
    flows.Flow = load(monkeypatch, 'flows.flow', 'flows/flow.py').Flow
    flows.SignPsbtCommonFlow = SignPsbtCommonFlow
    flows.FilePickerFlow = FilePickerFlow
    flows.ScanQRFlow = ScanQRFlow
    flows.SaveToMicroSDFlow = SaveToMicroSDFlow
    load(monkeypatch, 'flows.sign_psbt_flow', 'flows/sign_psbt_flow.py')
    flows.SignPsbtMicroSDFlow = load(
        monkeypatch, 'flows.sign_psbt_microsd_flow', 'flows/sign_psbt_microsd_flow.py').SignPsbtMicroSDFlow
    flows.SignPsbtQRFlow = load(monkeypatch, 'flows.sign_psbt_qr_flow', 'flows/sign_psbt_qr_flow.py').SignPsbtQRFlow

    def run(flow_class, success=(), qr=(), error=()):
        events.clear()
        results['success'] = list(success)
        results['qr'] = list(qr)
        results['error'] = list(error)
        result = asyncio.run(flow_class().run())
        assert results == {'success': [], 'qr': [], 'error': []}, 'pages left unshown'
        return result

    signing.run = run
    signing.flows = flows
    return signing


@pytest.mark.parametrize('encoder, saved', [
    (binary, SIGNED),
    (HexWriter, binascii.hexlify(SIGNED) + b'\r\n'),
], ids=['binary', 'hex'])
def test_microsd_signing_shows_the_signed_psbt_as_a_psbt_ur(signing, encoder, saved):
    # The file keeps its encoding. The UR carries the PSBT in binary. Back from the QR
    # codes returns to the success page, and their checkmark ends the flow.
    signing.encoder = encoder
    result = signing.run(signing.flows.SignPsbtMicroSDFlow, success=[False, False], qr=[False, True])

    assert isinstance(result, SignedPsbt)
    assert signing.saved.read_bytes() == saved
    success = ('success', 'Signature added', 'ScanQR', 'Checkmark')
    qr = ('qr', 'UR2', ('psbt', SIGNED), 'Back', 'Checkmark')
    assert signing.events == [('save', 'tx-part.psbt'), ('blank', signing.picked), success, qr, success, qr]


def test_a_psbt_too_large_for_qr_codes_stays_on_microsd(signing):
    signing.mem.psbt_output = bytearray(len(SIGNED) - 1)
    result = signing.run(signing.flows.SignPsbtMicroSDFlow, success=[False, True])

    assert isinstance(result, SignedPsbt)
    assert signing.saved.read_bytes() == SIGNED
    success = ('success', 'Signature added', 'ScanQR', 'Checkmark')
    assert signing.events[-3:] == [success, TOO_LARGE, success]


def test_qr_signing_reports_a_psbt_too_large_for_qr_codes(signing):
    signing.mem.psbt_output = bytearray(len(SIGNED) - 1)

    assert signing.run(signing.flows.SignPsbtQRFlow) is False
    assert signing.events == [TOO_LARGE]


def psbt(length):
    return b'psbt\xff' + bytes(length - 5)


def hex_text(data):
    return binascii.hexlify(data)


def base64_text(data):
    return binascii.b2a_base64(data).rstrip()


# Text fills a QR code byte by byte, and the largest Passport draws holds 425 bytes: a
# PSBT of 212 bytes in hex, or of 318 in base64. The base64 lengths aren't multiples of 3.
@pytest.mark.parametrize('encoder, signed, text', [
    (binary, psbt(212), hex_text),
    (HexWriter, psbt(212), hex_text),
    (Base64Writer, psbt(317), base64_text),
], ids=['binary', 'hex', 'base64'])
def test_qr_signing_answers_a_plain_qr_code_with_the_signed_psbt_as_it_was_scanned(signing, encoder, signed, text):
    # Hex comes back in hex and base64 in base64, once and whole. Binary comes back in hex.
    signing.encoder = encoder
    signing.signed = signed

    assert signing.run(signing.flows.SignPsbtQRFlow, qr=[True]) is True
    assert signing.events == [('qr', 'QR', text(signed).decode(), 'MicroSD', 'Checkmark')]


@pytest.mark.parametrize('encoder, signed, text', [
    (binary, psbt(213), hex_text),
    (HexWriter, psbt(213), hex_text),
    (Base64Writer, psbt(319), base64_text),
], ids=['binary', 'hex', 'base64'])
def test_qr_signing_offers_microsd_for_a_psbt_too_large_for_one_qr_code(signing, encoder, signed, text):
    signing.encoder = encoder
    signing.signed = signed
    success = ('success', 'Signature added', 'ScanQR', 'Checkmark')

    assert signing.run(signing.flows.SignPsbtQRFlow, success=[True], error=[False]) is True
    assert signing.events == [TOO_LARGE, ('save', 'QR-part.psbt'), success]
    assert (signing.saved.parent / 'QR-part.psbt').read_bytes() == text(signed)

    # Its right micron ends signing there.
    assert signing.run(signing.flows.SignPsbtQRFlow) is False
    assert signing.events == [TOO_LARGE]
