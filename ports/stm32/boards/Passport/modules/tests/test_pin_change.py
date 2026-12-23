# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Compile pins.c with a stand-in secure element, change the PIN twice in one session, and check
that the session never carries the PIN after login."""

import os
import re
import shlex
import subprocess
from pathlib import Path


BOARD = Path(__file__).resolve().parents[2]
LOCAL_INCLUDE = re.compile(r'^#include ".*"$', re.MULTILINE)


def test_the_session_can_change_the_pin_again(tmp_path):
    pins_h = LOCAL_INCLUDE.sub('', (BOARD / 'pins.h').read_text()).replace('#pragma once', '')
    pins_c = LOCAL_INCLUDE.sub('', (BOARD / 'pins.c').read_text())
    source = r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include "se-config.h"
#include "sha256.h"
''' + pins_h + r'''
typedef struct {
    uint8_t pairing_secret[32];
    uint8_t otp_key[72];
    uint8_t hash_cache_secret[32];
} rom_secrets_t;
static rom_secrets_t secrets = {{1}, {2}, {3}};
#define rom_secrets (&secrets)

// Slot 3 holds the PIN hash; reading the seed or writing a slot takes the current one.
static uint8_t pin_slot[32];

void se_reset_chip(void) {}
void se_keep_alive(void) {}
bool se_probe(void) { return true; }
int se_pair_unlock(void) { return 0; }
void lv_refresh(void) {}
uint32_t rng_sample(void) { return 0; }
int se_stretch_iter(const uint8_t start[32], uint8_t end[32], int iterations) {
    for (int i = 0; i < 32; i++) end[i] = start[i] ^ (uint8_t)iterations;
    return 0;
}
int se_mixin_key(uint8_t keynum, uint8_t start[32], uint8_t end[32]) {
    for (int i = 0; i < 32; i++) end[i] = start[i] ^ keynum;
    return 0;
}
int se_hmac32(uint8_t keynum, uint8_t msg[32], uint8_t digest[32]) { return -1; }
int se_checkmac(uint8_t keynum, const uint8_t* secret) {
    return keynum == KEYNUM_pin_hash && memcmp(secret, pin_slot, 32) == 0 ? 0 : -1;
}
int se_checkmac_hard(uint8_t keynum, const uint8_t* secret) { return se_checkmac(keynum, secret); }
int se_encrypted_write(int data_slot, int write_kn, const uint8_t* write_key, const uint8_t* data, int len) {
    if (write_kn != KEYNUM_pin_hash || memcmp(write_key, pin_slot, 32) != 0) return -1;
    if (data_slot == KEYNUM_pin_hash) memcpy(pin_slot, data, 32);
    return 0;
}
int se_encrypted_read(int data_slot, int read_kn, const uint8_t* read_key, uint8_t* data, int len) {
    if (read_kn != KEYNUM_pin_hash || memcmp(read_key, pin_slot, 32) != 0) return -1;
    memset(data, 7, len);
    return 0;
}
int se_read_data_slot(int slot_num, uint8_t* data, int len) {
    memset(data, 0, len);
    return 0;
}
int se_gendig_slot(int slot_num, const uint8_t* slot_contents, uint8_t* digest) { return 0; }
bool se_is_correct_tempkey(const uint8_t* expected_tempkey) { return true; }
int se_get_counter(uint32_t* result, uint8_t counter_number) {
    *result = 0;
    return 0;
}
int se_add_counter(uint32_t* result, uint8_t counter_number, int incr) {
    *result = incr;
    return 0;
}
bool check_all_zeros(void* ptrV, int len) {
    for (int i = 0; i < len; i++) if (((uint8_t*)ptrV)[i]) return false;
    return true;
}
bool check_equal(void* aV, void* bV, int len) { return memcmp(aV, bV, len) == 0; }
void xor_mixin(uint8_t* acc, uint8_t* more, int len) {
    for (int i = 0; i < len; i++) acc[i] ^= more[i];
}
''' + pins_c + r'''
// pincodes.py keeps pin[:pin_len] and sends it back padded with zeros, with the old and new
// PIN the user typed for this call.
static void round_trip(pinAttempt_t* args, int change_flags, const char* old_pin, const char* new_pin) {
    char pin[MAX_PIN_LEN] = {0};
    memcpy(pin, args->pin, args->pin_len);
    memcpy(args->pin, pin, MAX_PIN_LEN);
    args->change_flags = change_flags;
    memset(args->old_pin, 0, MAX_PIN_LEN);
    memcpy(args->old_pin, old_pin, strlen(old_pin));
    args->old_pin_len = strlen(old_pin);
    memset(args->new_pin, 0, MAX_PIN_LEN);
    memcpy(args->new_pin, new_pin, strlen(new_pin));
    args->new_pin_len = strlen(new_pin);
}
static void assert_no_pin(const pinAttempt_t* args) {
    assert(args->pin_len == 0);
    assert(check_all_zeros((void*)args->pin, MAX_PIN_LEN));
}
static void log_in(pinAttempt_t* args, const char* pin) {
    memset(args, 0, sizeof(*args));
    args->magic_value = PA_MAGIC_V1;
    memcpy(args->pin, pin, strlen(pin));
    args->pin_len = strlen(pin);
    assert(pin_setup_attempt(args) == 0);
    round_trip(args, 0, "", "");
    assert(pin_login_attempt(args) == 0);
    assert_no_pin(args);
}
static void change_pin(pinAttempt_t* args, const char* old_pin, const char* new_pin) {
    round_trip(args, CHANGE_WALLET_PIN, old_pin, new_pin);
    assert(pin_change(args) == 0);
    assert_no_pin(args);
    round_trip(args, 0, "", "");
    assert(pin_fetch_secret(args) == 0);
}
int main(void) {
    pinAttempt_t args;
    pin_hash_attempt(KEYNUM_pin_hash, "12345678", 8, pin_slot);
    log_in(&args, "12345678");
    change_pin(&args, "12345678", "4321");
    // The old PIN is the one the user types now, so a stale one is refused.
    round_trip(&args, CHANGE_WALLET_PIN, "12345678", "1111");
    assert(pin_change(&args) == EPIN_OLD_AUTH_FAIL);
    change_pin(&args, "4321", "13579");
    log_in(&args, "13579");
    return 0;
}
'''
    test_source = tmp_path / 'pin_change.c'
    test_source.write_text(source)
    executable = tmp_path / 'pin_change'
    subprocess.run(shlex.split(os.environ.get('CC', 'cc')) +
                   ['-std=c99', '-Wall', '-Wextra', '-Werror', '-Wno-format', '-Wno-unused-parameter',
                    '-I', str(BOARD / 'include'), str(test_source), str(BOARD / 'common/sha256.c'),
                    '-o', str(executable)], check=True)
    subprocess.run([str(executable)], check=True)
