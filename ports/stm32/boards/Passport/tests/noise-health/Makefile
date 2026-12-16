# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

PASSPORT := ../..
SOURCES := test_noise_health.c $(PASSPORT)/noise-health.c
HEADERS := $(PASSPORT)/noise-health.h

CFLAGS += -g -std=c99 -Wall -Wextra -Werror
CFLAGS += -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer
LDFLAGS += -fsanitize=address,undefined

.PHONY: test clean

test: test_noise_health
	./test_noise_health

test_noise_health: $(SOURCES) $(HEADERS)
	$(CC) $(CFLAGS) -I$(PASSPORT) $(SOURCES) $(LDFLAGS) -o $@

clean:
	rm -f test_noise_health
