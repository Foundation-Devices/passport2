# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

ROOT := ../../../../../..
SOURCES := test_file_time.c $(ROOT)/lib/timeutils/timeutils.c
HEADERS := ../../file-time.c $(wildcard host/*/*.h host/*/*/*.h)

CFLAGS += -g -std=c99 -Wall -Wextra -Werror
CFLAGS += -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer
LDFLAGS += -fsanitize=address,undefined

.PHONY: test clean

test: test_file_time
	./test_file_time

# host/ comes first, so it stands in for MicroPython's headers.
test_file_time: $(SOURCES) $(HEADERS)
	$(CC) $(CFLAGS) -Ihost -I$(ROOT) $(SOURCES) $(LDFLAGS) -o $@

clean:
	rm -f test_file_time
