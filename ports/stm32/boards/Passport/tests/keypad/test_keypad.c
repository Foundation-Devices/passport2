// SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
//
// SPDX-License-Identifier: GPL-3.0-or-later

// Feeds the keypad driver a tap of 5 then a press of 5, as LVGL reads them from
// the keypad controller, and checks what reaches LVGL and the key the driver
// reports held. The driver drops a press within 120 ms of the key's release.

#include <stdio.h>

#include "../../modpassport_lv-keypad.h"

static int      failures = 0;
static uint32_t now      = 0;
static uint8_t  event    = 0;
static bool     has_event = false;

bool keypad_init(void) {
    return true;
}

bool keypad_poll_key(uint8_t* key) {
    if (!has_event) {
        return false;
    }
    *key      = event;
    has_event = false;
    return true;
}

uint32_t HAL_GetTick(void) {
    return now;
}

// Only injected keys and the repeats of held arrow and delete keys use it.
void ring_buffer_enqueue(uint8_t data) {
    (void)data;
}

uint8_t ring_buffer_dequeue(uint8_t* data) {
    (void)data;
    return 0;
}

lv_timer_t* lv_timer_create(lv_timer_cb_t cb, uint32_t period, void* user_data) {
    (void)cb;
    (void)period;
    (void)user_data;
    return NULL;
}

void lv_timer_del(lv_timer_t* timer) {
    (void)timer;
}

static void check(const char* what, bool ok) {
    if (!ok) {
        printf("FAIL %s\n", what);
        failures++;
    }
}

// One read of a press or release of 5 at `time`. Returns whether it reached LVGL.
static bool read_at(uint32_t time, bool is_pressed) {
    lv_indev_data_t data = {0};

    now       = time;
    event     = char_to_keycode('5', is_pressed);
    has_event = true;
    mod_passport_lv_Keypad_read_cb(NULL, &data);
    return data.key == '5';
}

int main(void) {
    // Pressed again 150 ms after the tap: a second press, held down.
    check("tap press reaches LVGL", read_at(1000, true));
    check("tap release reaches LVGL", read_at(1100, false));
    check("tap release ends the hold", held_key == 0);
    check("press after 150 ms reaches LVGL", read_at(1250, true));
    check("press after 150 ms is held", held_key == '5');
    check("its release reaches LVGL", read_at(2500, false));
    check("its release ends the hold", held_key == 0);

    // Pressed again 100 ms after the tap: the driver takes it for a bounce of
    // the tap's press, but the key is down all the same.
    check("tap press reaches LVGL", read_at(5000, true));
    check("tap release reaches LVGL", read_at(5100, false));
    check("press after 100 ms is dropped", !read_at(5200, true));
    check("press after 100 ms is held", held_key == '5');
    check("its release is dropped", !read_at(6500, false));
    check("its release ends the hold", held_key == 0);

    if (failures == 0) {
        printf("OK\n");
    }
    return failures == 0 ? 0 : 1;
}
