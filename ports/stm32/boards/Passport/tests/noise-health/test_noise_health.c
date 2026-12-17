// SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
//
// SPDX-License-Identifier: GPL-3.0-or-later

// Runs the avalanche source's health tests on stuck, nearly constant and random
// samples, and checks where each one fails.

#include <stdio.h>

#include "noise-health.h"

#define STARTUP_SAMPLES 64
#define WINDOW_SIZE 64
#define REPETITION_CUTOFF 31
#define DOMINANT 0x5A5A
// The cutoff is 56 matches in a window. With DOMINANT in 7 of every 8 samples,
// the 56th is sample 62.
#define PROPORTION_FAILS_AT 62

static int failures = 0;

static void check(const char* what, bool ok) {
    if (!ok) {
        printf("FAIL %s\n", what);
        failures++;
    }
}

static uint32_t xorshift = 0x9E3779B9;

static uint16_t random_sample(void) {
    xorshift ^= xorshift << 13;
    xorshift ^= xorshift >> 17;
    xorshift ^= xorshift << 5;
    return (uint16_t)(xorshift >> 16);
}

static uint16_t other_than(uint16_t value) {
    uint16_t sample = random_sample();
    return sample == value ? (uint16_t)(sample ^ 1) : sample;
}

// Past the startup test, at the start of a window.
static noise_health_t started(void) {
    noise_health_t health = {0};
    for (int i = 0; i < STARTUP_SAMPLES; i++) {
        noise_health_test(&health, random_sample());
    }
    return health;
}

// Feeds `count` samples from `next`, and returns the index of the first that
// fails, or -1. Every sample before it must give `expected`.
static int first_failure(noise_health_t*       health,
                         uint16_t              (*next)(int index),
                         int                   count,
                         noise_health_result_t expected,
                         const char*           what) {
    for (int i = 0; i < count; i++) {
        noise_health_result_t result = noise_health_test(health, next(i));
        if (result == NOISE_HEALTH_FAIL) {
            return i;
        }
        if (result != expected) {
            printf("FAIL %s: sample %d gave %d\n", what, i, (int)result);
            failures++;
            return -1;
        }
    }
    return -1;
}

static uint16_t stuck_value;

static uint16_t stuck(int index) {
    (void)index;
    return stuck_value;
}

static uint16_t random_at(int index) {
    (void)index;
    return random_sample();
}

static uint16_t two_bits(int index) {
    (void)index;
    return random_sample() & 3;
}

// Never 31 in a row, so only the adaptive proportion test can catch it.
static uint16_t nearly_constant(int index) {
    return index % 8 == 7 ? other_than(DOMINANT) : DOMINANT;
}

// One DOMINANT fewer per window: 55.
static uint16_t just_under_proportion(int index) {
    return index % 8 == 7 || index % WINDOW_SIZE == WINDOW_SIZE - 2 ? other_than(DOMINANT) : DOMINANT;
}

static void startup_discards_one_window(void) {
    noise_health_t health = {0};
    check("the startup window is discarded",
          first_failure(&health, random_at, STARTUP_SAMPLES, NOISE_HEALTH_DISCARD, "startup") == -1);
    check("the sample after the startup window passes",
          noise_health_test(&health, random_sample()) == NOISE_HEALTH_PASS);
}

static void constant_fails_at_startup(uint16_t value, const char* what) {
    noise_health_t health = {0};
    stuck_value           = value;
    check(what, first_failure(&health, stuck, 1000, NOISE_HEALTH_DISCARD, what) == REPETITION_CUTOFF - 1);
}

static void nearly_constant_fails_at_startup(void) {
    noise_health_t health = {0};
    check("a nearly constant source fails at startup",
          first_failure(&health, nearly_constant, 1000, NOISE_HEALTH_DISCARD, "nearly constant at startup") ==
              PROPORTION_FAILS_AT);
}

static void repetition_cutoff(void) {
    noise_health_t health = started();
    stuck_value           = 0xA5A5;
    check("a run one under the cutoff passes",
          first_failure(&health, stuck, REPETITION_CUTOFF - 1, NOISE_HEALTH_PASS, "run under") == -1);
    check("random samples after it pass",
          first_failure(&health, random_at, 10000, NOISE_HEALTH_PASS, "after run under") == -1);

    health = started();
    check("a run at the cutoff fails on its last sample",
          first_failure(&health, stuck, REPETITION_CUTOFF, NOISE_HEALTH_PASS, "run at cutoff") ==
              REPETITION_CUTOFF - 1);
    check("a failure is latched", noise_health_test(&health, random_sample()) == NOISE_HEALTH_FAIL);
}

static void proportion_cutoff(void) {
    noise_health_t health = started();
    check("a window one under the cutoff passes",
          first_failure(&health, just_under_proportion, WINDOW_SIZE, NOISE_HEALTH_PASS, "window under") == -1);
    check("random samples after it pass",
          first_failure(&health, random_at, 10000, NOISE_HEALTH_PASS, "after window under") == -1);

    health = started();
    check("a window at the cutoff fails on its last match",
          first_failure(&health, nearly_constant, WINDOW_SIZE, NOISE_HEALTH_PASS, "window at cutoff") ==
              PROPORTION_FAILS_AT);
}

static void random_passes(void) {
    noise_health_t health = started();
    check("a million random samples pass",
          first_failure(&health, random_at, 1000000, NOISE_HEALTH_PASS, "random") == -1);

    // Far below what a working source gives: 2 bits of min-entropy per sample.
    health = (noise_health_t){0};
    check("2-bit samples pass the startup test",
          first_failure(&health, two_bits, STARTUP_SAMPLES, NOISE_HEALTH_DISCARD, "2-bit startup") == -1);
    check("a million 2-bit samples pass",
          first_failure(&health, two_bits, 1000000, NOISE_HEALTH_PASS, "2-bit") == -1);
}

int main(void) {
    startup_discards_one_window();
    constant_fails_at_startup(0x0000, "all zeros fail at startup");
    constant_fails_at_startup(0xFFFF, "all ones fail at startup");
    constant_fails_at_startup(0x1234, "a stuck value fails at startup");
    nearly_constant_fails_at_startup();
    repetition_cutoff();
    proportion_cutoff();
    random_passes();

    if (failures != 0) {
        return 1;
    }
    printf("noise health tests passed\n");
    return 0;
}
