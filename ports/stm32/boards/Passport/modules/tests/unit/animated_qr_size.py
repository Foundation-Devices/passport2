# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# An animated QR code keeps the size of its first frame. Its parts get longer as their
# number goes up, and with this length on the largest size, part 10 is the first that
# doesn't fit the QR code version of part 1. The parts are longer on the device: the
# encoder leaves room for the largest usize, which has fewer digits in 32 bits.

import common
import lvgl as lv
from display import Display
from data_codecs.qr_factory import make_qr_encoder
from data_codecs.qr_type import QRType
from foundation import ur
from pages import ShowQRPage
from views.qrcode import alphanumeric_capacity_by_version

# Past parts 10 and 24, where the parts get longer.
FRAMES = 25


class Settings:
    def get(self, key, default=None):
        return 2 if key == 'last_qr_size_idx' else default

    def set(self, key, value):
        pass

    def clear_volatile(self, key):
        pass


class UI:
    active_card_idx = 0

    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        pass


def show(qr_data):
    page = ShowQRPage(qr_type=QRType.UR2, qr_data=qr_data)
    page.mount(parent)
    parent.update_layout()
    # Without the page's timer: the test draws each frame.
    page.is_attached = lambda: True
    return page


saved = (common.ui, common.settings)
Display()
common.ui, common.settings = UI(), Settings()
parent = lv.obj(lv.scr_act())
parent.set_size(220, 229)
try:
    psbt = bytes(420)

    # The parts do outgrow the first one's version.
    encoder = make_qr_encoder(QRType.UR2)
    encoder.encode(ur.new_psbt(psbt), max_fragment_len=535)
    parts = [encoder.next_part() for _ in range(FRAMES)]
    lengths = [len(part) for part in parts]
    assert lengths[0] <= alphanumeric_capacity_by_version[9] < lengths[9], lengths
    assert max(lengths) <= encoder.max_part_len(parts[0])

    # The page draws every part at the size of the first.
    page = show(ur.new_psbt(psbt))
    page.update()
    version = page.qrcode.lvgl_root.get_last_version()
    num_modules = page.qrcode.num_modules
    for _ in range(FRAMES - 1):
        page.update()
        assert page.qrcode.lvgl_root.get_last_version() == version
        assert page.qrcode.num_modules == num_modules
    page.unmount()

    # Parts are numbered, and get longer, even when the data fits in one.
    encoder = make_qr_encoder(QRType.UR2)
    encoder.encode(ur.new_bytes(bytes(20)), max_fragment_len=224)
    parts = [encoder.next_part() for _ in range(FRAMES)]
    lengths = [len(part) for part in parts]
    assert lengths[0] < max(lengths) <= encoder.max_part_len(parts[0]), lengths
finally:
    parent.delete()
    common.ui, common.settings = saved

return_value.write(b'OK')
