// SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
//
// SPDX-License-Identifier: GPL-3.0-or-later

#pragma once

#include <stdbool.h>
#include <stdint.h>

// The colour LCD's tearing effect (TE) output: high between two frames, low while
// the panel reads rows 0 to 319 of its memory in turn.
typedef struct {
    bool     (*read)(void);
    uint32_t (*now_us)(void);
    // How long the panel takes to read its rows, or 0 while TE isn't working: then
    // nothing waits.
    uint32_t scan_us;
    uint32_t frame_us;
    // now_us() when the panel last started reading row 0, as last seen.
    uint32_t scan_start;
} te_sync_t;

// Times one frame of the panel. Waiting stays off if TE doesn't toggle like the panel's,
// as on the factory test fixture, which leaves TE unconnected.
void te_sync_init(te_sync_t* te);

// Returns once rows `y` to `y + h - 1`, `w` pixels wide, can be written without the
// panel reading some of them before the write and some after. Times from the last scan
// start seen, or from the next one if that was too long ago or with `resync`: the write
// then starts as early as it can, which leaves the most time for drawing between its
// parts. Turns waiting off until the next restart if TE stops.
void te_sync_wait(te_sync_t* te, uint16_t y, uint16_t h, uint16_t w, bool resync);
