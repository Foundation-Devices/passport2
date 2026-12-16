// SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
//
// SPDX-License-Identifier: GPL-3.0-or-later

#pragma once

#include <stdbool.h>
#include <stdint.h>

// The repetition count and adaptive proportion tests of NIST SP 800-90B
// section 4.4, on the avalanche source's 16-bit samples. Starts zeroed.
typedef struct {
    uint16_t last;
    uint8_t  repeats;
    uint16_t reference;
    uint8_t  matches;
    uint8_t  position;
    uint8_t  startup;
    bool     failed;
} noise_health_t;

typedef enum {
    // The startup test's samples are tested but never output.
    NOISE_HEALTH_DISCARD,
    NOISE_HEALTH_PASS,
    // Latched: the source stays failed until a restart.
    NOISE_HEALTH_FAIL,
} noise_health_result_t;

noise_health_result_t noise_health_test(noise_health_t* health, uint16_t sample);
