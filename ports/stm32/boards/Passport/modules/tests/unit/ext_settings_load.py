# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Loading the settings picks the slot with the highest _revision among those that
# decrypt, match their checksum and parse. It parses the settings buffer in place, so
# they still load on a heap with no free block as large as that buffer.

import gc

import common
from ext_settings import ExtSettings
from passport import mem


class MockFlash:
    def __init__(self, size):
        self.data = bytearray(b'\xff' * size)

    def read(self, address, buf):
        buf[:] = self.data[address:address + len(buf)]

    def write(self, address, buf):
        for i in range(len(buf)):
            self.data[address + i] &= buf[i]

    def wait_done(self):
        pass

    def is_busy(self):
        return False

    def sector_erase(self, address):
        self.data[address:address + 4096] = b'\xff' * 4096


SLOT_SIZE = 512
SLOT_START = 4096
SLOTS = range(SLOT_START, SLOT_START + 8 * SLOT_SIZE, SLOT_SIZE)
NEWEST = {'_revision': 5, 'v': 'newest'}


def write_slot(pos, text):
    ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE).save_impl(pos, text, erase_old_pos=False)


def load():
    loaded = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
    loaded.load()
    return loaded.my_pos, loaded.current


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


original = common.sf
held = taken = None
try:
    common.sf = MockFlash(SLOT_START + len(SLOTS) * SLOT_SIZE)
    slot = list(SLOTS)
    write_slot(slot[0], b'{"_revision": 3, "v": "old"}')
    # A bit flipped in the JSON, which would still parse.
    bad = b'{"_revision": 7, "v": "bad checksum"}'
    write_slot(slot[1], bad)
    common.sf.data[slot[1] + bad.index(b'bad')] ^= 1
    write_slot(slot[2], b'{"_revision": 5, "v": "newest"}')
    # Matches its checksum, but isn't JSON.
    write_slot(slot[3], b'{"_revision": 9, "v": nope}')
    write_slot(slot[4], b'{"_revision": 4, "v": "older"}')
    common.sf.data[slot[5]:slot[5] + SLOT_SIZE] = bytes(range(256)) * 2
    # The last two slots stay erased.

    pos, current = load()
    assert pos == slot[2], pos
    assert current == NEWEST, current

    held = fragment_heap(64, 1024)
    # Garbage freed after the fill can leave a block the buffer fits in: hold those too.
    taken = take_blocks(len(mem.ext_settings_buf))
    assert not fits(len(mem.ext_settings_buf))
    pos, current = load()
    held = taken = None
    gc.collect()
    assert pos == slot[2], pos
    assert current == NEWEST, current
finally:
    held = taken = None
    common.sf = original

return_value.write(b'OK')
