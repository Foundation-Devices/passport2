# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: the firmware picker lists only updates for this Passport's model."""

import asyncio
import runpy
import struct
import sys
import types
from pathlib import Path

import pytest


MODULES = Path(__file__).resolve().parents[2]

# fwheader.h
FW_HEADER_MAGIC = 0x50415353
FW_HEADER_MAGIC_COLOR = 0x53534150


@pytest.fixture
def module(monkeypatch):
    picked = {}

    class FilePickerFlow:
        def __init__(self, **kwargs):
            picked.update(kwargs)

        async def run(self):
            return None

    class Flow:
        def __init__(self, **kwargs):
            pass

    stubs = {
        'lvgl': types.SimpleNamespace(),
        'machine': types.SimpleNamespace(),
        'files': types.SimpleNamespace(CardSlot=types.SimpleNamespace(get_sd_root=lambda: '/sd')),
        'constants': types.SimpleNamespace(FW_HEADER_SIZE=2048, FW_MAX_SIZE=2000000),
        'pages': types.SimpleNamespace(ErrorPage=None, ProgressPage=None, QuestionPage=None, SuccessPage=None,
                                       InsertMicroSDPage=None, InfoPage=None),
        'tasks': types.SimpleNamespace(verify_firmware_signature_task=None, copy_firmware_to_spi_flash_task=None),
        'flows': types.SimpleNamespace(Flow=Flow, FilePickerFlow=FilePickerFlow),
        'utils': types.SimpleNamespace(read_user_firmware_pubkey=None, is_all_zero=None, start_task=None),
        'errors': types.SimpleNamespace(Error=None),
        'passport': types.SimpleNamespace(IS_COLOR=True),
    }
    for name, stub in stubs.items():
        monkeypatch.setitem(sys.modules, name, stub)

    namespace = runpy.run_path(str(MODULES / 'flows/update_firmware_flow.py'))
    return types.SimpleNamespace(namespace=namespace, passport=stubs['passport'], picked=picked)


def write_update(folder, name, magic):
    # A header as cosign.c writes it: fw_info_t starts with the magic, little-endian.
    (folder / name).write_bytes(struct.pack('<I', magic) + bytes(2044))
    return name


@pytest.mark.parametrize('is_color', [True, False])
def test_only_this_models_update_is_listed(module, tmp_path, is_color):
    module.passport.IS_COLOR = is_color
    is_for_this_model = module.namespace['is_for_this_model']
    color = write_update(tmp_path, 'v2.5.0-passport.bin', FW_HEADER_MAGIC_COLOR)
    mono = write_update(tmp_path, 'v2.5.0-founders-passport.bin', FW_HEADER_MAGIC)

    assert is_for_this_model(color, str(tmp_path)) is is_color
    assert is_for_this_model(mono, str(tmp_path)) is not is_color


def test_short_or_unreadable_files_are_not_listed(module, tmp_path):
    is_for_this_model = module.namespace['is_for_this_model']
    (tmp_path / 'short-passport.bin').write_bytes(b'PAS')
    (tmp_path / 'empty-passport.bin').write_bytes(b'')

    assert not is_for_this_model('short-passport.bin', str(tmp_path))
    assert not is_for_this_model('empty-passport.bin', str(tmp_path))
    assert not is_for_this_model('missing-passport.bin', str(tmp_path))


def test_picker_uses_the_model_filter(module):
    flow = module.namespace['UpdateFirmwareFlow'](reset_after=False)
    flow.set_result = lambda result: None
    asyncio.run(flow.choose_file())

    assert module.picked['suffix'] == '-passport.bin'
    assert module.picked['filter_fn'] is module.namespace['is_for_this_model']
