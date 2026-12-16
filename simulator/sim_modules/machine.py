# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# machine.py - The Unix port's machine module, with the reset() the firmware calls
#
# The Unix port has no machine.reset(), so Erase Passport and the other flows that
# restart Passport ended in an AttributeError. The simulator can't restart itself, so
# this stops the firmware, as passport.System.reset() does.

import sys
from umachine import *  # noqa: F401,F403


def reset():
    sys.exit()
