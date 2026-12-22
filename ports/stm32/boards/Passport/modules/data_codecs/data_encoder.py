# SPDX-FileCopyrightText: © 2020 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# data_decoder.py
#
# Base class for all data decoders
#


# Collects data segments, indicates when the data is complete, and decodes it to a common
# format for the specified data category
class DataEncoder:
    def __init__(self):
        pass

    def encode(self, data, max_fragment_len=None):
        pass

    def next_part(self):
        return None

    def max_part_len(self, first_part):
        """Returns the length of the longest part to expect, given the first one"""

        return len(first_part)
