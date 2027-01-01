# SPDX-FileCopyrightText: © 2020 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# SPDX-FileCopyrightText: 2018 Coinkite, Inc. <coldcardwallet.com>
# SPDX-License-Identifier: GPL-3.0-only
#
# (c) Copyright 2018 by Coinkite Inc. This file is part of Coldcard <coldcardwallet.com>
# and is covered by GPLv3 license found in COPYING.
#
# sffile.py - file-like objects stored in SPI Flash
#
# - implements stream IO protoccol
# - does erasing for you
# - random read, sequential write
# - only a few of these are possible
# - the offset is the file name
# - last 64k of memory reserved for settings
#
import progress
import trezorcrypto
from uasyncio import sleep_ms

blksize = const(65536)

# Longer reads are put together from pieces.
LONG_READ = const(1024)


def PADOUT(n):
    # rounds up
    return (n + blksize - 1) & ~(blksize - 1)


def wait_done(sf):
    # Erasing a sector can take the chip 400 ms: keep a spinner turning (see progress.py).
    while sf.is_busy():
        progress.refresh()


class SFFile:
    def __init__(self, start, length=0, max_size=1, pre_erased=False):
        if not pre_erased:
            assert start % blksize == 0  # 'misaligned'
        self.start = start
        self.pos = 0
        self.length = length        # byte-wise length

        if max_size is not None:
            self.max_size = PADOUT(max_size) if not pre_erased else max_size
            self.readonly = False
            self.checksum = trezorcrypto.sha256()
        else:
            self.readonly = True

        from common import sf
        self.sf = sf

    def tell(self):
        # where are we?
        return self.pos

    def is_eof(self):
        # we are positioned at end of file
        return (self.pos >= self.length)

    def seek(self, offset, whence=0):
        # whence:
        #   0 -- start of stream (the default); offset should be zero or positive
        #   1 -- current stream position; offset may be negative
        #   2 -- end of stream; offset is usually negative
        # except no clipping; force their math to be right.

        if whence == 0:
            pass
        elif whence == 1:
            # move relative
            offset = self.pos + offset
        elif whence == 2:
            offset = self.length + offset
        else:
            raise ValueError(whence)

        assert 0 <= offset <= self.length  # "bad offset"
        self.pos = offset

    async def erase(self):
        # must be used by caller before writing any bytes
        assert not self.readonly
        assert self.length == 0  # 'already wrote?'

        for i in range(0, self.max_size, blksize):
            self.sf.block_erase(self.start + i)

            # expect block erase to take up to 2 seconds
            while self.sf.is_busy():
                await sleep_ms(50)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        return False

    def wait_writable(self):
        # TODO: Could add some timeout handling here.
        wait_done(self.sf)

    def write(self, b):
        # immediate write, no buffering
        assert not self.readonly
        assert self.pos == self.length  # "can only append"
        # "past end: %r" % [self.pos, len(b), self.max_size]
        assert self.pos + len(b) <= self.max_size

        left = len(b)

        # must perform page-aligned (256) writes, but can start
        # anywhere in the page, and can write just one byte
        sofar = 0

        while left:
            if (self.pos + sofar) % 256 != 0:
                # start is unaligned, do a partial write to align
                # , (sofar, (self.pos+sofar))       # can only happen on first page
                assert sofar == 0
                runt = min(left, 256 - (self.pos % 256))
                here = memoryview(b)[0:runt]
                assert len(here) == runt
            else:
                # write full pages, or final runt
                here = memoryview(b)[sofar:sofar + 256]
                assert 1 <= len(here) <= 256

            self.wait_writable()

            self.sf.write(self.start + self.pos + sofar, here)

            left -= len(here)
            sofar += len(here)
            self.checksum.update(here)

            # Long work that doesn't await reads and writes flash all the time: keep a
            # spinner turning through it (see progress.py).
            progress.refresh()

            assert left >= 0

        assert sofar == len(b)
        self.pos += sofar
        self.length = self.pos

        return sofar

    def read(self, ll=None):
        if ll == 0:
            return b''
        elif ll is None:
            ll = self.length - self.pos
        else:
            ll = min(ll, self.length - self.pos)

        if ll <= 0:
            # at EOF
            return b''

        if ll > LONG_READ:
            # Joined from small pieces, so that it takes one free block of its size, not two:
            # memory may not have two for a long OP_RETURN output.
            pieces = []
            for offset in range(0, ll, 256):
                piece = bytearray(min(256, ll - offset))
                self.sf.read(self.start + self.pos + offset, piece)
                pieces.append(bytes(piece))
            progress.refresh()
            self.pos += ll
            return b''.join(pieces)

        rv = bytearray(ll)
        self.sf.read(self.start + self.pos, rv)
        progress.refresh()

        self.pos += ll

        # altho tempting to return a bytearray (which we already have) many
        # callers expect return to be bytes and have those methods, like "find"
        return bytes(rv)

    def readinto(self, b):
        # limitation: this will read past end of file, but not tell the caller
        actual = min(self.length - self.pos, len(b))
        if actual <= 0:
            return 0

        self.sf.read(self.start + self.pos, b)
        progress.refresh()

        self.pos += actual

        return actual

    def close(self):
        pass


class SizerFile(SFFile):
    # looks like a file, but forgets everything except file position
    # - used to measure length of an output
    def __init__(self):
        self.pos = self.length = 0

    async def erase(self):
        return

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        return False

    def wait_writable(self):
        return

    def write(self, b):
        # immediate write, no buffering
        assert self.pos == self.length  # "can only append"

        here = len(b)

        self.pos += here
        self.length += here

        return here

    def read(self, ll=None):
        raise ValueError

    def readinto(self, b):
        raise ValueError

    def close(self):
        pass

# EOF
