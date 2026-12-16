// SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
//
// SPDX-License-Identifier: GPL-3.0-or-later

// The little of MicroPython that file-time.c and lib/timeutils use, with the
// integer sizes of the device: mp_int_t is 32 bits there, and the dates wrap
// as they do on Passport.

#ifndef FILE_TIME_TEST_PY_OBJ_H
#define FILE_TIME_TEST_PY_OBJ_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef int32_t mp_int_t;
typedef uint32_t mp_uint_t;

// An integer object is a pointer to its value, and None is NULL.
typedef const mp_int_t *mp_obj_t;
#define mp_const_none ((mp_obj_t)NULL)

#define STATIC static
#define MICROPY_EPOCH_IS_1970 (0)

static inline mp_int_t mp_obj_get_int_truncated(mp_obj_t obj) {
    return *obj;
}

#define MP_DEFINE_CONST_FUN_OBJ_1(obj_name, fun_name) mp_obj_t (*const obj_name)(mp_obj_t) = fun_name

#endif
