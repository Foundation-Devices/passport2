# SPDX-FileCopyrightText: 2027 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The FATAL ERROR page shows on a heap that a long session has left in small pieces. With no
# free block as long as the traceback, it says that Passport ran out of memory and gives the
# error's last line. Otherwise it shows the whole traceback.

import gc

import common
import utils

ERROR = 'memory allocation failed, allocating 640 bytes'
LAST_LINE = 'MemoryError: ' + ERROR


class UI:
    text = None

    def set_cards(self, card_descs):
        self.text = card_descs[0]['args']['args']['text']

    def set_card_header(self, title=None, icon=None):
        pass


class Loop:
    def create_task(self, task):
        pass


def fail(depth):
    if depth:
        fail(depth - 1)
    raise MemoryError(ERROR)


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


def shown(error):
    common.ui.text = None
    utils.handle_fatal_error(error)
    return common.ui.text


saved = (common.ui, utils.get_event_loop, utils.save_error_log)
common.ui = UI()
utils.get_event_loop = Loop
utils.save_error_log = lambda msg, filename: False
held = taken = None
try:
    try:
        fail(40)
    except MemoryError as exc:
        error = exc

    text = shown(error)
    assert text.startswith('Traceback'), text
    assert text.count(' in fail\n') == 41, text
    assert text.endswith(LAST_LINE + '\n'), text
    size = len(text)
    text = None

    held = fragment_heap(64 * 1024 // 768, 768)
    # Garbage freed after the fill can leave a block the text fits in: hold those too.
    taken = take_blocks(size)
    assert size > 1024 and not fits(size), size
    text = shown(error)
    held = taken = None
    gc.collect()
    assert text == 'Passport ran out of memory. Restart Passport and try again.\n\n' + LAST_LINE, text
finally:
    held = taken = None
    common.ui, utils.get_event_loop, utils.save_error_log = saved

return_value.write(b'OK')
