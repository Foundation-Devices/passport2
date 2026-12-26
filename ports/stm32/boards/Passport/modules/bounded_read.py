# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# bounded_read.py - Read a file up to a limit


def read_at_most(fd, limit):
    # fd.read(limit) takes that much memory in one piece before it reads, even for a tiny file.
    # The heap may not have it, so only ask for what the file holds.
    size = fd.seek(0, 2)
    fd.seek(0)
    return fd.read(min(size, limit))
