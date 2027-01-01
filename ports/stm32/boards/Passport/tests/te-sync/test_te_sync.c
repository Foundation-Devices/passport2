// SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
//
// SPDX-License-Identifier: GPL-3.0-or-later

// Runs the TE wait against a simulated panel whose TE works, one whose TE is stuck or
// toggles at another rate, and one whose TE stops, and checks that refreshes timed as
// framebuffer.c times them don't tear.

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#include "te-sync.h"

#define EDGE_TIMEOUT_US 25000
#define ROWS 320

// The panel as the bootloader sets it up: about 60 Hz, 24 rows of gap between frames,
// TE high during the gap. Times in nanoseconds.
#define FRAME_NS 16900000LL
#define GAP_NS 1180000LL
#define ROW_NS 49125LL  // (FRAME_NS - GAP_NS) / 320
#define FRAME_US (FRAME_NS / 1000)

typedef enum { PANEL, STUCK_LOW, STUCK_HIGH, KHZ, MAINS_50HZ } line_t;

static int failures = 0;

static void check(const char* what, bool ok) {
    if (!ok) {
        printf("FAIL %s\n", what);
        failures++;
    }
}

static line_t  line;
static int64_t clock_ns;
static int64_t deadline_ns;

// The panel's clock against the one timed at start-up, in parts per thousand.
static int64_t drift = 0;

static int64_t panel_ns(int64_t ns) {
    return ns * (1000 + drift) / 1000;
}

// Each read of TE or of the clock takes a microsecond.
static void tick(void) {
    clock_ns += 1000;
    if (clock_ns > deadline_ns) {
        printf("FAIL a call didn't return within a second\n");
        exit(1);
    }
}

static bool read_te(void) {
    tick();
    int64_t us = clock_ns / 1000;
    switch (line) {
        case PANEL:
            return clock_ns % panel_ns(FRAME_NS) < panel_ns(GAP_NS);
        case STUCK_LOW:
            return false;
        case STUCK_HIGH:
            return true;
        case KHZ:
            return us % 1000 < 500;
        case MAINS_50HZ:
            return us % 20000 < 10000;
    }
    return false;
}

// Wraps 5 ms in, as the device's clock does every 71 minutes.
static uint32_t now_us(void) {
    tick();
    return (uint32_t)(clock_ns / 1000 + UINT32_MAX - 5000);
}

static te_sync_t te = {.read = read_te, .now_us = now_us};

static void start_at(line_t at_line, int64_t at_us) {
    line        = at_line;
    clock_ns    = at_us * 1000;
    deadline_ns = clock_ns + 1000000000;
}

static int64_t timed_init(void) {
    int64_t start = clock_ns;
    deadline_ns   = clock_ns + 1000000000;
    te_sync_init(&te);
    return (clock_ns - start) / 1000;
}

static int64_t timed_wait(uint16_t y, uint16_t h, uint16_t w, bool resync) {
    int64_t start = clock_ns;
    deadline_ns   = clock_ns + 1000000000;
    te_sync_wait(&te, y, h, w, resync);
    return (clock_ns - start) / 1000;
}

// As if the last scan start was seen so long ago that the next wait looks for a new one.
static void forget_scan_start(void) {
    te.scan_start = now_us() - 1000000;
}

typedef struct {
    int y, h, w;
} area_t;

// The areas LVGL redraws in one refresh, in its order. It draws into `buffer_rows` of
// 240 pixels, and flushes a bigger area in parts.
typedef struct {
    const char* name;
    int         buffer_rows;
    area_t      areas[2];
} refresh_t;

// A status bar 50 rows high, cards below it, list rows 40 high under a card header,
// a QR code and its caption, a loading circle, a small area, and the camera view and its
// progress label, drawn while the camera is on into 64 rows: the camera view comes in
// three parts.
static const refresh_t refreshes[] = {
    {"the whole screen", 320, {{0, 320, 240}}},
    {"a card sliding", 320, {{50, 260, 240}}},
    {"a QR code", 320, {{60, 200, 224}}},
    {"a loading circle", 320, {{110, 100, 100}}},
    {"a small area", 320, {{150, 40, 40}}},
    {"the camera view", 64, {{75, 176, 212}}},
    {"the progress label", 64, {{262, 20, 90}}},
    {"the status bar and a card", 320, {{0, 50, 240}, {50, 260, 240}}},
    {"a card and the status bar", 320, {{50, 260, 240}, {0, 50, 240}}},
    {"the status bar and a list row", 320, {{0, 50, 240}, {131, 40, 220}}},
    {"a list row and the status bar", 320, {{131, 40, 220}, {0, 50, 240}}},
    {"two list rows, down", 320, {{131, 40, 220}, {171, 40, 220}}},
    {"two list rows, up", 320, {{171, 40, 220}, {131, 40, 220}}},
    {"the first and last list rows", 320, {{91, 40, 220}, {251, 40, 220}}},
    {"the last and first list rows", 320, {{251, 40, 220}, {91, 40, 220}}},
    {"a QR code and its caption", 320, {{60, 200, 224}, {265, 20, 160}}},
    {"a caption and its QR code", 320, {{265, 20, 160}, {60, 200, 224}}},
    {"the progress label and the camera view", 64, {{262, 20, 90}, {75, 176, 212}}},
};

typedef enum { EACH_AREA, FIRST_AREA, NO_WAIT } waits_t;

typedef struct {
    int     object, row;
    int64_t from, to;
} row_write_t;

static row_write_t writes[2 * ROWS];
static int         num_writes;
static int64_t     longest_wait_us;

// Whether the panel reads a row of `object` while it's written, or shows some of its
// rows old and some new in one frame.
static bool tears(int object) {
    int64_t first = -1;
    for (int i = 0; i < num_writes && first < 0; i++) {
        if (writes[i].object == object) {
            first = writes[i].from / panel_ns(FRAME_NS) - 1;
        }
    }
    for (int64_t frame = first; frame <= first + 5; frame++) {
        int old_rows = 0, new_rows = 0;
        for (int i = 0; i < num_writes; i++) {
            if (writes[i].object != object) {
                continue;
            }
            int64_t read_at = panel_ns(frame * FRAME_NS + GAP_NS + writes[i].row * ROW_NS);
            if (writes[i].to <= read_at) {
                new_rows++;
            } else if (writes[i].from >= read_at) {
                old_rows++;
            } else {
                return true;
            }
        }
        if (old_rows > 0 && new_rows > 0) {
            return true;
        }
    }
    return false;
}

// Flushes `r` from `t_us` as framebuffer.c does, with `draw_us` of drawing before each
// flush after the first, and returns whether it tears. The last scan start seen is the
// first one from `seen_us` before that, or none for 0.
static bool tears_in(const refresh_t* r, int64_t t_us, int64_t seen_us, int64_t draw_us, int64_t pixel, waits_t waits) {
    start_at(PANEL, t_us - seen_us);
    forget_scan_start();
    if (seen_us > 0) {
        timed_wait(0, 1, 1, false);
        start_at(PANEL, t_us);
    }
    num_writes = 0;
    for (int a = 0; a < 2 && r->areas[a].h > 0; a++) {
        const area_t* area     = &r->areas[a];
        int           part_max = 240 * r->buffer_rows / area->w;
        for (int y = area->y; y < area->y + area->h; y += part_max) {
            int  h    = y + part_max < area->y + area->h ? part_max : area->y + area->h - y;
            bool more = y + h < area->y + area->h;
            if (num_writes > 0) {
                clock_ns += draw_us * 1000;
            }
            if (y == area->y && (waits == EACH_AREA || (waits == FIRST_AREA && a == 0))) {
                int64_t took    = timed_wait(y, more ? ROWS - y : h, area->w, more);
                longest_wait_us = took > longest_wait_us ? took : longest_wait_us;
            }
            for (int k = 0; k < h; k++) {
                writes[num_writes++] = (row_write_t){a, y + k, clock_ns + k * area->w * pixel,
                                                     clock_ns + (k + 1) * area->w * pixel};
            }
            clock_ns += h * area->w * pixel;
        }
    }
    return tears(0) || tears(1);
}

// Each refresh from 44 start times, with the last scan start seen up to 110 ms before and
// 0 to 5 ms of drawing before each flush after the first.
static int count_tears(const refresh_t* r, int64_t pixel, waits_t waits) {
    bool flushes_once = r->areas[1].h == 0 && r->areas[0].h <= 240 * r->buffer_rows / r->areas[0].w;
    int  torn         = 0;
    for (int64_t draw_us = 0; draw_us <= (flushes_once ? 0 : 5000); draw_us += 1000) {
        for (int64_t seen_us = 0; seen_us <= 110000; seen_us += 27500) {
            for (int64_t phase = 0; phase < FRAME_US; phase += 389) {
                torn += tears_in(r, 10 * FRAME_US + phase, seen_us, draw_us, pixel, waits);
            }
        }
    }
    return torn;
}

static void test_init_times_a_frame(void) {
    for (int64_t phase = 0; phase < FRAME_US; phase += 1013) {
        start_at(PANEL, 3 * FRAME_US + phase);
        int64_t took = timed_init();
        check("TE that toggles turns waiting on", te.scan_us >= 15718 && te.scan_us <= 15722);
        check("the frame is timed", te.frame_us >= FRAME_US - 2 && te.frame_us <= FRAME_US + 2);
        check("timing a frame takes at most two frames", took <= 2 * FRAME_US + 10);
    }
}

static void test_refreshes_dont_tear(void) {
    // Nanoseconds a pixel, 256 at 62.5 MHz, and the panel's clock after start-up, in
    // parts per thousand.
    static const int64_t conditions[][2] = {{256, 0}, {320, 0}, {256, -10}, {256, 10}};
    int                  first_area_tears = 0;
    for (size_t i = 0; i < sizeof(refreshes) / sizeof(refreshes[0]); i++) {
        const refresh_t* r = &refreshes[i];
        for (size_t c = 0; c < sizeof(conditions) / sizeof(conditions[0]); c++) {
            drift = 0;
            start_at(PANEL, 3 * FRAME_US);
            timed_init();
            drift    = conditions[c][1];
            int torn = count_tears(r, conditions[c][0], EACH_AREA);
            if (torn > 0) {
                printf("FAIL %s, %lld ns a pixel, panel clock %+lld/1000: %d torn\n", r->name,
                       (long long)conditions[c][0], (long long)drift, torn);
                failures++;
            }
        }
        drift = 0;
        check("the check sees tearing without a wait", count_tears(r, 256, NO_WAIT) > 0);
        first_area_tears += r->areas[1].h > 0 ? count_tears(r, 256, FIRST_AREA) : 0;
    }
    check("refreshes that wait only for their first area tear", first_area_tears > 0);
    check("a wait takes at most two frames", longest_wait_us <= 2 * FRAME_US + 1000);
    check("waiting stays on", te.scan_us > 0);
}

static void test_a_circle_rarely_waits_for_a_scan_to_start(void) {
    // A loading circle redrawn every 30 ms for 30 seconds, each time after 3 ms of drawing.
    drift = 0;
    start_at(PANEL, 3 * FRAME_US);
    timed_init();
    int64_t begin = clock_ns, waited = 0;
    for (int i = 0; i < 1000; i++) {
        clock_ns = begin + (30LL * i + 3) * 1000000;
        waited += timed_wait(110, 100, 100, false);
    }
    printf("a circle waits %lld us on average\n", (long long)(waited / 1000));
    check("a circle waits less than 3 ms on average", waited < 1000 * 3000);
}

static void test_a_line_that_isnt_te_turns_waiting_off(void) {
    static const line_t lines[] = {STUCK_LOW, STUCK_HIGH, KHZ, MAINS_50HZ};
    for (size_t i = 0; i < sizeof(lines) / sizeof(lines[0]); i++) {
        for (int64_t phase = 0; phase < 20000; phase += 1999) {
            start_at(lines[i], 3 * FRAME_US + phase);
            int64_t took = timed_init();
            if (te.scan_us != 0 || took > 2 * EDGE_TIMEOUT_US + 10) {
                printf("FAIL line %d from %lld us: scan %u us after %lld us\n", (int)lines[i], (long long)phase,
                       (unsigned)te.scan_us, (long long)took);
                failures++;
            }
            check("nothing waits once TE is off", timed_wait(160, 40, 240, false) == 0);
        }
    }
}

static void test_te_that_stops_turns_waiting_off(void) {
    static const line_t lines[] = {STUCK_LOW, STUCK_HIGH};
    for (size_t i = 0; i < sizeof(lines) / sizeof(lines[0]); i++) {
        start_at(PANEL, 3 * FRAME_US);
        timed_init();
        check("TE that toggles turns waiting on", te.scan_us > 0);
        line = lines[i];
        forget_scan_start();
        check("a wait for TE that stopped times out", timed_wait(160, 40, 240, false) <= EDGE_TIMEOUT_US + 6);
        check("TE that stops turns waiting off", te.scan_us == 0);
        check("nothing waits after", timed_wait(160, 40, 240, false) == 0);
    }
}

int main(void) {
    test_init_times_a_frame();
    test_refreshes_dont_tear();
    test_a_circle_rarely_waits_for_a_scan_to_start();
    test_a_line_that_isnt_te_turns_waiting_off();
    test_te_that_stops_turns_waiting_off();

    if (failures > 0) {
        printf("%d failures\n", failures);
        return 1;
    }
    printf("OK\n");
    return 0;
}
