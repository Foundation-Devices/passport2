# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: how a signed PSBT is shown as QR codes, after signing from microSD or from QR codes."""

import asyncio
import binascii
import contextlib
import errno
import importlib.util
import io
import sys
import types
from pathlib import Path

import pytest


MODULES = Path(__file__).resolve().parents[2]
SIGNED = b'psbt\xff' + bytes(range(64))
TOO_LARGE = ('error', 'This transaction is too large to show as a QR code.')
# Signed from microSD, the signed file is on the card already.
TOO_LARGE_ON_MICROSD = ('error', 'This transaction is too large to show as a QR code. '
                                 'Use the file saved on your microSD card.')
# Not on the card either: its right micron saves again.
TOO_LARGE_NOT_SAVED = ('error', 'This transaction is too large to show as a QR code. '
                                'Check the microSD card is inserted and has space, then try again.', 'Retry')
# The page after signing, by its first line: once the PSBT is saved to microSD, and before
# QR signing ends without saving it.
SAVED = ('success', 'Signature added', 'ScanQR', 'Checkmark', 'Updated PSBT')
ALREADY_SIGNED = ('success', 'Already signed', 'ScanQR', 'Checkmark', 'Updated PSBT')
FINISH = ('success', 'Signature added', 'ScanQR', 'Checkmark', 'Did your wallet scan the signed transaction?')


class SignedPsbt:
    signs_any = True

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
    # Like foundation.ur.Value: a scanned UR.
    PSBT = 'psbt'
    BYTES = 'bytes'

    def __init__(self, kind, payload):
        self.kind = kind
        self.payload = payload

    def ur_type(self):
        return self.kind

    def unwrap_psbt(self):
        return self.payload

    def unwrap_bytes(self):
        return self.payload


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
    results = {'success': [], 'qr': [], 'error': [], 'save': []}
    mem = types.SimpleNamespace(psbt_output=bytearray(1024), MAX_QR_VERSION=13)
    # The flow splits the path at '/'.
    picked = (tmp_path / 'tx.psbt').as_posix()
    signing = types.SimpleNamespace(events=events, mem=mem, encoder=binary, picked=picked, signed=SIGNED,
                                    saved=tmp_path / 'tx-part.psbt', scanned=SIGNED)

    class Page:
        def __init__(self, event, results):
            events.append(event)
            self.results = results

        async def show(self):
            return self.results.pop(0)

    class LongTextPage(Page):
        def __init__(self, text, card_header, left_micron, right_micron, **kwargs):
            super().__init__(('success', card_header['title'], left_micron, right_micron, text.split('\n')[0]),
                             results['success'])

    class ShowQRPage(Page):
        def __init__(self, qr_type, qr_data, right_micron, left_micron='Back', statusbar=None):
            super().__init__(('qr', qr_type, qr_data, left_micron, right_micron, (statusbar or {}).get('title')),
                             results['qr'])

        async def show(self):
            result = await super().show()
            if isinstance(result, MemoryError):
                raise result
            return result

    class ErrorPage(Page):
        # Its right micron unless scripted. The event names it when it isn't the checkmark.
        def __init__(self, text, left_micron=None, right_micron='Checkmark'):
            micron = () if right_micron in ('Checkmark', 'Cancel') else (right_micron,)
            super().__init__(('error', text) + micron, results['error'] or [True])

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
            return signing.scanned

    class SaveToMicroSDFlow:
        # Saves unless scripted. When it can't, the user takes its left micron.
        def __init__(self, filename, write_fn=None, data=None, **kwargs):
            self.path = tmp_path / filename
            self.write_fn = write_fn
            self.data = data

        async def run(self):
            events.append(('save', self.path.name))
            if results['save'] and not results['save'].pop(0):
                return None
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
                                         Cancel='Cancel', Back='Back', Retry='Retry'),
        'lvgl': types.SimpleNamespace(LARGE_ICON_SUCCESS=None),
        'styles': types.ModuleType('styles'),
        'styles.colors': types.SimpleNamespace(DEFAULT_LARGE_ICON_COLOR=None, WHITE=None, BLACK=None),
        'files': types.SimpleNamespace(securely_blank_file=lambda path, card_id: events.append(('blank', path)),
                                       CardSlot=lambda: contextlib.nullcontext(types.SimpleNamespace(
                                           card_id=lambda: 'card')),
                                       CardMissingError=RuntimeError,
                                       SameTimeAs=lambda path: contextlib.nullcontext()),
        'psbt_display': types.SimpleNamespace(format_signed_psbt_message=lambda *paths: 'Updated PSBT'),
        'foundation': types.SimpleNamespace(FixedBytesIO=FixedBytesIO, ur=types.SimpleNamespace(
            Value=Value, new_psbt=lambda data: ('psbt', bytes(data)), new_bytes=lambda data: ('bytes', bytes(data)),
            MAX_MESSAGE_LEN=24 * 1024)),
        'passport': types.SimpleNamespace(mem=mem),
        'data_codecs': types.ModuleType('data_codecs'),
        'data_codecs.qr_type': types.SimpleNamespace(QRType=types.SimpleNamespace(QR='QR', UR2='UR2')),
        'data_codecs.data_encoder': types.SimpleNamespace(DataEncoder=object),
        'data_codecs.data_decoder': types.SimpleNamespace(DataDecoder=object, DecodeError=Exception),
        'data_codecs.data_sampler': types.SimpleNamespace(DataSampler=object),
        'utils': types.SimpleNamespace(escape_text=str, handle_fatal_error=reraise, spinner_task=spinner_task,
                                       get_folder_path=lambda folder: folder, HexWriter=HexWriter,
                                       Base64Writer=Base64Writer,
                                       with_technical_details=lambda friendly, e: (
                                           [friendly, str(e)] if e else friendly)),
        'views': types.ModuleType('views'),
        'views.view': types.SimpleNamespace(View=object),
        'ubinascii': binascii,
    }
    for name, stub in stubs.items():
        monkeypatch.setitem(sys.modules, name, stub)
    # The QR code capacity is the view's own, and the UR message limit the codec's.
    load(monkeypatch, 'views.qrcode', 'views/qrcode.py')
    load(monkeypatch, 'data_codecs.ur2_codec', 'data_codecs/ur2_codec.py')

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

    def run(flow_class, success=(), qr=(), error=(), save=()):
        events.clear()
        results['success'] = list(success)
        results['qr'] = list(qr)
        results['error'] = list(error)
        results['save'] = list(save)
        result = asyncio.run(flow_class().run())
        assert results == {'success': [], 'qr': [], 'error': [], 'save': []}, 'pages left unshown'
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
    qr = ('qr', 'UR2', ('psbt', SIGNED), 'Back', 'Checkmark', 'SIGNED')
    assert signing.events == [('save', 'tx-part.psbt'), ('blank', signing.picked), SAVED, qr, SAVED, qr]


def test_a_psbt_passport_signed_before_keeps_the_original_file(signing, monkeypatch):
    monkeypatch.setattr(SignedPsbt, 'signs_any', False)
    signing.run(signing.flows.SignPsbtMicroSDFlow, success=[True])
    assert signing.events == [('save', 'tx-part.psbt'), ALREADY_SIGNED]


def test_a_psbt_too_large_for_qr_codes_stays_on_microsd(signing):
    signing.mem.psbt_output = bytearray(len(SIGNED) - 1)
    result = signing.run(signing.flows.SignPsbtMicroSDFlow, success=[False, True])

    assert isinstance(result, SignedPsbt)
    assert signing.saved.read_bytes() == SIGNED
    assert signing.events[-3:] == [SAVED, TOO_LARGE_ON_MICROSD, SAVED]


def test_microsd_signing_shows_a_psbt_it_cannot_save_as_qr_codes(signing):
    # Their left micron saves it again, and the original is only erased once that works.
    result = signing.run(signing.flows.SignPsbtMicroSDFlow, save=[False, True], qr=[False], success=[True])

    assert isinstance(result, SignedPsbt)
    assert signing.saved.read_bytes() == SIGNED
    qr = ('qr', 'UR2', ('psbt', SIGNED), 'MicroSD', 'Checkmark', 'SIGNED')
    assert signing.events == [('save', 'tx-part.psbt'), qr, ('save', 'tx-part.psbt'), ('blank', signing.picked), SAVED]


def test_microsd_signing_asks_before_it_ends_without_a_saved_file(signing):
    qr = ('qr', 'UR2', ('psbt', SIGNED), 'MicroSD', 'Checkmark', 'SIGNED')

    assert signing.run(signing.flows.SignPsbtMicroSDFlow, save=[False], qr=[True, True], success=[False, True]) is True
    assert signing.events == [('save', 'tx-part.psbt'), qr, FINISH, qr, FINISH]


def test_a_psbt_neither_saved_nor_small_enough_for_qr_codes_is_saved_again(signing):
    signing.mem.psbt_output = bytearray(len(SIGNED) - 1)
    result = signing.run(signing.flows.SignPsbtMicroSDFlow, save=[False, True], success=[True])

    assert isinstance(result, SignedPsbt)
    assert signing.events == [('save', 'tx-part.psbt'), TOO_LARGE_NOT_SAVED, ('save', 'tx-part.psbt'),
                              ('blank', signing.picked), SAVED]


def test_qr_signing_reports_a_psbt_too_large_for_qr_codes(signing):
    signing.mem.psbt_output = bytearray(len(SIGNED) - 1)

    assert signing.run(signing.flows.SignPsbtQRFlow) is False
    assert signing.events == [TOO_LARGE]


# Once signed, spending fewer coins is no help: the message is about the QR code.
def test_out_of_memory_for_the_qr_codes_offers_microsd(signing):
    qr = ('qr', 'UR2', ('psbt', SIGNED), 'MicroSD', 'Checkmark', 'SIGNED')
    signing.scanned = Value(Value.PSBT, SIGNED)
    result = signing.run(signing.flows.SignPsbtQRFlow, qr=[MemoryError('4004 bytes')], error=[False], success=[True])

    assert result is True
    assert signing.events == [qr, ('error', [TOO_LARGE[1], '4004 bytes']), ('save', 'QR-part.psbt'), SAVED]


def test_out_of_memory_for_the_qr_codes_goes_back_to_the_file_on_microsd(signing):
    result = signing.run(signing.flows.SignPsbtMicroSDFlow, success=[False, True], qr=[MemoryError('4004 bytes')])

    assert isinstance(result, SignedPsbt)
    assert signing.events[-2:] == [('error', [TOO_LARGE_ON_MICROSD[1], '4004 bytes']), SAVED]


def psbt(length):
    return b'psbt\xff' + bytes(length - 5)


def hex_text(data):
    return binascii.hexlify(data)


def base64_text(data):
    return binascii.b2a_base64(data).rstrip()


# After a long session, or for a large PSBT, there's no memory for its text in one piece. The
# UR of a PSBT in binary needs none. A reply in base64 does, so microSD is offered instead.
@pytest.mark.parametrize('kind, encoder, payload, text', [
    (Value.PSBT, binary, lambda data: data, hex_text),
    (Value.BYTES, Base64Writer, base64_text, base64_text),
], ids=['psbt', 'bytes-base64'])
def test_qr_signing_saves_to_microsd_without_memory_for_the_whole_text(signing, monkeypatch, kind, encoder, payload,
                                                                       text):
    def in_pieces(convert):
        def converted(data):
            if len(data) > 1024:
                raise MemoryError('no room')
            return convert(data)
        return converted

    monkeypatch.setitem(sys.modules, 'ubinascii', types.SimpleNamespace(
        hexlify=in_pieces(binascii.hexlify), b2a_base64=in_pieces(binascii.b2a_base64)))
    signing.mem.psbt_output = bytearray(26 * 1024)
    signing.encoder = encoder
    signing.signed = bytes(i * 7 % 256 for i in range(18323))
    signing.scanned = Value(kind, payload(psbt(300)))

    if kind == Value.PSBT:
        assert signing.run(signing.flows.SignPsbtQRFlow, qr=[False], success=[True]) is True
    else:
        assert signing.run(signing.flows.SignPsbtQRFlow, error=[False], success=[True]) is True
        assert signing.events[0] == ('error', [TOO_LARGE[1], 'no room'])
    assert signing.events[1:] == [('save', 'QR-part.psbt'), SAVED]
    assert (signing.saved.parent / 'QR-part.psbt').read_bytes() == text(signing.signed)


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

    assert signing.run(signing.flows.SignPsbtQRFlow, qr=[True], success=[True]) is True
    assert signing.events == [('qr', 'QR', text(signed).decode(), 'MicroSD', 'Checkmark', 'SIGNED'), FINISH]


def test_qr_signing_asks_before_it_ends_and_can_show_the_qr_codes_again(signing):
    # The signed PSBT is only in memory: a checkmark pressed by mistake mustn't lose it.
    qr = ('qr', 'UR2', ('psbt', SIGNED), 'MicroSD', 'Checkmark', 'SIGNED')
    signing.scanned = Value(Value.PSBT, SIGNED)

    assert signing.run(signing.flows.SignPsbtQRFlow, qr=[True, True], success=[False, True]) is True
    assert signing.events == [qr, FINISH, qr, FINISH]


def test_qr_signing_saved_to_microsd_ends_without_asking(signing):
    # Shown again after it was saved, its checkmark ends signing: the file keeps it.
    qr = ('qr', 'UR2', ('psbt', SIGNED), 'MicroSD', 'Checkmark', 'SIGNED')
    signing.scanned = Value(Value.PSBT, SIGNED)

    assert signing.run(signing.flows.SignPsbtQRFlow, qr=[False, True], success=[False]) is True
    assert signing.events == [qr, ('save', 'QR-part.psbt'), SAVED, qr]


@pytest.mark.parametrize('encoder, signed, text', [
    (binary, psbt(213), hex_text),
    (HexWriter, psbt(213), hex_text),
    (Base64Writer, psbt(319), base64_text),
], ids=['binary', 'hex', 'base64'])
def test_qr_signing_offers_microsd_for_a_psbt_too_large_for_one_qr_code(signing, encoder, signed, text):
    signing.encoder = encoder
    signing.signed = signed

    assert signing.run(signing.flows.SignPsbtQRFlow, success=[True], error=[False]) is True
    assert signing.events == [TOO_LARGE, ('save', 'QR-part.psbt'), SAVED]
    assert (signing.saved.parent / 'QR-part.psbt').read_bytes() == text(signed)

    # Its right micron ends signing there.
    assert signing.run(signing.flows.SignPsbtQRFlow) is False
    assert signing.events == [TOO_LARGE]


# 317 bytes isn't a multiple of 3, so base64 ends with bytes its encoder only writes as it closes.
@pytest.mark.parametrize('kind, encoder, payload, text', [
    (Value.PSBT, binary, lambda data: data, hex_text),
    (Value.BYTES, binary, lambda data: data, hex_text),
    (Value.BYTES, HexWriter, hex_text, hex_text),
    (Value.BYTES, Base64Writer, base64_text, base64_text),
], ids=['psbt', 'bytes-binary', 'bytes-hex', 'bytes-base64'])
def test_qr_signing_answers_a_ur_with_the_whole_signed_psbt_as_it_was_scanned(signing, kind, encoder, payload, text):
    # The UR carries the PSBT in the encoding it came in, and the microSD file holds it
    # as text once: decoding the file once gives the signed PSBT.
    signing.encoder = encoder
    signing.signed = psbt(317)
    signing.scanned = Value(kind, payload(psbt(300)))

    assert signing.run(signing.flows.SignPsbtQRFlow, qr=[False], success=[True]) is True
    assert signing.events == [('qr', 'UR2', (kind, payload(signing.signed)), 'MicroSD', 'Checkmark', 'SIGNED'),
                              ('save', 'QR-part.psbt'), SAVED]
    assert (signing.saved.parent / 'QR-part.psbt').read_bytes() == text(signing.signed)


# The UR encoder takes a message of 24 KiB, the PSBT as a CBOR byte string after a 3-byte
# head. The largest replies that fit, then the first that don't: 24,573 bytes in binary,
# 12,286 in hex and 18,429 in base64. One that doesn't fit goes to microSD as text, whole.
@pytest.mark.parametrize('kind, encoder, payload, text, signed, fits', [
    (Value.PSBT, binary, lambda data: data, hex_text, 24573, True),
    (Value.PSBT, binary, lambda data: data, hex_text, 24574, False),
    (Value.BYTES, HexWriter, hex_text, hex_text, 12286, True),
    (Value.BYTES, HexWriter, hex_text, hex_text, 12287, False),
    (Value.BYTES, Base64Writer, base64_text, base64_text, 18429, True),
    (Value.BYTES, Base64Writer, base64_text, base64_text, 18430, False),
], ids=['psbt-fits', 'psbt-too-large', 'hex-fits', 'hex-too-large', 'base64-fits', 'base64-too-large'])
def test_qr_signing_offers_microsd_for_a_ur_too_large_to_encode(signing, kind, encoder, payload, text, signed, fits):
    signing.mem.psbt_output = bytearray(26 * 1024)
    signing.encoder = encoder
    signing.signed = psbt(signed)
    signing.scanned = Value(kind, payload(psbt(300)))

    if fits:
        assert signing.run(signing.flows.SignPsbtQRFlow, qr=[True], success=[True]) is True
        assert signing.events == [('qr', 'UR2', (kind, payload(signing.signed)), 'MicroSD', 'Checkmark', 'SIGNED'),
                                  FINISH]
    else:
        assert signing.run(signing.flows.SignPsbtQRFlow, success=[True], error=[False]) is True
        assert signing.events == [TOO_LARGE, ('save', 'QR-part.psbt'), SAVED]
        assert (signing.saved.parent / 'QR-part.psbt').read_bytes() == text(signing.signed)
