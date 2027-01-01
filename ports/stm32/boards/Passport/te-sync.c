// SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
//
// SPDX-License-Identifier: GPL-3.0-or-later

#include "te-sync.h"

#define ROWS 320

// One frame (about 17 ms) and the gap before the next.
#define EDGE_TIMEOUT_US 25000

// How long writes are timed from the last scan start seen. Waiting for the next one takes
// half a frame on average, about three times what writing a loading circle does, and a
// circle is redrawn every 30 ms while Passport works. The panel's clock drifts, so it can't
// be much longer.
#define TRUST_US 100000

// The panel reads its rows in about 15.7 ms, at least 13 ms at 60 Hz. A line that
// toggles far from that isn't TE.
#define MIN_SCAN_US 12000
#define MAX_SCAN_US 22000

// SPI at 62.5 MHz sends a pixel in 256 ns at best. Allows for a quarter more.
#define FAST_PIXEL_NS 256
#define SLOW_PIXEL_NS 320

static bool wait_for_level(te_sync_t* te, bool level, uint32_t since) {
    while (te->read() != level) {
        if (te->now_us() - since >= EDGE_TIMEOUT_US) {
            return false;
        }
    }
    return true;
}

// TE falls as the panel starts reading row 0.
static bool wait_for_scan_start(te_sync_t* te) {
    uint32_t since = te->now_us();
    if (!wait_for_level(te, true, since) || !wait_for_level(te, false, since)) {
        te->scan_us = 0;
        return false;
    }
    te->scan_start = te->now_us();
    return true;
}

void te_sync_init(te_sync_t* te) {
    te->scan_us = 0;
    if (!wait_for_scan_start(te)) {
        return;
    }

    uint32_t start = te->scan_start;
    if (!wait_for_level(te, true, start)) {
        return;
    }

    uint32_t scan_us = te->now_us() - start;
    if (!wait_for_level(te, false, start)) {
        return;
    }

    if (scan_us >= MIN_SCAN_US && scan_us <= MAX_SCAN_US) {
        te->scan_us    = scan_us;
        te->frame_us   = te->now_us() - start;
        te->scan_start = start + te->frame_us;
    }
}

static int32_t min(int32_t a, int32_t b) {
    return a < b ? a : b;
}

static int32_t max(int32_t a, int32_t b) {
    return a > b ? a : b;
}

static int32_t read_us(const te_sync_t* te, int32_t row) {
    return row * (int32_t)te->scan_us / ROWS;
}

// Room for the panel's clock drifting from the one timed at start-up, and for the time
// the panel takes to read a row.
static int32_t margin_us(int32_t t) {
    return 100 + max(t, -t) / 64;
}

void te_sync_wait(te_sync_t* te, uint16_t y, uint16_t h, uint16_t w, bool resync) {
    if (te->scan_us == 0 || (resync && !wait_for_scan_start(te))) {
        return;
    }

    // After a scan starts, a write can begin once the scan stays ahead of it, and must
    // write each row before the next scan reads it.
    int32_t first = read_us(te, y);
    int32_t last  = read_us(te, y + h - 1);
    int32_t frame = te->frame_us;
    int32_t open  = max(first, last - (h - 1) * w * FAST_PIXEL_NS / 1000);
    int32_t close = frame + min(first - w * SLOW_PIXEL_NS / 1000, last - h * w * SLOW_PIXEL_NS / 1000);
    if (open + margin_us(open) > close - margin_us(close)) {
        return;
    }

    for (;;) {
        uint32_t since = te->now_us() - te->scan_start;
        if (since >= TRUST_US) {
            if (!wait_for_scan_start(te)) {
                return;
            }
            continue;
        }
        // Ahead of the last scan seen, behind it, or behind one of the scans since.
        int32_t t = since;
        for (int32_t from = open - frame; from <= t; from += frame) {
            int32_t to = from - open + close;
            if (t >= from + margin_us(from) && t <= to - margin_us(to)) {
                return;
            }
        }
    }
}
