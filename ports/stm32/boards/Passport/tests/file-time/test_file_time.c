// SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
//
// SPDX-License-Identifier: GPL-3.0-or-later

// Builds file-time.c on the host with the device's 32-bit integers, and checks
// which source file dates a signed file takes and which get the fixed date.

#include <stdio.h>

#include "../../file-time.c"

#define FIXED_DATE ((DWORD)(2018 - 1980) << 25 | (DWORD)1 << 21 | (DWORD)1 << 16)

static int failures = 0;

static void check(const char *what, DWORD got, DWORD expected) {
    if (got != expected) {
        printf("FAIL %s: got 0x%08x, expected 0x%08x\n", what, (unsigned)got, (unsigned)expected);
        failures++;
    }
}

// Sets the time as files.py does, from os.stat()[8] of a source file with this
// FAT date, then returns the time the next written file gets. The FAT driver's
// stat computes the seconds with this same function, in an mp_int_t, so a date
// before 2000 wraps there too.
static DWORD time_after_source(mp_uint_t year,
                               mp_uint_t month,
                               mp_uint_t day,
                               mp_uint_t hour,
                               mp_uint_t minute,
                               mp_uint_t second) {
    mp_int_t seconds = timeutils_seconds_since_2000(year, month, day, hour, minute, second);
    mod_passport_set_file_time(&seconds);
    return get_fattime();
}

static void keeps(mp_uint_t year, mp_uint_t month, mp_uint_t day, mp_uint_t hour, mp_uint_t minute, mp_uint_t second) {
    char what[64];
    snprintf(what, sizeof(what), "%04u-%02u-%02u %02u:%02u:%02u keeps its date", (unsigned)year, (unsigned)month,
             (unsigned)day, (unsigned)hour, (unsigned)minute, (unsigned)second);
    DWORD expected = (DWORD)(year - 1980) << 25 | (DWORD)month << 21 | (DWORD)day << 16 | (DWORD)hour << 11 |
                     (DWORD)minute << 5 | (DWORD)second / 2;
    check(what, time_after_source(year, month, day, hour, minute, second), expected);
}

static void gets_fixed_date(mp_uint_t year,
                            mp_uint_t month,
                            mp_uint_t day,
                            mp_uint_t hour,
                            mp_uint_t minute,
                            mp_uint_t second) {
    char what[64];
    snprintf(what, sizeof(what), "%04u-%02u-%02u %02u:%02u:%02u gets the fixed date", (unsigned)year, (unsigned)month,
             (unsigned)day, (unsigned)hour, (unsigned)minute, (unsigned)second);
    check(what, time_after_source(year, month, day, hour, minute, second), FIXED_DATE);
}

int main(void) {
    check("no time set gives the fixed date", get_fattime(), FIXED_DATE);

    keeps(1980, 1, 1, 0, 0, 0);  // FAT's first date
    keeps(1999, 12, 31, 23, 59, 58);
    keeps(2000, 1, 1, 0, 0, 0);
    keeps(2024, 2, 29, 12, 30, 10);
    keeps(2068, 3, 19, 3, 14, 6);  // the last time the conversion reaches

    gets_fixed_date(2068, 3, 19, 3, 14, 8);
    gets_fixed_date(2068, 3, 19, 23, 59, 58);
    gets_fixed_date(2107, 12, 31, 23, 59, 58);  // FAT's last date

    keeps(2026, 12, 16, 15, 4, 42);
    mod_passport_set_file_time(mp_const_none);
    check("None brings back the fixed date", get_fattime(), FIXED_DATE);

    if (failures != 0) {
        return 1;
    }
    printf("file time tests passed\n");
    return 0;
}
