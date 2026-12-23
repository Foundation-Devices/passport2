// SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
//
// SPDX-License-Identifier: GPL-3.0-or-later

// The little of MicroPython that the keypad driver uses.

#ifndef KEYPAD_TEST_PY_OBJ_H
#define KEYPAD_TEST_PY_OBJ_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>

#define STATIC static

typedef void* mp_obj_t;

static const int mp_const_none_obj;
static const int mp_const_true_obj;
static const int mp_const_false_obj;
#define mp_const_none ((mp_obj_t)&mp_const_none_obj)
#define mp_const_true ((mp_obj_t)&mp_const_true_obj)
#define mp_const_false ((mp_obj_t)&mp_const_false_obj)

#define MP_OBJ_NEW_SMALL_INT(value) ((mp_obj_t)(((uintptr_t)(value) << 1) | 1))
#define MP_OBJ_FROM_PTR(ptr) ((mp_obj_t)(ptr))
#define mp_obj_new_int_from_uint(value) MP_OBJ_NEW_SMALL_INT(value)
#define mp_obj_get_int(obj) ((intptr_t)(obj) >> 1)
#define mp_obj_is_true(obj) ((obj) == mp_const_true)

typedef struct _mp_obj_type_t mp_obj_type_t;

typedef struct _mp_obj_base_t {
    const mp_obj_type_t* type;
} mp_obj_base_t;

typedef struct _mp_rom_map_elem_t {
    const void* key;
    const void* value;
} mp_rom_map_elem_t;

typedef struct _mp_obj_dict_t {
    const mp_rom_map_elem_t* table;
} mp_obj_dict_t;

struct _mp_obj_type_t {
    mp_obj_base_t base;
    int           name;
    mp_obj_t (*make_new)(const mp_obj_type_t* type, size_t n_args, size_t n_kw, const mp_obj_t* args);
    const void* locals_dict;
};

static const mp_obj_type_t mp_type_type;

typedef struct _mp_obj_fun_builtin_fixed_t {
    mp_obj_t (*_1)(mp_obj_t);
    mp_obj_t (*_2)(mp_obj_t, mp_obj_t);
    mp_obj_t (*_3)(mp_obj_t, mp_obj_t, mp_obj_t);
} mp_obj_fun_builtin_fixed_t;

#define MP_DEFINE_CONST_FUN_OBJ_1(obj_name, fun_name) const mp_obj_fun_builtin_fixed_t obj_name = {._1 = fun_name}
#define MP_DEFINE_CONST_FUN_OBJ_2(obj_name, fun_name) const mp_obj_fun_builtin_fixed_t obj_name = {._2 = fun_name}
#define MP_DEFINE_CONST_FUN_OBJ_3(obj_name, fun_name) const mp_obj_fun_builtin_fixed_t obj_name = {._3 = fun_name}
#define MP_DEFINE_CONST_DICT(dict_name, table_name) const mp_obj_dict_t dict_name = {table_name}

#define MP_QSTR_Keypad 0
#define MP_ROM_QSTR(qstr) (#qstr)
#define MP_ROM_PTR(ptr) ((const void*)(ptr))

#define m_new_obj(type) ((type*)calloc(1, sizeof(type)))

#define MP_ERROR_TEXT(text) (text)
#define mp_raise_msg(type, text) abort()

static inline mp_obj_t mp_call_function_2(mp_obj_t fun, mp_obj_t arg1, mp_obj_t arg2) {
    (void)fun;
    (void)arg1;
    (void)arg2;
    return mp_const_none;
}

#endif
