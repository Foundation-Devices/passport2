# SPDX-FileCopyrightText: © 2021 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

from passport import CONSTRAINED_STARTUP

MAX_QR_VERSION = 13


def _qr_get_module_size_for_version(version):
    return version * 4 + 17


def _qr_buffer_size_for_version(version):
    size = _qr_get_module_size_for_version(version)
    return (((size * size) + 7) // 8) + 1


def _alloc(ln):
    # These buffers live in statically allocated MCU memory on a real Passport,
    # rather than in the MicroPython garbage-collected heap.
    return bytearray(1 if CONSTRAINED_STARTUP else ln)


psbt_output = _alloc(26 * 1024)
ext_settings_buf = _alloc(16 * 1024)
tmp_buf = _alloc(1024)
psbt_tmp256 = _alloc(256)
psbt_outpoints = _alloc(5 * 1024)
fw_header = _alloc(2048)
qrcode_buffer = _alloc(240 * 240)
qrcode_modules_buffer = _alloc(_qr_buffer_size_for_version(MAX_QR_VERSION))


def qrcode_buffer_clear():
    global qrcode_buffer
    qrcode_buffer[2 * 4:] = b'\x00' * (240 * 240)
