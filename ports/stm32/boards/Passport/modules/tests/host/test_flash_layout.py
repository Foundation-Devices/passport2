# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests that the areas of the external flash don't overlap on either Passport."""

import builtins
import importlib
import sys
import types
from pathlib import Path
from unittest import mock

import pytest


MODULES = Path(__file__).resolve().parents[2]
KB = 1024
# The chip ignores the address bits above its size, so an address past the end wraps around.
CHIP_SIZES = {'color': 8192 * KB, 'founders': 2048 * KB}


@pytest.fixture(params=CHIP_SIZES)
def layout(request, monkeypatch):
    monkeypatch.syspath_prepend(str(MODULES))
    for name in ('constants', 'public_constants'):
        # Import both again here, and drop them afterwards.
        monkeypatch.setitem(sys.modules, name, None)
        del sys.modules[name]
    monkeypatch.setattr(builtins, 'const', int, raising=False)
    monkeypatch.setitem(sys.modules, 'lvgl', mock.MagicMock())
    monkeypatch.setitem(sys.modules, 'passport', types.SimpleNamespace(IS_COLOR=request.param == 'color'))

    # In the order of the device: utils imports public_constants before main.py runs.
    public_constants = importlib.import_module('public_constants')
    constants = importlib.import_module('constants')
    return CHIP_SIZES[request.param], constants, public_constants


def test_flash_areas_do_not_overlap(layout):
    chip_size, constants, public_constants = layout
    areas = {
        'incoming PSBT': (public_constants.TXN_INPUT_OFFSET, public_constants.MAX_TXN_LEN),
        'signatures': (public_constants.TXN_OUTPUT_OFFSET, public_constants.MAX_TXN_LEN),
        'flash cache': (constants.FLASH_CACHE_START, constants.FLASH_CACHE_SIZE),
        'user settings': (constants.USER_SETTINGS_START, constants.USER_SETTINGS_SIZE),
    }

    # Which area each sector of the chip belongs to.
    owners = {}
    for area, (start, size) in areas.items():
        for address in range(start, start + size, constants.SPI_FLASH_SECTOR_SIZE):
            owner = owners.setdefault(address % chip_size, area)
            assert owner == area, f'{area} is on {owner} at {address % chip_size // KB}K'
    assert len(owners) * constants.SPI_FLASH_SECTOR_SIZE == chip_size


def test_psbt_areas_start_on_an_erase_block(layout):
    _, constants, public_constants = layout
    assert public_constants.TXN_INPUT_OFFSET % constants.SPI_FLASH_BLOCK_SIZE == 0
    assert public_constants.TXN_OUTPUT_OFFSET % constants.SPI_FLASH_BLOCK_SIZE == 0
