# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# qalog.py - QA builds only: append what each page shows, the key that closed it, and
# each flow's start and end to 0qa1221/qa-log.txt on the microSD card, so a QA run can
# be checked from the card. Seed words, PINs, passphrases and backup codes are never
# written: only status and long-text pages log their text, and only simple results
# (yes/no, numbers, picked file names) are logged.

_DIR = '0qa1221'
_FILE = 'qa-log.txt'
_MAX_BUF = 6000
_MAX_TEXT = 700

_buf = []
_buf_len = 0
_seq = 0
_started = False

# While a page is timed: how many redraws took over 3 ms, their total and longest (ms).
timing = None

# The card slot is busy while a flow holds it: flushing then would unmount it under them.
card_depth = 0

# 0qa1221/hold.txt on the card: '<fix> <first> <step> [<longest> <down>]'. Once a transaction's
# checks end, the review has <first> bytes less, and <step> more with every transaction opened.
# With <longest>, no free piece is longer than that, and <down> bytes less with every
# transaction. With <fix> 0 the registered wallet policies stay in memory, as before SFT-9276.
_hold = None
_held = None
_holds = 0

# Free memory and the longest free piece when log_heap() last measured them.
_last_free = 0
_last_longest = 0

# A transaction whose file name has 'without-fix' in it keeps the policies, as with <fix> 0.
_without_fix = False


def _mask(text):
    # Long letter-and-digit runs are addresses, keys or hashes: keep both ends only.
    out = []
    run = []

    def end_run():
        if len(run) >= 25:
            out.append(''.join(run[:8]) + '..' + ''.join(run[-6:]))
        elif run:
            # One piece per run: a list entry per letter needs a large block.
            out.append(''.join(run))
        run.clear()

    for ch in text:
        if ('0' <= ch <= '9') or ('a' <= ch <= 'z') or ('A' <= ch <= 'Z'):
            run.append(ch)
        else:
            end_run()
            out.append(ch)
    end_run()
    return ''.join(out)


def _clean(text):
    try:
        import stash
        passphrase = stash.get_passphrase()
        if passphrase:
            text = text.replace(passphrase, '<passphrase>')
    except Exception:
        pass
    if text.startswith('Passphrase:'):
        text = 'Passphrase: <hidden>'
    text = _mask(text)
    text = text.replace('\n', ' / ')
    if len(text) > _MAX_TEXT:
        text = text[:_MAX_TEXT] + '...'
    return text


def _context():
    try:
        import common
        import chains
        from utils import xfp2str, has_temporary_seed
        xfp = common.settings.get('xfp')
        import gc
        return 'chain={} xfp={}{} free={}'.format(chains.current_chain().ctype,
                                                  xfp2str(xfp) if xfp is not None else '-',
                                                  ' temp' if has_temporary_seed() else '', gc.mem_free())
    except Exception:
        return ''


def log(kind, msg=''):
    global _seq, _buf_len, _started
    try:
        if not _started:
            _started = True
            log('BOOT', 'qa-0102d build, ' + _context())
            _log_crash()
        _seq += 1
        import utime
        line = '{} {} {} {}\n'.format(_seq, utime.ticks_ms(), kind, msg)
        _buf.append(line)
        _buf_len += len(line)
        while _buf_len > _MAX_BUF and len(_buf) > 1:
            _buf_len -= len(_buf.pop(0))
    except Exception:
        pass


def _log_crash():
    # What qa_crash_save() in stm32_it.c kept in the RTC's backup registers.
    import passport
    if passport.IS_SIMULATOR:
        return
    import machine
    log('RESET', 'cause={}'.format(machine.reset_cause()))
    mem32 = machine.mem32
    mem32[0x580244f4] = mem32[0x580244f4] | 1 << 16
    mem32[0x58024800] = mem32[0x58024800] | 1 << 8
    regs = [mem32[0x58004050 + 4 * i] & 0xffffffff for i in range(32)]
    if regs[0] == 0x51445257:
        mem32[0x58004050] = 0
        name = ''
        for reg in regs[7:10]:
            for shift in (24, 16, 8, 0):
                if reg >> shift & 0xff:
                    name += chr(reg >> shift & 0xff)
        log('DRAW FATAL', 'kept: {}, {} bytes asked, free={}, after a collection={} largest={}, '
            'last measured free={} largest={}'.format(
                name or ('MemoryError' if regs[1] == 1 else 'another error'),
                regs[4], regs[2], regs[3], regs[10], regs[5], regs[6]))
        return
    if regs[0] != 0x51434841:
        return
    mem32[0x58004050] = 0
    log('CRASH', ' '.join('{:08x}'.format(reg) for reg in regs[1:]))


def keep_draw_error(e):
    # Redrawing failed and Passport restarts. There may be no memory left to write that to the
    # card, so it goes into the RTC's backup registers, and _log_crash() writes it after the
    # restart. Every address is a constant, which takes no memory.
    import gc
    import machine
    mem32 = machine.mem32
    mem32[0x580244f4] = mem32[0x580244f4] | 0x10000
    mem32[0x58024800] = mem32[0x58024800] | 0x100
    mem32[0x58004054] = 1 if isinstance(e, MemoryError) else 2
    mem32[0x58004058] = gc.mem_free()
    mem32[0x5800405c] = 0
    mem32[0x58004060] = 0
    mem32[0x58004064] = _last_free
    mem32[0x58004068] = _last_longest
    mem32[0x5800406c] = 0
    mem32[0x58004070] = 0
    mem32[0x58004074] = 0
    mem32[0x58004078] = 0
    mem32[0x58004050] = 0x51445257
    gc.collect()
    mem32[0x5800405c] = gc.mem_free()
    for word in str(e).split():
        if word.isdigit():
            mem32[0x58004060] = int(word)
    mem32[0x58004078] = _largest()
    name = type(e).__name__
    for i in range(min(len(name), 12)):
        at = 0x5800406c + (i & ~3)
        mem32[at] = mem32[at] | ord(name[i]) << (24 - 8 * (i & 3))


def hold_memory(psbt):
    global _held, _holds
    _held = None
    if _hold is None:
        several = psbt.policies is not None and len(psbt.policies) > 1
        if not _without_fix:
            psbt.policies = None
        # Measuring takes a moment, so only where it matters.
        if several:
            log_heap('before the review, unused policies {}'.format('kept' if _without_fix else 'released'))
        return
    try:
        fix, first, step, longest, down = ([int(word) for word in _hold.split()] + [0, 0])[:5]
        size = first + step * _holds
        longest = max(longest - down * _holds, 64) if longest else 0
        _holds += 1
        log_heap('fix={} before {} bytes are held, longest to be {}'.format(
            fix, size, longest or 'as it is'))
        flush()
        # Small pieces in a chain, so that they go into the gaps and need no long block.
        while size > 0:
            _held = (_held, bytearray(64))
            size -= 96
        if longest:
            split_memory(longest)
            log_heap('split, with every policy')
        # Last, so that the memory is the same up to here with and without the fix.
        if fix:
            psbt.policies = None
        log_heap('fix={} with them held'.format(fix))
        flush()
    except Exception as e:
        log('HOLD', repr(e))


def split_memory(longest):
    # Fill every long free piece with lists, then clear them. A list shrinks where it is, to 16
    # bytes, so that the piece ends up in shorter ones and nearly all of it is free again. The
    # shorter lists go into what the long ones leave at the end of a piece.
    global _held
    piece = longest * 4 // 5
    lists = None
    for size in (piece + 16, piece // 2, piece // 4):
        try:
            while True:
                lists = (lists, [None] * (size // 4))
        except MemoryError:
            pass
    each = lists
    while each:
        each[1].clear()
        each = each[0]
    _held = (_held, lists)


def _largest():
    # The largest block that can be allocated.
    low = 0
    high = 65536
    while high - low > 32:
        size = (low + high) // 2
        block = None
        try:
            block = bytearray(size)
            low = size
        except MemoryError:
            high = size
    return low


def log_heap(kind):
    # Free memory after a collection, and the largest block that can still be allocated.
    global _last_free, _last_longest
    try:
        import gc
        gc.collect()
        free = gc.mem_free()
        low = _largest()
        gc.collect()
        _last_free = free
        _last_longest = low
        log('HEAP', '{} free={} largest={}'.format(kind, free, low))
    except Exception as e:
        log('HEAP', '{} {}'.format(kind, repr(e)))


def log_exception(where, e):
    try:
        import sys
        import uio
        out = uio.StringIO()
        sys.print_exception(e, out)
        log('EXCEPTION', '{} {}'.format(where, out.getvalue().replace('\n', ' / ')[-600:]))
    except Exception:
        log('EXCEPTION', '{} {}'.format(where, repr(e)))


def start_timing():
    global timing
    timing = [0, 0, 0]


def add_time(ms):
    if timing is not None and ms > 3:
        timing[0] += 1
        timing[1] += ms
        timing[2] = max(timing[2], ms)


def end_timing(name):
    global timing
    if timing is not None:
        log('TIME', '{} redraws={} total={} ms longest={} ms'.format(name, *timing))
        timing = None


def has_circle(page):
    return getattr(page, 'show_spinner', False) or getattr(page, 'show_progress', False)


def start_circle():
    try:
        import common
        common.system.qa_draws()
    except Exception:
        pass


def end_circle(page):
    # How evenly the loading circle turned. With a percentage it only changes with it.
    try:
        import common
        draws, longest, at, slow, waited = common.system.qa_draws()
        log('CIRCLE', '{} redraws={} longest={} ms at {} ms, over 60 ms={}, panel wait={} ms{}'.format(
            text_of(page), draws, longest, at, slow, waited // 1000,
            ', percentage' if page.show_progress else ''))
    except Exception:
        pass


def text_of(page):
    text = getattr(page, 'text', None)
    if isinstance(text, (list, tuple)):
        text = ' | '.join(t for t in text if isinstance(t, str))
    try:
        return _clean(text) if isinstance(text, str) else None
    except MemoryError as e:
        log_heap('no memory for this text: {}'.format(e))
        return None


def result_of(page, result):
    if result is None or isinstance(result, (bool, int)):
        return repr(result)
    if 'FilePicker' in type(page).__name__ and isinstance(result, (tuple, list)) and result:
        return 'file ' + _clean(str(result[0]))
    return '<' + type(result).__name__ + '>'


def page_ended(page):
    # With a hold: what is left while the page is still on the screen.
    if _held is not None:
        log_heap('at the end of this page')


def flow_started(flow):
    log('FLOW+', '{} {}'.format(getattr(flow, 'name', type(flow).__name__), _context()))


def flow_ended(flow, result):
    global _held, _without_fix
    text = result_of(flow, result)
    log('FLOW-', '{} {}'.format(getattr(flow, 'name', type(flow).__name__), text))
    if text.startswith('file '):
        _without_fix = 'without-fix' in text
    if getattr(flow, 'name', None) == 'SignPsbtCommonFlow':
        _held = None


def flush():
    global _buf_len, _hold
    if not _buf or card_depth:
        return
    try:
        import passport
        import pyb
        if passport.IS_SIMULATOR or not pyb.SDCard().present():
            return
        import os
        from files import CardSlot
        with CardSlot() as card:
            folder = card.get_sd_root() + '/' + _DIR
            try:
                os.mkdir(folder)
            except OSError:
                pass
            with open(folder + '/' + _FILE, 'a') as fd:
                for line in _buf:
                    fd.write(line)
            try:
                with open(folder + '/hold.txt') as fd:
                    _hold = fd.read(40)
            except OSError:
                _hold = None
        _buf.clear()
        _buf_len = 0
    except Exception:
        pass
