# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

PASSPORT := ../..
SOURCES := test_te_sync.c $(PASSPORT)/te-sync.c
HEADERS := $(PASSPORT)/te-sync.h

CFLAGS += -g -std=c99 -Wall -Wextra -Werror
CFLAGS += -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer
LDFLAGS += -fsanitize=address,undefined

.PHONY: test clean

test: test_te_sync
	./test_te_sync

test_te_sync: $(SOURCES) $(HEADERS)
	$(CC) $(CFLAGS) -I$(PASSPORT) $(SOURCES) $(LDFLAGS) -o $@

clean:
	rm -f test_te_sync
