# SPDX-FileCopyrightText: © 2021 Foundation Devices, Inc. <hello@foundation.xyz>
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Test the external settings module.

import common
import ujson

from ext_settings import ExtSettings, SettingsOutOfSpace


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
FLASH_SIZE = SLOT_START + (SLOT_SIZE * 2)
SLOTS = range(SLOT_START, FLASH_SIZE, SLOT_SIZE)

common.sf = MockFlash(FLASH_SIZE)

settings = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
names = ['\ube44\ud2b8\ucf54\uc778 \uae08\uace0', 'Multisig \u2018Vault\u2019']
settings.set('multisig', [{'name': name} for name in names])
settings.save()

loaded = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
loaded.load()
assert [entry['name'] for entry in loaded.get('multisig')] == names

# A payload that exactly fills the encoded data area must still round-trip.
common.sf = MockFlash(FLASH_SIZE)
exact = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
exact.current['value'] = ''
json_overhead = len(ujson.dumps(exact.current).encode('utf8'))
exact_value = 'x' * (exact.max_json_len - json_overhead)
exact.current['value'] = exact_value
exact.save()

loaded = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
loaded.load()
assert loaded.get('value') == exact_value

# An oversized payload must fail before selecting or writing a slot.
common.sf = MockFlash(FLASH_SIZE)
oversized = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
oversized.current['value'] = exact_value + 'x'

try:
    oversized.save()
except SettingsOutOfSpace:
    pass
else:
    raise RuntimeError('Oversized settings should fail before writing')

assert common.sf.data == bytearray(b'\xff' * FLASH_SIZE)

# Direct writes must also reject oversized data without changing flash or save state.
flash_before = bytes(common.sf.data)
pos_before = oversized.my_pos
slots_before = oversized.last_save_slots[:]
dirty_before = oversized.is_dirty
try:
    oversized.save_impl(SLOT_START, b'x' * (oversized.max_json_len + 1))
except SettingsOutOfSpace:
    pass
else:
    raise RuntimeError('Oversized direct writes should fail before writing')

assert common.sf.data == flash_before
assert oversized.my_pos == pos_before
assert oversized.last_save_slots == slots_before
assert oversized.is_dirty == dirty_before


# Saving writes the same JSON as ujson.dumps(), and saves a value with json_items()
# as a list of what it yields.
class Items:
    def json_items(self):
        for i in range(3):
            yield 'item %d' % i


common.sf = MockFlash(FLASH_SIZE)
nested = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
nested.current.update({'a': [1, {'b': None, 'c': True}], 't': ('x', 2.5), 'q': '"\u00e9\n'})
assert bytes(nested._serialize_current()) == ujson.dumps(nested.current).encode('utf8')
nested.current['items'] = Items()
nested.save()
loaded = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
loaded.load()
assert loaded.get('items') == ['item 0', 'item 1', 'item 2']
assert loaded.get('a') == [1, {'b': None, 'c': True}]
assert loaded.get('q') == '"\u00e9\n'


# The temporary seed is zeroed in place whenever the settings stop holding it.
def temporary_settings_with_seed():
    temp = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
    temp.enter_temporary_mode()
    seed = bytearray(range(1, 73))
    temp.set_volatile('temporary_seed', seed)
    assert temp.get('temporary_seed') is seed
    return temp, seed


ZEROED = bytearray(72)

# Leaving temporary mode, which every clear and cancel path does.
temp, seed = temporary_settings_with_seed()
other = bytearray(b'not key material')
temp.set_volatile('other', other)
temp.exit_temporary_mode()
assert seed == ZEROED
assert temp.get('temporary_seed') is None
# Other volatile values are dropped, not overwritten.
assert other == bytearray(b'not key material')

# Clearing the key while staying in temporary mode.
temp, seed = temporary_settings_with_seed()
temp.clear_volatile('temporary_seed')
assert seed == ZEROED
assert temp.get('temporary_seed') is None

# Replacing it zeroes the old buffer and keeps the new one.
temp, seed = temporary_settings_with_seed()
replacement = bytearray(b'\x55' * 72)
temp.set_volatile('temporary_seed', replacement)
assert seed == ZEROED
assert temp.get('temporary_seed') is replacement
assert replacement == bytearray(b'\x55' * 72)

# Setting the same buffer again must not zero it.
temp.set_volatile('temporary_seed', replacement)
assert replacement == bytearray(b'\x55' * 72)
temp.exit_temporary_mode()
assert replacement == ZEROED

# Leaving temporary mode without a seed is still fine.
temp = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
temp.enter_temporary_mode()
temp.exit_temporary_mode()
assert temp.get('temporary_seed') is None

# A temporary seed starts with the units and network in use, and its changes to them
# don't reach the main seed's.
temp = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
temp.set('units', 'sats')
temp.set_volatile('chain', 'TBTC')
temp.enter_temporary_mode()
assert temp.get('units') == 'sats' and temp.get('chain') == 'TBTC'
temp.set('units', 'btc')
temp.set_volatile('chain', 'BTC')
# Loading a seed over a temporary one keeps the units and network in use.
temp.enter_temporary_mode()
assert temp.get('units') == 'btc' and temp.get('chain') == 'BTC'
temp.exit_temporary_mode()
assert temp.get('units') == 'sats' and temp.get('chain') == 'TBTC'


# What the driver raises when its redundant reads never agree.
try:
    from foundation import flash
    flash.read(1 << 24, bytearray(1))
except Exception as e:
    FlashError = type(e)
assert FlashError.__name__ == 'FlashError'


class FailingFlash(MockFlash):
    # Raises FlashError for the reads fails() picks, and for every write if writes_fail.
    def __init__(self, size, fails=lambda address, length: False, writes_fail=False):
        super().__init__(size)
        self.fails = fails
        self.writes_fail = writes_fail

    def read(self, address, buf):
        if self.fails(address, len(buf)):
            raise FlashError('failed to read from SPI flash')
        super().read(address, buf)

    def write(self, address, buf):
        if self.writes_fail:
            raise FlashError('failed to write from SPI flash')
        super().write(address, buf)


def in_slot(slot, address):
    return slot <= address < slot + SLOT_SIZE


def load_with(fails):
    common.sf.fails = fails
    loaded = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
    loaded.load()
    return loaded


common.sf = FailingFlash(FLASH_SIZE)
writer = ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE)
for slot, revision, value in ((SLOTS[0], 1, 'older'), (SLOTS[1], 2, 'newer')):
    writer.current.update({'_revision': revision, 'value': value})
    writer.save_impl(slot, writer._serialize_current(), erase_old_pos=False)
saved = bytes(common.sf.data)

assert load_with(lambda address, length: False).get('value') == 'newer'

# A slot that can't be read is skipped, whether its first bytes or the rest fail.
assert load_with(lambda address, length: in_slot(SLOTS[1], address)).get('value') == 'older'
assert load_with(lambda address, length: in_slot(SLOTS[1], address) and length != 4).get('value') == 'older'

# With no slot readable the defaults are loaded, and nothing is written.
loaded = load_with(lambda address, length: True)
assert loaded.my_pos == 0
assert loaded.current == ExtSettings.default_values()
assert common.sf.data == saved

# A blank flash that can't be written to is still loaded.
common.sf = FailingFlash(FLASH_SIZE, writes_fail=True)
loaded = load_with(lambda address, length: False)
assert loaded.current == ExtSettings.default_values()

# Saving skips a slot that can't be read, whichever order the slots are tried in.
common.sf = FailingFlash(FLASH_SIZE, fails=lambda address, length: in_slot(SLOTS[0], address))
for _ in range(16):
    assert ExtSettings(slots=SLOTS, slot_size=SLOT_SIZE).find_spot() == SLOTS[1]

# With no blank slot, only a slot that was read is erased: sector-sized slots, so the erase shows.
SECTOR = 4096
SECTOR_SLOTS = range(SECTOR, 3 * SECTOR, SECTOR)
unreadable, readable = SECTOR_SLOTS


def full_flash(fails):
    flash = FailingFlash(3 * SECTOR, fails=fails)
    flash.data[SECTOR:] = b'\0' * (2 * SECTOR)
    return flash


for _ in range(16):
    common.sf = full_flash(lambda address, length: unreadable <= address < readable)
    assert ExtSettings(slots=SECTOR_SLOTS, slot_size=SECTOR).find_spot() == readable
    assert common.sf.data[unreadable:readable] == b'\0' * SECTOR
    assert common.sf.data[readable:] == b'\xff' * SECTOR

# When no slot can be read, the read failure is raised and nothing is erased.
common.sf = full_flash(lambda address, length: True)
try:
    ExtSettings(slots=SECTOR_SLOTS, slot_size=SECTOR).find_spot()
except FlashError:
    pass
else:
    raise RuntimeError('find_spot() should raise when no slot can be read')
assert common.sf.data[SECTOR:] == b'\0' * (2 * SECTOR)

# Saves leave older copies behind. erase_old_copies() erases them all, and keeps both
# copies of the last save.
OLD_COPY_SLOTS = range(SECTOR, 9 * SECTOR, SECTOR)


def used_slots():
    return {pos for pos in OLD_COPY_SLOTS if common.sf.data[pos:pos + SECTOR] != b'\xff' * SECTOR}


common.sf = MockFlash(9 * SECTOR)
settings = ExtSettings(slots=OLD_COPY_SLOTS, slot_size=SECTOR)
for i in range(3):
    settings.set('value', i)
    settings.save()
assert len(used_slots()) > 2

# With a temporary seed the main settings aren't touched.
used = used_slots()
settings.enter_temporary_mode()
settings.erase_old_copies()
settings.exit_temporary_mode()
assert used_slots() == used

settings.erase_old_copies()
assert used_slots() == set(settings.last_save_slots)

loaded = ExtSettings(slots=OLD_COPY_SLOTS, slot_size=SECTOR)
loaded.load()
assert loaded.get('value') == 2

# Before any save, only the copy that was loaded stays.
loaded.erase_old_copies()
assert used_slots() == {loaded.my_pos}

return_value.write(b'OK')
