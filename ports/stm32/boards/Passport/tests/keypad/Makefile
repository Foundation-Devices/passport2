# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

PASSPORT := ../..
SOURCES := test_keypad.c
HEADERS := $(PASSPORT)/modpassport_lv-keypad.h $(wildcard host/*.h host/*/*.h host/*/*/*/*/*.h)

CFLAGS += -g -std=c99 -Wall -Wextra -Werror
# Like every binding, the driver leaves self unused and counts with int.
CFLAGS += -Wno-unused-parameter -Wno-sign-compare
CFLAGS += -fsanitize=address,undefined -fno-sanitize-recover=all -fno-omit-frame-pointer
LDFLAGS += -fsanitize=address,undefined

.PHONY: test clean

test: test_keypad
	./test_keypad

# host/ stands in for MicroPython, LVGL and the keypad controller.
test_keypad: $(SOURCES) $(HEADERS)
	$(CC) $(CFLAGS) -Ihost -I$(PASSPORT)/include $(SOURCES) $(LDFLAGS) -o $@

clean:
	rm -f test_keypad
