// SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
//
// SPDX-License-Identifier: GPL-3.0-or-later

#include "noise-health.h"

// The cutoffs assume only 1 bit of min-entropy per 16-bit sample (H = 1), far
// below what a working source gives, and a false-positive rate of 2^-30 per
// test. Only a stuck or nearly constant source fails. The window is 64 samples,
// not the standard's 512, so the startup test (one whole window) stays short.
#define REPETITION_CUTOFF 31  // 1 + ceil(30 / H)
#define WINDOW_SIZE 64
#define PROPORTION_CUTOFF 56  // 1 + CRITBINOM(WINDOW_SIZE, 2^-H, 1 - 2^-30)

noise_health_result_t noise_health_test(noise_health_t* health, uint16_t sample) {
    if (health->failed) {
        return NOISE_HEALTH_FAIL;
    }

    if (sample == health->last) {
        health->repeats++;
    } else {
        health->last    = sample;
        health->repeats = 1;
    }

    if (health->position == 0) {
        health->reference = sample;
        health->matches   = 0;
    }
    if (sample == health->reference) {
        health->matches++;
    }
    health->position = (health->position + 1) % WINDOW_SIZE;

    if (health->repeats >= REPETITION_CUTOFF || health->matches >= PROPORTION_CUTOFF) {
        health->failed = true;
        return NOISE_HEALTH_FAIL;
    }

    if (health->startup < WINDOW_SIZE) {
        health->startup++;
        return NOISE_HEALTH_DISCARD;
    }
    return NOISE_HEALTH_PASS;
}
