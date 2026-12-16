// SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
//
// SPDX-License-Identifier: GPL-3.0-or-later

#include "py/runtime.h"
#include "lib/oofatfs/ff.h"
#include "lib/timeutils/timeutils.h"

// In FAT's packed form, or 0 for the fixed date Passport uses without a clock.
STATIC DWORD file_time = 0;

DWORD get_fattime(void) {
    if (file_time != 0) {
        return file_time;
    }
    return ((DWORD)(2018 - 1980) << 25) | ((DWORD)1 << 21) | ((DWORD)1 << 16);
}

/// def set_file_time(seconds: int | None) -> None:
///     """
///     Date the files written from now on with seconds, an st_mtime from
///     os.stat, or with the fixed date again if None.
///     """
STATIC mp_obj_t mod_passport_set_file_time(mp_obj_t seconds_obj) {
    file_time = 0;
    if (seconds_obj == mp_const_none) {
        return mp_const_none;
    }

    timeutils_struct_time_t tm;
    timeutils_seconds_since_epoch_to_struct_time(mp_obj_get_int_truncated(seconds_obj), &tm);
    // The conversion counts seconds from March 2000 in a signed 32-bit integer, so a date
    // after 19 March 2068 comes back 136 years early, before 1980. FAT stores 1980 to 2107.
    if (tm.tm_year >= 1980 && tm.tm_year <= 2107) {
        file_time = ((DWORD)(tm.tm_year - 1980) << 25) | ((DWORD)tm.tm_mon << 21) | ((DWORD)tm.tm_mday << 16) |
                    ((DWORD)tm.tm_hour << 11) | ((DWORD)tm.tm_min << 5) | ((DWORD)tm.tm_sec / 2);
    }
    return mp_const_none;
}
MP_DEFINE_CONST_FUN_OBJ_1(mod_passport_set_file_time_obj, mod_passport_set_file_time);
