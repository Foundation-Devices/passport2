// SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
//
// SPDX-License-Identifier: GPL-3.0-or-later

// The keypad controller and the clock, which the test provides.

#ifndef KEYPAD_TEST_KEYPAD_ADP_5587_H
#define KEYPAD_TEST_KEYPAD_ADP_5587_H

#include <stdbool.h>
#include <stdint.h>

#include "ring_buffer.h"

bool     keypad_init(void);
bool     keypad_poll_key(uint8_t* key);
uint32_t HAL_GetTick(void);

#endif
