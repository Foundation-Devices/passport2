# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Restore Backup and Verify Backup open the file picker at the card's root when
# backups sit there, and in the backups folder otherwise.

import common
import utils

ROOT = '/sd'
listed = []


class System:
    def get_sd_root(self):
        return ROOT


def card_with(files):
    def get_file_list(**kwargs):
        listed.append(kwargs)
        return files
    return get_file_list


original_list, original_system = utils.get_file_list, common.system
try:
    common.system = System()

    utils.get_file_list = card_with([('backup.7z', ROOT + '/backup.7z', False)])
    assert utils.get_backup_picker_path() == ROOT

    utils.get_file_list = card_with([])
    assert utils.get_backup_picker_path() == ROOT + '/backups', utils.get_backup_picker_path()
finally:
    utils.get_file_list, common.system = original_list, original_system

# Only .7z files at the root count.
assert listed[:2] == [{'suffix': '.7z'}, {'suffix': '.7z'}], listed

return_value.write(b'OK')
