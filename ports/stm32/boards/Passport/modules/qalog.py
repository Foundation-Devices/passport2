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
            log('BOOT', 'qa-0102 build, ' + _context())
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
    if regs[0] != 0x51434841:
        return
    mem32[0x58004050] = 0
    log('CRASH', ' '.join('{:08x}'.format(reg) for reg in regs[1:]))


def log_heap(kind):
    # Free memory after a collection, and the largest block that can still be allocated.
    try:
        import gc
        gc.collect()
        free = gc.mem_free()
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
        block = None
        gc.collect()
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


def flow_started(flow):
    log('FLOW+', '{} {}'.format(getattr(flow, 'name', type(flow).__name__), _context()))


def flow_ended(flow, result):
    log('FLOW-', '{} {}'.format(getattr(flow, 'name', type(flow).__name__), result_of(flow, result)))


def flush():
    global _buf_len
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
        _buf.clear()
        _buf_len = 0
    except Exception:
        pass
