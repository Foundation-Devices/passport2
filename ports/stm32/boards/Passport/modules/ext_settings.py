# SPDX-FileCopyrightText: © 2021 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# SPDX-FileCopyrightText: 2018 Coinkite, Inc. <coldcardwallet.com>
# SPDX-License-Identifier: GPL-3.0-only
#
# (c) Copyright 2018 by Coinkite Inc. This file is part of Coldcard <coldcardwallet.com>
# and is covered by GPLv3 license found in COPYING.
#
# ext_settings.py - Similar to settings, but in external flash and can have a secondary backup
#                   Two instances are used for external user settings in Gen 1.2, and flash cache
#                   in Gen 1 and Gen 1.2 (but at different memory locations)
#
# Notes:
# - Multiple slots are available which we rotate through randomly for flash wear leveling
# - All data is encrypted with an AES encryption key is derived from actual wallet secret
# - A 32-byte SHA is appended to the end of each slot as a checksum

import os
import ujson
import trezorcrypto
import ustruct
import gc
from sffile import SFFile, wait_done
from utils import to_str, call_later_ms
from constants import SPI_FLASH_SECTOR_SIZE
from passport import mem
from public_constants import DEVICE_SETTINGS

# Volatile values holding key material, zeroed whenever they are cleared,
# replaced or dropped. blank_object() overwrites in place, so only list values
# the settings own outright: a buffer created for the setting and not shared.
SECRET_VOLATILE_KEYS = ('temporary_seed',)

# Accounts, multisig wallets and wallet policies share the user settings' one record.
SETTINGS_FULL = 'Settings storage is full, so changes can\'t be saved. ' \
    'To make room, delete an account, a multisig wallet or a wallet policy.'


class SettingsOutOfSpace(RuntimeError):
    pass


class _JSONWriter:
    # Writes the same JSON as ujson.dumps() into a fixed buffer, one value at a time.
    # The text can be several KB, and after a big transaction the heap may have that
    # much free but in no single block.
    #
    # Besides what ujson handles, a value can be an object with json_items(), saved
    # as a list of what that yields: storage that isn't a list of objects.
    def __init__(self, buf, limit):
        self.buf = buf
        self.limit = limit
        self.pos = 0

    def write(self, data):
        end = self.pos + len(data)
        if end > self.limit:
            raise SettingsOutOfSpace('JSON data is larger than {} bytes.'.format(self.limit))
        self.buf[self.pos:end] = data
        self.pos = end

    def value(self, v):
        if isinstance(v, dict):
            self.write(b'{')
            first = True
            for k, item in v.items():
                if not first:
                    self.write(b', ')
                first = False
                self.write(ujson.dumps(k).encode('utf8'))
                self.write(b': ')
                self.value(item)
            self.write(b'}')
        elif isinstance(v, (list, tuple)) or hasattr(v, 'json_items'):
            self.write(b'[')
            first = True
            for item in (v if isinstance(v, (list, tuple)) else v.json_items()):
                if not first:
                    self.write(b', ')
                first = False
                self.value(item)
            self.write(b']')
        else:
            self.write(ujson.dumps(v).encode('utf8'))


class ExtSettings:
    """Settings stored in external flash, with a secondary backup"""

    # The 'name' is for developer use only (e.g., debugging)
    def __init__(self, slots=None, slot_size=0, loop=None, name=None):
        self.slots = slots
        self.slot_size = slot_size
        self.loop = loop
        self.name = name
        self.max_json_len = self.slot_size - 32  # Checksum size

        self.is_dirty = 0
        self.my_pos = 0
        self.aes_key = b'\0' * 32
        self.current = self.default_values()
        self.overrides = {}     # volatile overide values
        self.last_save_slots = [-1, -1]
        self.temporary_mode = False
        self.temporary_settings = {}
        self.temporary_overrides = {}

        # Not loaded here: the caller sets the key first, if it uses one, then calls load().

    def get_aes(self, pos):
        # Build AES key for en/decrypt of specific block.
        # Include the slot number as part of the initial counter (CTR)
        return trezorcrypto.aes(trezorcrypto.aes.CTR, self.aes_key, ustruct.pack('<4I', 4, 3, 2, pos))

    def set_key(self, new_secret):
        # hash up the secret... without decoding it or similar
        assert len(new_secret) >= 32

        s = trezorcrypto.sha256(new_secret)

        for round in range(5):
            s.update('pad')

            s = trezorcrypto.sha256(s.digest())

        self.aes_key = s.digest()

    def load(self):
        # Search all slots for any we can read, decrypt that,
        # and pick the newest one (in unlikely case of dups)
        from common import sf

        # reset
        self.current.clear()
        self.overrides.clear()
        self.my_pos = 0
        self.is_dirty = 0

        # 4k, but last 32 bytes are a SHA (itself encrypted)

        buf = bytearray(4)
        empty = 0
        for pos in self.slots:
            # print('pos={}'.format(pos))
            gc.collect()

            try:
                sf.read(pos, buf)
            except Exception:
                # A slot the flash can't read is skipped, like one that doesn't decrypt.
                continue

            if buf[0] == buf[1] == buf[2] == buf[3] == 0xff:
                # print('probably an empty page')
                # erased (probably)
                empty += 1
                continue

            # check if first 2 bytes makes sense for JSON
            aes = self.get_aes(pos)
            chk = aes.decrypt(b'{"')

            if chk != buf[0:2]:
                # print('Doesn\'t look like JSON')
                # doesn't look like JSON meant for me
                continue

            # probably good, read it
            aes = self.get_aes(pos)

            chk = trezorcrypto.sha256()
            expect = None

            try:
                with SFFile(pos, length=self.slot_size, pre_erased=True) as fd:
                    for i in range(self.slot_size / 32):
                        enc = fd.read(32)
                        b = aes.decrypt(enc)

                        # print('i={}: {}'.format(i, bytes_to_hex_str(b)))
                        if i != (self.slot_size / 32 - 1):
                            mem.ext_settings_buf[i * 32:(i * 32) + 32] = b
                            chk.update(b)
                        else:
                            expect = b

                # verify checksum in last 32 bytes
                actual = chk.digest()
                # print('  Expected: {}'.format(expect))
                # print('  Actual:   {}'.format(actual))
                if expect != actual:
                    # print('ERROR: Checksum doesn\'t match!')
                    # TODO: Probably want to erase this sector
                    continue

                # loads() parses the buffer in place; BytesIO() would copy it onto the heap.
                d = ujson.loads(mem.ext_settings_buf)
            except BaseException:
                # One in 65k or so chance to come here w/ garbage decoded, so
                # not an error.
                continue

            _revision = d.get('_revision', 0)
            # print('Candidate _revision={}'.format(_revision))
            # print('Last candidate _revision={}'.format(self.current.get('_revision', -1)))
            if _revision > self.current.get('_revision', -1):
                # print('Possible winner: _revision={}'.format(_revision))
                # print('data={}'.format(d))
                # likely winner
                self.current = d
                self.my_pos = pos
                # print("ext_settings: data @ %d w/ _revision=%d" % (pos, _revision))
            # else:
            #     print('Cleaning up stale data')
            #     # stale data seen; clean it up.
            #     assert self.current['_revision'] > 0
            #     # print("ext_settings: cleanup @ %d" % pos)
            #     self.erase_cache_entry(pos)

        # Do some memory cleanup after loading to prevent fragmentation
        gc.collect()

        # done, if we found something
        if self.my_pos:
            # print('{}: ExtSettings Load successful!: current={}'.format(to_str(self.current), self.name))
            return

        # print('{}: Nothing found...fall back to defaults'.format(self.name))
        # nothing found.
        self.my_pos = 0
        self.current = self.default_values()
        self.overrides.clear()

        if empty == len(self.slots):
            # Whole thing is blank. Bad for plausible deniability. Write 3 slots
            # with garbage. They will be wasted space until it fills.
            blks = list(self.slots)
            trezorcrypto.random.shuffle(blks)

            h = trezorcrypto.random.bytes(256)
            try:
                for pos in blks[0:3]:
                    for i in range(0, self.slot_size, 256):
                        sf.wait_done()
                        sf.write(pos + i, h)
            except Exception:
                # The garbage is only for deniability; the settings are loaded without it.
                pass

    def get(self, kn, default=None):
        if self.in_overrides(kn):
            return self.get_from_overrides(kn, default)
        else:
            # Special case for xfp and xpub -- make sure they exist and create if not
            if not self.in_current(kn):
                if kn == 'root_xfp' and self.in_current('xfp'):
                    return self.get_from_current('xfp', default)
                if kn == 'xfp' or kn == 'xpub' or kn == 'root_xfp':
                    try:
                        # Update xpub/xfp in settings after creating new wallet
                        import stash
                        from common import system

                        # system.show_busy_bar()
                        with stash.SensitiveValues() as sv:
                            sv.capture_xpub()
                    except Exception as e:
                        # print('ERROR: Cannot create xfp/xpub: e={}'.format(e))
                        # We tried to create it, but if creation fails, just let the caller handle the error
                        pass
                    finally:
                        # system.hide_busy_bar()
                        # These are overrides, so return them from there
                        return self.get_from_overrides(kn, default)

            return self.get_from_current(kn, default)

    def changed(self):
        self.is_dirty += 1
        if self.is_dirty < 2 and self.loop:
            call_later_ms(250, self.write_out())

    def set(self, kn, v, permanent=False):
        # print('set({}, {}'.format(kn, v))
        if (not self.temporary_mode or kn in DEVICE_SETTINGS) or permanent:
            self.current[kn] = v
            self.changed()
            return
        self.temporary_settings[kn] = v

    def replace(self, kn, v):
        # Like set(), for a value that saves the same as the one held, such as a compact
        # form of what was loaded, so there is nothing to write.
        if not self.temporary_mode or kn in DEVICE_SETTINGS:
            self.current[kn] = v
        else:
            self.temporary_settings[kn] = v

    def get_from_current(self, kn, default):
        if not self.temporary_mode or kn in DEVICE_SETTINGS:
            return self.current.get(kn, default)
        return self.temporary_settings.get(kn, default)

    def get_from_overrides(self, kn, default):
        if not self.temporary_mode or kn in DEVICE_SETTINGS:
            return self.overrides.get(kn, default)
        return self.temporary_overrides.get(kn, default)

    @staticmethod
    def _blank_secret(overrides, kn, keep=None):
        if kn not in SECRET_VOLATILE_KEYS:
            return
        value = overrides.get(kn)
        if value is not None and value is not keep:
            from stash import blank_object
            blank_object(value)

    def set_volatile(self, kn, v):
        if not self.temporary_mode or kn in DEVICE_SETTINGS:
            self._blank_secret(self.overrides, kn, keep=v)
            self.overrides[kn] = v
            return
        self._blank_secret(self.temporary_overrides, kn, keep=v)
        self.temporary_overrides[kn] = v

    def in_current(self, kn):
        if not self.temporary_mode or kn in DEVICE_SETTINGS:
            return kn in self.current
        return kn in self.temporary_settings

    def in_overrides(self, kn):
        if not self.temporary_mode or kn in DEVICE_SETTINGS:
            return kn in self.overrides
        return kn in self.temporary_overrides

    def clear_volatile(self, kn):
        if not self.temporary_mode or kn in DEVICE_SETTINGS:
            if kn in self.overrides:
                self._blank_secret(self.overrides, kn)
                del self.overrides[kn]
            return
        if kn in self.temporary_overrides:
            self._blank_secret(self.temporary_overrides, kn)
            del self.temporary_overrides[kn]

    def remove(self, kn):
        # print('remove(\'{}\') called!'.format(kn))
        if self.in_current(kn):
            if not self.temporary_mode or kn in DEVICE_SETTINGS:
                self.current.pop(kn, None)
                self.changed()
                return
            self.temporary_settings.pop(kn, None)

    def remove_regex(self, pattern):
        import re
        pattern = re.compile(pattern)
        matches = []
        if self.temporary_mode:
            matches = [k for k in self.temporary_settings if pattern.search(k)]
        else:
            matches = [k for k in self.current if pattern.search(k)]
        for k in matches:
            self.remove(k)

    def clear(self):
        # print('clear() called!')
        # could be just:
        #       self.current = {}
        # but accomodating the simulator here
        if self.temporary_mode:
            rk = [k for k in self.temporary_settings if k[0] != '_']
            for k in rk:
                del self.temporary_settings[k]
        else:
            rk = [k for k in self.current if k[0] != '_']
            for k in rk:
                del self.current[k]

        self.changed()

    def reset(self):
        # print('xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx')
        # print(' RESET SETTINGS FLASH')
        # print('xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx')

        rev = self.current['_revision']
        self.current = self.default_values()
        self.overrides.clear()

        self.current['_revision'] = rev + 1
        self.changed()

    async def write_out(self):
        # delayed write handler
        if not self.is_dirty:
            # someone beat me to it
            return

        # Was sometimes running low on memory in this area: recover
        try:
            gc.collect()
            self.internal_save()
        except MemoryError:
            call_later_ms(250, self.write_out())
        except SettingsOutOfSpace:
            # Nothing was written. The next change tries again.
            self.is_dirty = 0
            from common import ui
            from pages import ErrorPage

            page = ui.get_active_page()
            await ErrorPage(text=SETTINGS_FULL).show()
            ui.pop_page(page)

    def find_spot(self, not_here=0):
        # search for a blank sector to use
        # - check randomly and pick first blank one (wear leveling, deniability)
        # - we will write and then erase old slot
        # - if "full", blow away a random one
        from common import sf

        # print('find_spot(): last_save_slots={}'.format(self.last_save_slots))
        options = [s for s in self.slots if s != not_here and s not in self.last_save_slots]
        trezorcrypto.random.shuffle(options)

        buf = bytearray(16)
        readable = []
        error = None
        for pos in options:
            try:
                sf.read(pos, buf)
            except Exception as e:
                error = e
                continue

            if set(buf) == {0xff}:
                # blank
                return pos
            readable.append(pos)

        # Only a slot that could be read is blown away.
        if not readable and error:
            raise error

        victim = readable[0]

        # Nowhere to write! (probably a bug because we have lots of slots)
        # ... so pick a random slot and kill what it had
        # print('ERROR: self.slots full? Picking random slot to blow away...victim={}'.format(victim))

        self.erase_cache_entry(victim)

        return victim

    def erase_cache_entry(self, start_pos):
        from common import sf
        # print('erase_cache_entry(): pos={}'.format(start_pos))
        wait_done(sf)
        for i in range(self.slot_size // SPI_FLASH_SECTOR_SIZE):
            addr = start_pos + (i * SPI_FLASH_SECTOR_SIZE)
            # print('{}: erasing addr={}'.format(self.name, addr))
            sf.sector_erase(addr)
            wait_done(sf)

    def erase_old_copies(self):
        # Each save leaves an older copy behind until its slot is reused. This erases every
        # slot but the ones the last save wrote.
        if self.temporary_mode:
            return

        for pos in self.slots:
            if pos != self.my_pos and pos not in self.last_save_slots:
                self.erase_cache_entry(pos)

    def erase_all(self):
        if self.temporary_mode:
            return

        for pos in self.slots:
            self.erase_cache_entry(pos)
        self.blank()

    def internal_save(self):
        # Make two saves in case one is corrupted. The second's revision can be a digit longer,
        # so check that one fits before writing either.
        rev = self.current.get('_revision', 1)
        self.current['_revision'] = rev + 2
        try:
            self._serialize_current()
        finally:
            self.current['_revision'] = rev
        self.do_save(erase_old_pos=True)
        self.do_save(erase_old_pos=False)

    def save(self, permanent=False):
        if self.temporary_mode and not permanent:
            return
        self.internal_save()

    def check_room(self, kn, v, spare):
        # Raises SettingsOutOfSpace unless spare bytes would be left once kn is saved as v.
        values = dict(self.temporary_settings if self.temporary_mode else self.current)
        values[kn] = v
        # As of the second write in internal_save(), whose revision can be a digit longer.
        values['_revision'] = values.get('_revision', 1) + 2
        _JSONWriter(mem.ext_settings_buf, self.max_json_len - spare).value(values)

    def save_value(self, kn, v):
        # Sets kn to v, a new object rather than the held one changed, and saves now. If the
        # settings no longer fit, kn keeps its value and USER_SETTINGS_FULL is returned.
        from errors import Error

        had, old, dirty = self.in_current(kn), self.get_from_current(kn, None), self.is_dirty
        self.set(kn, v)
        try:
            self.save()
        except SettingsOutOfSpace:
            if had:
                self.set(kn, old)
            else:
                self.remove(kn)
            # As before the change, so no background save rewrites the same settings.
            self.is_dirty = dirty
            return Error.USER_SETTINGS_FULL

    def do_save(self, erase_old_pos=True):
        # print('do_save({})'.format(erase_old_pos))
        # render as JSON, encrypt and write it.
        rev = self.current.get('_revision', 1)
        self.current['_revision'] = rev + 1
        try:
            data = self._serialize_current()
            pos = self.find_spot(self.my_pos)
        except BaseException:
            # Nothing was written at the new revision.
            self.current['_revision'] = rev
            raise
        self.save_impl(pos, data=data, erase_old_pos=erase_old_pos)

        # print('save(): pos={}'.format(pos))

    def _serialize_current(self):
        # Into the buffer load() reads through. Saves and loads never overlap.
        out = _JSONWriter(mem.ext_settings_buf, self.max_json_len)
        out.value(self.current)
        return memoryview(mem.ext_settings_buf)[0:out.pos]

    def save_impl(self, pos, data, erase_old_pos=True):
        pad_len = self.max_json_len - len(data)
        if pad_len < 0:
            raise SettingsOutOfSpace('JSON data is larger than {} bytes.'.format(self.max_json_len))

        aes = self.get_aes(pos)

        with SFFile(pos, pre_erased=True, max_size=self.slot_size) as fd:
            chk = trezorcrypto.sha256()

            # first the json data
            # print('pos: {}'.format(pos))
            # print('current: {}'.format(self.current))
            # print('data: {}'.format(bytes_to_hex_str(data)))

            # In pieces, so no copy of the whole text is made.
            for i in range(0, len(data), 256):
                piece = data[i:i + 256]
                fd.write(aes.encrypt(piece))
                chk.update(piece)

            # pad w/ zeros

            # print('pad_len={}'.format(pad_len))

            while pad_len > 0:
                here = min(32, pad_len)

                pad = bytes(here)
                fd.write(aes.encrypt(pad))
                chk.update(pad)
                # print('pad: {}'.format(bytes_to_hex_str(pad)))

                pad_len -= here

            # print('fd.tell()={}'.format(fd.tell()))

            digest = chk.digest()
            # print('Saving with digest={}'.format(digest))
            enc_digest = aes.encrypt(digest)
            # print('Encrypted digest={}'.format(enc_digest))
            fd.write(enc_digest)
            # print('fd.tell()={}  self.slot_size={}'.format(fd.tell(), self.slot_size))
            assert fd.tell() == self.slot_size

        # erase old copy of data for additional privacy
        if erase_old_pos and self.my_pos and self.my_pos != pos:
            self.erase_cache_entry(self.my_pos)

        self.my_pos = pos
        self.last_save_slots = [self.last_save_slots[-1], self.my_pos]
        self.is_dirty = 0

    def merge(self, prev):
        # take a dict of previous values and merge them into what we have
        self.current.update(prev)

    def blank(self):
        # erase current copy of values in flash cache; older ones may exist still
        # - use when clearing the seed value

        if self.my_pos:
            self.erase_cache_entry(self.my_pos)
            self.my_pos = 0

        # act blank too, just in case.
        self.current.clear()
        self.is_dirty = 0

    def enter_temporary_mode(self):

        # Avoid resetting temporary settings if already in temporary mode
        if self.temporary_mode:
            return

        # The temporary seed starts with the units and network in use
        units, chain = self.get('units'), self.get('chain')
        self.temporary_mode = True
        self.temporary_settings = self.default_values()
        if units is not None:
            self.set('units', units)
        if chain is not None:
            self.set_volatile('chain', chain)

    def exit_temporary_mode(self):
        for kn in SECRET_VOLATILE_KEYS:
            self._blank_secret(self.temporary_overrides, kn)
        self.temporary_mode = False
        self.temporary_settings = {}
        self.temporary_overrides = {}

    @staticmethod
    def default_values():
        # Please try to avoid defaults here... It's better to put into code
        # where value is used, and treat undefined as the default state.
        return dict(_revision=0, _schema=1)

# EOF
