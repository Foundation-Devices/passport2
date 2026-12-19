// SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
//
// SPDX-License-Identifier: GPL-3.0-or-later

// The read callback's object, which the test does not use.

#ifndef KEYPAD_TEST_COMMON_H
#define KEYPAD_TEST_COMMON_H

typedef void (*mp_ptr_fun_t)(void);

#define PTR_OBJ(ptr_global) ptr_global##_obj
#define DEFINE_PTR_OBJ(ptr_global) STATIC const mp_ptr_fun_t PTR_OBJ(ptr_global) = (mp_ptr_fun_t)ptr_global

#endif
