// SPDX-FileCopyrightText: © 2020 Foundation Devices, Inc. <hello@foundation.xyz>
//
// SPDX-License-Identifier: GPL-3.0-or-later

#include <stdint.h>

#include "py/obj.h"
#include "py/objarray.h"
#include "py/binary.h"
#include "py/runtime.h"

#include "../../../../lib/lv_bindings/lvgl/lvgl.h"

#include "framebuffer.h"

/**
 * @brief Passport maximum supported QR version that can be rendered.
 *
 * @note Keep in sync with modfoundation.c QRCode class.
 */
#define PASSPORT_MAX_QR_VERSION (13)

/**
 * @brief Attribute used to allocate a static variable in the
 *        SRAM4 section.
 */
#define MP_SRAM4 __attribute__((section(".sram4")))

/**
 * @brief Attribute used to allocate a static variable in the
 *        SRAM4 section.
 */
#define MP_DTCM __attribute__((section(".dtcm")))

/**
 * @brief Create a compile-time bytearray by reference.
 *
 * Same behaviour as `mp_obj_new_bytearray_by_ref` (bytearray_at in Python side)
 * but statically allocated.
 *
 * @param obj The object name.
 * @param ptr The pointer to the data.
 * @param len The length of the data.
 */
#define MP_OBJ_BYTEARRAY_BY_REF(obj, ptr, ptr_len)  \
    mp_obj_array_t obj = {                          \
        .base = {&mp_type_bytearray},               \
        .typecode = BYTEARRAY_TYPECODE,             \
        .free = 0,                                  \
        .len = ptr_len,                             \
        .items = ptr,                               \
    }

/// package: passport.mem

/// psbt_output: bytearray
STATIC MP_DTCM uint8_t mod_passport_mem_psbt_output[26 * 1024];
STATIC MP_OBJ_BYTEARRAY_BY_REF(mod_passport_mem_psbt_output_obj,
                               mod_passport_mem_psbt_output,
                               sizeof(mod_passport_mem_psbt_output));

/// ext_settings_buf: bytearray
STATIC MP_SRAM4 uint8_t mod_passport_mem_ext_settings_buf[16 * 1024];
STATIC MP_OBJ_BYTEARRAY_BY_REF(mod_passport_mem_ext_settings_buf_obj,
                               mod_passport_mem_ext_settings_buf,
                               sizeof(mod_passport_mem_ext_settings_buf));

/// tmp_buf: bytearray
STATIC MP_SRAM4 uint8_t mod_passport_mem_tmp_buf[1024];
STATIC MP_OBJ_BYTEARRAY_BY_REF(mod_passport_mem_tmp_buf_obj,
                               mod_passport_mem_tmp_buf,
                               sizeof(mod_passport_mem_tmp_buf));
/// psbt_tmp256: bytearray
STATIC MP_SRAM4 uint8_t mod_passport_mem_psbt_tmp256[256];
STATIC MP_OBJ_BYTEARRAY_BY_REF(mod_passport_mem_psbt_tmp256_obj,
                               mod_passport_mem_psbt_tmp256,
                               sizeof(mod_passport_mem_psbt_tmp256));

/// psbt_outpoints: bytearray
///     The PSBT input check's table of the outpoints seen: a 2 KB bitmap, then 2 bytes
///     per input, for up to 1536 inputs, at least PSBT_MAX_INPUTS. Once a large PSBT's
///     inputs are read, the heap can have plenty free but no block of 256 bytes.
STATIC MP_SRAM4 uint8_t mod_passport_mem_psbt_outpoints[5 * 1024];
STATIC MP_OBJ_BYTEARRAY_BY_REF(mod_passport_mem_psbt_outpoints_obj,
                               mod_passport_mem_psbt_outpoints,
                               sizeof(mod_passport_mem_psbt_outpoints));

/// def psbt_records() -> bytearray:
///     """
///     24 KB for the PSBT's input records, 16 bytes per input, in the part of the camera's
///     framebuffer the display never uses. The heap would take them in many small
///     pieces, and once a large PSBT's are in place it can have plenty free but no block
///     of 256 bytes. They last until the camera next runs: see camera_uses().
///     """
STATIC mp_obj_t mod_passport_mem_psbt_records(void) {
    uint8_t* spare = framebuffer_spare();
    if (spare == NULL) {
        mp_raise_msg(&mp_type_RuntimeError, MP_ERROR_TEXT("camera in use"));
    }
    return mp_obj_new_bytearray_by_ref(FRAMEBUFFER_SPARE_SIZE, spare);
}
STATIC MP_DEFINE_CONST_FUN_OBJ_0(mod_passport_mem_psbt_records_obj, mod_passport_mem_psbt_records);

/// def camera_uses() -> int:
///     """
///     How many times the camera has been given its framebuffer. A change since
///     psbt_records() means the camera wrote over them.
///     """
STATIC mp_obj_t mod_passport_mem_camera_uses(void) {
    return mp_obj_new_int_from_uint(framebuffer_camera_uses());
}
STATIC MP_DEFINE_CONST_FUN_OBJ_0(mod_passport_mem_camera_uses_obj, mod_passport_mem_camera_uses);

/// fw_header: bytearray
///     The header of the firmware update being installed, kept for the whole update.
///     Late in a session the heap may have no free block of this size.
//
// Not in SRAM4: the header is read from microSD straight into this buffer, and the SD
// card's DMA can't write to SRAM4. Static memory outside a section is in AXI SRAM.
STATIC uint8_t mod_passport_mem_fw_header[2048] __attribute__((aligned(4)));
STATIC MP_OBJ_BYTEARRAY_BY_REF(mod_passport_mem_fw_header_obj,
                               mod_passport_mem_fw_header,
                               sizeof(mod_passport_mem_fw_header));

/// qrcode_buffer: bytearray
STATIC MP_SRAM4 uint8_t mod_passport_mem_qrcode_buffer[LV_QRCODE_IMG_BUF_SIZE(LCD_HOR_RES)];
STATIC MP_OBJ_BYTEARRAY_BY_REF(mod_passport_mem_passport_qrcode_buffer_obj,
                               mod_passport_mem_qrcode_buffer,
                               sizeof(mod_passport_mem_qrcode_buffer));

/// qrcode_modules_buffer: bytearray
///     The QR code on screen, then the scratch space it was made in.
STATIC MP_SRAM4 uint8_t mod_passport_mem_qrcode_modules_buffer[LV_QRCODE_MODULES_BUF_SIZE(PASSPORT_MAX_QR_VERSION)];
STATIC MP_OBJ_BYTEARRAY_BY_REF(mod_passport_mem_qrcode_modules_buffer_obj,
                               mod_passport_mem_qrcode_modules_buffer,
                               sizeof(mod_passport_mem_qrcode_modules_buffer));

/// def qrcode_buffer_clear() -> None:
///     """
///     Clear the QR code buffer
///
///     Sets all bytes to 0, except the color palette which is at the start of the buffer (4 * 2 bytes).
///     """
STATIC mp_obj_t mod_passport_mem_qrcode_buffer_clear(void)
{
    memset(mod_passport_mem_qrcode_buffer + (4 * 2), 0, sizeof(mod_passport_mem_qrcode_buffer) - (4 * 2));
    return mp_const_none;
}
STATIC MP_DEFINE_CONST_FUN_OBJ_0(mod_passport_mem_qrcode_buffer_clear_obj,
                                 mod_passport_mem_qrcode_buffer_clear);

STATIC const mp_rom_map_elem_t mod_passport_mem_globals_table[] = {
        {MP_ROM_QSTR(MP_QSTR_MAX_QR_VERSION), MP_ROM_INT(PASSPORT_MAX_QR_VERSION)},
        {MP_ROM_QSTR(MP_QSTR_psbt_output), MP_ROM_PTR(&mod_passport_mem_psbt_output_obj)},
        {MP_ROM_QSTR(MP_QSTR_ext_settings_buf), MP_ROM_PTR(&mod_passport_mem_ext_settings_buf_obj)},
        {MP_ROM_QSTR(MP_QSTR_tmp_buf), MP_ROM_PTR(&mod_passport_mem_tmp_buf_obj)},
        {MP_ROM_QSTR(MP_QSTR_psbt_tmp256), MP_ROM_PTR(&mod_passport_mem_psbt_tmp256_obj)},
        {MP_ROM_QSTR(MP_QSTR_psbt_outpoints), MP_ROM_PTR(&mod_passport_mem_psbt_outpoints_obj)},
        {MP_ROM_QSTR(MP_QSTR_psbt_records), MP_ROM_PTR(&mod_passport_mem_psbt_records_obj)},
        {MP_ROM_QSTR(MP_QSTR_camera_uses), MP_ROM_PTR(&mod_passport_mem_camera_uses_obj)},
        {MP_ROM_QSTR(MP_QSTR_fw_header), MP_ROM_PTR(&mod_passport_mem_fw_header_obj)},
        {MP_ROM_QSTR(MP_QSTR_qrcode_buffer), MP_ROM_PTR(&mod_passport_mem_passport_qrcode_buffer_obj)},
        {MP_ROM_QSTR(MP_QSTR_qrcode_modules_buffer), MP_ROM_PTR(&mod_passport_mem_qrcode_modules_buffer_obj)},
        {MP_ROM_QSTR(MP_QSTR_qrcode_buffer_clear), MP_ROM_PTR(&mod_passport_mem_qrcode_buffer_clear_obj)},
};
STATIC MP_DEFINE_CONST_DICT(mod_passport_mem_globals, mod_passport_mem_globals_table);

STATIC const mp_obj_module_t mod_passport_mem_module = {
        .base    = {&mp_type_module},
        .globals = (mp_obj_dict_t*)&mod_passport_mem_globals,
};
