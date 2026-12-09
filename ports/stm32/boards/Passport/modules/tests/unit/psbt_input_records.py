# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A PSBT's input records are kept outside the heap, in mem.psbt_records(), which the
# camera writes over when it runs. Reading a large PSBT takes nothing from the heap for
# them, and each PSBT starts from empty records whatever the memory held. Once another
# PSBT has been read or the camera has run, using an older PSBT's record fails rather
# than reading what replaced it.

import gc
from uio import BytesIO
from ustruct import pack

import common
from passport import camera, mem
from psbt import psbtObject
from serializations import CTxOut, ser_compact_size, ser_string


def psbt_data(count):
    txins = b''.join(pack('<I', idx) + b'\x11' * 28 + pack('<I', 0) + b'\x00' + pack('<I', 0xffffffff)
                     for idx in range(count))
    txout = CTxOut(1000, b'\x00\x14' + b'\x22' * 20)
    txn = (pack('<i', 2) + ser_compact_size(count) + txins + b'\x01' + txout.serialize() +
           pack('<I', 0))
    data = b'psbt\xff' + ser_string(b'\x00') + ser_string(txn) + b'\x00'
    # An empty map for each input, then the output's.
    return data + b'\x00' * count + b'\x00'


def fails(step, why):
    try:
        step()
    except RuntimeError as e:
        assert str(e) == 'Input records ' + why, str(e)
        return True
    return False


original = common.settings
try:
    common.settings = {}

    # 1500 inputs' records are 24 KB; the rest of what reading the PSBT keeps is a few
    # objects, whatever the input count.
    data = BytesIO(psbt_data(1500))
    gc.collect()
    free = gc.mem_free()
    psbt = psbtObject.read_psbt(data)
    gc.collect()
    held = free - gc.mem_free()
    assert psbt.num_inputs == 1500
    assert held < 8 * 1024, held
    del psbt, data

    # Whatever the memory held, a new PSBT's records are empty.
    records = mem.psbt_records()
    for i in range(len(records)):
        records[i] = 0x5a
    data = psbt_data(3)
    psbt = psbtObject.read_psbt(BytesIO(data))
    table = psbt.inputs
    for idx in range(3):
        assert table.get_amount(idx) is None
        assert table.get_sig(idx) == (0, None)
        assert not table.get_flag(idx, 0xff)
        assert data[table.get_pos(idx)] == 0
    table.set_amount(1, 5000)
    assert table.get_amount(1) == 5000

    # The next PSBT read takes the records over.
    psbt = psbtObject.read_psbt(BytesIO(data))
    assert fails(lambda: table.get_amount(1), 'taken by another PSBT')
    assert fails(lambda: table.set_amount(1, 5000), 'taken by another PSBT')
    table = psbt.inputs
    assert table.get_amount(1) is None
    table.set_amount(1, 5000)

    # While the camera is on, its framebuffer isn't lent out. Once it has run, the
    # records it may have written over can't be used.
    camera.enable()
    try:
        try:
            mem.psbt_records()
            assert False, 'records lent while the camera is on'
        except RuntimeError as e:
            assert str(e) == 'camera in use', str(e)
    finally:
        camera.disable()
    assert fails(lambda: table.get_amount(1), 'lost to the camera')
    assert fails(lambda: table.set_amount(1, 5000), 'lost to the camera')

    # The next PSBT has the records to itself again.
    psbt = psbtObject.read_psbt(BytesIO(data))
    assert psbt.inputs.get_amount(1) is None
finally:
    common.settings = original

return_value.write(b'OK')
