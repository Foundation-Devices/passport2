# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests: pytest ports/stm32/boards/Passport/modules/tests/test_pins_host.py."""

from test_bootloader_host import BOARD, HAL_STUB, build_and_run


def test_pin_lengths_are_checked_c(tmp_path):
    header = (BOARD / 'pins.h').read_text()
    source = (BOARD / 'pins.c').read_text()
    types = header[header.index('#define MAX_PIN_LEN'):header.index('// Get number of failed attempts')]
    validate = source[source.index('// The lengths are signed'):source.index('// _sign_attempt()')]
    build_and_run(tmp_path, 'pin_lengths', HAL_STUB + types + '''
static bool hmac_ok = true;

static void _hmac_attempt(const pinAttempt_t* args, uint8_t result[32]) {}
static bool check_equal(const void* a, const void* b, int len) { return hmac_ok; }
''' + validate + '''
int main(void) {
    static const struct { int len; int result; } cases[] = {
        {0, 0}, {1, 0}, {12, 0}, {MAX_PIN_LEN, 0}, {MAX_PIN_LEN + 1, EPIN_RANGE_ERR},
        {-1, EPIN_RANGE_ERR}, {INT32_MIN, EPIN_RANGE_ERR}, {INT32_MAX, EPIN_RANGE_ERR},
    };

    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
        for (int first_time = 0; first_time < 2; first_time++) {
            pinAttempt_t args = {.magic_value = PA_MAGIC_V1};
            args.pin_len = cases[i].len;
            assert(_validate_attempt(&args, first_time) == cases[i].result);

            args.pin_len     = 0;
            args.old_pin_len = cases[i].len;
            assert(_validate_attempt(&args, first_time) == cases[i].result);

            args.old_pin_len = 0;
            args.new_pin_len = cases[i].len;
            assert(_validate_attempt(&args, first_time) == cases[i].result);
        }
    }

    // The other checks still apply.
    pinAttempt_t args = {.magic_value = PA_MAGIC_V1};
    hmac_ok = false;
    assert(_validate_attempt(&args, false) == EPIN_HMAC_FAIL);
    args.magic_value = 0;
    assert(_validate_attempt(&args, true) == EPIN_BAD_MAGIC);
    return 0;
}
''')
