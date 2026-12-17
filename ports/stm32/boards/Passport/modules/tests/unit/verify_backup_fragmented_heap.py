# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Verify Backup works on a heap that a long session has left in small pieces, with no
# free block as large as the backup.

import gc
import os

import backup_reader
import compat7z
from constants import BACKUP_FILE_HEADER
from errors import Error

PATH = 'verify-fragmented-heap.7z'
PASSWORD = '1111-2222-3333-4444-5555'
# About the size of a backup with a few keys and wallets.
CONTENTS = (BACKUP_FILE_HEADER + ''.join('setting.k%03d = "%s"\n' % (i, 'v' * 40) for i in range(100))).encode()


class CardSlot:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def fragment_heap(holes, hole_size):
    # Fill the heap, leaving its free memory only in holes of hole_size bytes that can't
    # merge: every other block of a run is freed.
    gc.collect()
    blocks = [None] * (2 * holes)
    for i in range(len(blocks)):
        blocks[i] = bytearray(hole_size)
    ballast = [None] * 100000
    n = 0
    size = 1 << 20
    while size >= 16:
        while n < len(ballast):
            try:
                ballast[n] = bytearray(size)
            except MemoryError:
                break
            n += 1
        size //= 2
    for i in range(0, len(blocks), 2):
        blocks[i] = None
    gc.collect()
    return ballast, blocks


def take_blocks(size):
    taken = []
    while True:
        try:
            taken.append(bytearray(size))
        except MemoryError:
            return taken


def fits(size):
    try:
        bytearray(size)
        return True
    except MemoryError:
        return False


original = (compat7z.urandom, backup_reader.CardSlot)
held = taken = None
try:
    compat7z.urandom = lambda length: bytes(range(length))
    backup_reader.CardSlot = CardSlot
    builder = compat7z.Builder(password=PASSWORD)
    builder.add_data(CONTENTS)
    prefix, footer = builder.save('passport-backup.txt')
    with open(PATH, 'wb') as f:
        f.write(prefix)
        f.write(builder.body)
        f.write(footer)
    builder = prefix = footer = None

    # The first run also imports what verifying needs.
    assert backup_reader.verify_backup_file(PASSWORD, PATH) is None

    held = fragment_heap(64, 1024)
    # Garbage freed after the fill can leave a block the backup fits in: hold those too.
    taken = take_blocks(len(CONTENTS))
    assert not fits(len(CONTENTS))
    error = backup_reader.verify_backup_file(PASSWORD, PATH)
    held = taken = None
    gc.collect()
    assert error is None, error

    assert backup_reader.verify_backup_file('0000-0000-0000-0000-0000', PATH) is Error.INVALID_BACKUP_CODE
finally:
    held = taken = None
    compat7z.urandom, backup_reader.CardSlot = original
    try:
        os.remove(PATH)
    except OSError:
        pass

return_value.write(b'OK')
