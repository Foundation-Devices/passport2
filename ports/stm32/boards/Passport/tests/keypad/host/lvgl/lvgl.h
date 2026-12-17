// SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
//
// SPDX-License-Identifier: GPL-3.0-or-later

// The little of LVGL that the keypad driver uses.

#ifndef KEYPAD_TEST_LVGL_H
#define KEYPAD_TEST_LVGL_H

#include <stdint.h>

enum {
    LV_KEY_BACKSPACE = 8,
    LV_KEY_ENTER     = 10,
    LV_KEY_UP        = 17,
    LV_KEY_DOWN      = 18,
    LV_KEY_RIGHT     = 19,
    LV_KEY_LEFT      = 20,
    LV_KEY_ESC       = 27,
};

typedef enum {
    LV_INDEV_STATE_RELEASED = 0,
    LV_INDEV_STATE_PRESSED,
} lv_indev_state_t;

typedef struct _lv_indev_data_t {
    uint32_t         key;
    lv_indev_state_t state;
} lv_indev_data_t;

typedef struct _lv_indev_drv_t lv_indev_drv_t;
typedef struct _lv_timer_t     lv_timer_t;
typedef void (*lv_timer_cb_t)(lv_timer_t* timer);

lv_timer_t* lv_timer_create(lv_timer_cb_t cb, uint32_t period, void* user_data);
void        lv_timer_del(lv_timer_t* timer);

#endif
