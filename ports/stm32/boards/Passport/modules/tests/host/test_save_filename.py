# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: a file saved to microSD gets a name FAT accepts, and never the name of a file already there."""

import runpy
import sys
import types
from pathlib import Path

import pytest


MODULES = Path(__file__).resolve().parents[2]


@pytest.fixture
def files(monkeypatch):
    stubs = {
        'passport': types.SimpleNamespace(),
        'pyb': types.SimpleNamespace(),
        'utime': types.SimpleNamespace(),
        'uerrno': types.SimpleNamespace(ENODEV=19, ENOENT=2),
        'uos': types.SimpleNamespace(ilistdir=None),
    }
    for name, stub in stubs.items():
        monkeypatch.setitem(sys.modules, name, stub)
    return types.SimpleNamespace(**runpy.run_path(str(MODULES / 'files.py')))


def pick(files, filename, existing):
    sys.modules['uos'].ilistdir = lambda path: iter([(name, 0x8000, 0, 0) for name in existing])
    slot = files.CardSlot()
    slot.active = True
    full_path, name = slot.pick_filename(filename, '/sd/keys')
    assert full_path == '/sd/keys' + name
    return name.lstrip('/')


@pytest.mark.parametrize('filename, existing, picked', [
    ('backup.7z', [], 'backup-001.7z'),
    # The next number after the highest, though 002 is free.
    ('backup.7z', ['backup-001.7z', 'backup-003.7z'], 'backup-004.7z'),
    ('backup.7z', ['backup-999.7z'], 'backup-1000.7z'),
    # FAT ignores case, so key-001.txt would replace Key-001.txt.
    ('Nostr-key.txt', ['Nostr-Key-001.txt'], 'Nostr-key-002.txt'),
    ('tx-part.psbt', ['TX-PART-001.PSBT'], 'tx-part-002.psbt'),
    # These characters are special in a regular expression.
    ('a+b-multisig.txt', ['a+b-multisig-001.txt'], 'a+b-multisig-002.txt'),
    ('tx_(1)-part.psbt', ['tx_(1)-part-001.psbt'], 'tx_(1)-part-002.psbt'),
    ('[2of3.txt', [], '[2of3-001.txt'),
    ('Vault{2,1}.txt', ['Vault{2,1}-001.txt'], 'Vault{2,1}-002.txt'),
    # Other files don't count.
    ('key.txt', ['key.txt', 'key-.txt', 'key-new.txt', 'key-007.txt.bak', 'my-key-008.txt', 'key-009-txt', 'k.txt',
                 'key-two-010.txt'], 'key-001.txt'),
])
def test_a_new_file_never_replaces_an_old_one(files, filename, existing, picked):
    name = pick(files, filename, existing)

    assert name == picked
    assert name.lower() not in [other.lower() for other in existing]


@pytest.mark.parametrize('filename, saved_as', [
    ('Nostr Key-Savings 2026.txt', 'Nostr_Key-Savings_2026.txt'),
    ('Seed-2/3 *new*.txt', 'Seed-2_3__new_.txt'),
    ('a"b:c<d>e?f\\g|h.txt', 'a_b_c_d_e_f_g_h.txt'),
    ("#1 it's a+b (2) [x] {y}.txt", "#1_it's_a+b_(2)_[x]_{y}.txt"),
])
def test_characters_fat_refuses_become_underscores(files, monkeypatch, filename, saved_as):
    class Flow:
        def __init__(self, initial_state=None, name=None):
            pass

    for name, stub in {
        'files': files,
        'flows': types.SimpleNamespace(Flow=Flow),
        'microns': types.SimpleNamespace(Checkmark=None),
        'utils': types.SimpleNamespace(bind=lambda *args: None, show_card_missing=None),
    }.items():
        monkeypatch.setitem(sys.modules, name, stub)
    flow_class = runpy.run_path(str(MODULES / 'flows/save_to_microsd_flow.py'))['SaveToMicroSDFlow']

    flow = flow_class(filename=filename, data='data')

    assert flow.filename == saved_as
    assert pick(files, flow.filename, []) == saved_as.replace('.txt', '-001.txt')
