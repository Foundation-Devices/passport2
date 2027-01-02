# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# SPDX-FileCopyrightText: 2018 Coinkite, Inc. <coldcardwallet.com>
# SPDX-License-Identifier: GPL-3.0-only
#
# (c) Copyright 2018 by Coinkite Inc. This file is part of Coldcard <coldcardwallet.com>
# and is covered by GPLv3 license found in COPYING.
#
# copy_psbt_to_external_flash_task.py - Tasks to copy a PSBT to external flash for signing

from public_constants import MAX_TXN_LEN


async def copy_psbt_to_external_flash_task(on_done, on_progress, data, offset):
    # A PSBT scanned from QR codes. Read in place: a large one may not fit on the heap twice.
    async def copy():
        psbt = memoryview(data)
        return await copy_psbt(bytes(psbt[0:10]), (psbt,), len(psbt), offset)

    await report(on_done, copy)


async def copy_psbt_file_to_external_flash_task(on_done, on_progress, filename, offset):
    # A PSBT file on microSD.
    from files import CardSlot

    def chunks(fd, buf):
        while True:
            n = fd.readinto(buf)
            if not n:
                return
            yield memoryview(buf)[0:n]

    async def copy():
        with CardSlot():
            with open(filename, 'rb') as fd:
                taste = fd.read(10)
                psbt_len = fd.seek(0, 2)
                fd.seek(0)
                # Not mem.tmp_buf: reading the file into it sometimes failed.
                return await copy_psbt(taste, chunks(fd, bytearray(1024)), psbt_len, offset)

    await report(on_done, copy)


async def report(on_done, copy):
    from errors import Error
    from files import CardMissingError

    # Report exactly once, whatever the PSBT holds: the caller waits on a
    # spinner until on_done() is called.
    try:
        result = await copy()
    except CardMissingError as e:
        import qalog
        qalog.log_exception('copy', e)
        qalog.log_heap('copy failed')
        result = (0, None, Error.MICROSD_CARD_MISSING)
    except Exception as e:
        import qalog
        qalog.log_exception('copy', e)
        qalog.log_heap('copy failed')
        result = (0, None, Error.PSBT_INVALID)

    await on_done(*result)


async def copy_psbt(taste, chunks, psbt_len, offset):
    # Copy the PSBT in chunks, psbt_len bytes starting with taste, into external SPI flash.
    # - accepts hex or base64 encoding, but binary prefered
    from sffile import SFFile
    from errors import Error
    from utils import HexStreamer, Base64Streamer, HexWriter, Base64Writer

    if psbt_len > MAX_TXN_LEN:
        return (0, None, Error.PSBT_TOO_LARGE)

    # determine encoding used, although we prefer binary
    if taste[0:5] == b'psbt\xff':
        decoder = None

        def output_encoder(x):
            return x
    elif taste[0:10] == b'70736274ff':
        decoder = HexStreamer()
        output_encoder = HexWriter
        psbt_len //= 2
    elif taste[0:6] == b'cHNidP':
        decoder = Base64Streamer()
        output_encoder = Base64Writer
        psbt_len = (psbt_len * 3 // 4) + 10
    else:
        return (0, None, Error.PSBT_INVALID)

    total = 0
    with SFFile(offset, max_size=psbt_len) as out:
        # blank flash
        await out.erase()

        for chunk in chunks:
            if not decoder:
                out.write(chunk)
                total += len(chunk)
            else:
                for here in decoder.more(chunk):
                    out.write(here)
                    total += len(here)

    if total > psbt_len:
        return (0, output_encoder, Error.PSBT_INVALID)

    # The estimate is too large for hex and base64 (whitespace, padding). Report the
    # length written, so the PSBT can be read back exactly.
    return (total, output_encoder, None)
