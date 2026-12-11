# SPDX-FileCopyrightText: © 2021 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# schema_evolution.py
#
# Update code for converting any stored data formats when moving from an older firmware version to a newer version.
#

import common
import trezorcrypto
from ext_settings import ExtSettings
import passport

# NOTE: The goal should be to mostly add to existing formats in a way that doesn't require schema evolution scripts,
#       but sometimes this is not possible, so this hook exists to handle those, hopefully rare, cases.

from version import Version


# We can't read the existing cache since the user has to be logged in for that, so we will flush the
# the OVC cache and start over for this new firmware.
def init_flash_cache():
    # print('init_flash_cache() BEGIN')
    # Create the cache and erase all the slots -- will be loaded later once the AES key is set
    from constants import FLASH_CACHE_START, FLASH_CACHE_END, FLASH_CACHE_SLOT_SIZE
    new_flash_cache = ExtSettings(
        slots=range(FLASH_CACHE_START, FLASH_CACHE_END, FLASH_CACHE_SLOT_SIZE),
        slot_size=FLASH_CACHE_SLOT_SIZE,
        loop=None,
        name='flash_cache')
    new_flash_cache.erase_all()
    # No need to load it here as the main initialization code in main.py:go() will do that
    # print('init_flash_cache() END')


def migrate_settings():
    # print('migrate_settings() BEGIN')
    # Create the new external flash settings
    from ext_settings import ExtSettings
    from constants import USER_SETTINGS_START, USER_SETTINGS_END, USER_SETTINGS_SLOT_SIZE
    new_settings = ExtSettings(
        slots=range(USER_SETTINGS_START, USER_SETTINGS_END, USER_SETTINGS_SLOT_SIZE),
        slot_size=USER_SETTINGS_SLOT_SIZE,
        loop=None,
        name='user_settings')
    new_settings.erase_all()

    # Serial number is used as the encryption key for settings since these are not sensitive values
    serial = common.system.get_serial_number()
    # print('Settings: serial={}'.format(serial))
    new_settings.set_key(trezorcrypto.sha256(serial).digest())

    # Load here to initialize state so we can set entries into it below, but should be empty at this point
    new_settings.load()

    # Load existing settings from the internal flash
    from settings import Settings
    old_settings = Settings(None)

    # Copy all existing settings from internal flash to external flash
    for key in old_settings.curr_dict:
        value = old_settings.get(key)
        new_settings.set(key, value)
        # print('migrate_settings(): Copying {} = {}'.format(key, value))

    # Set the default value for onboarding setup_mode so we don't show it by default, but if the user erases Passport,
    # we will show the onboarding again.
    new_settings.set('setup_mode', 'manual_done')

    # Force a save
    new_settings.save()

    # Erase all user settings from the old location - we won't use this anymore
    # TODO: Add this back in before release of FE version of this code
    # old_settings.erase_settings_flash()

    # print('migrate_settings() END')


def clear_internal_settings_flash():
    # Color devices keep their settings in external flash and never use the internal settings flash. Erase
    # anything left there so it holds nothing on a color device.
    import uctypes
    from settings import SETTINGS_FLASH_START, SETTINGS_FLASH_LENGTH

    chunk_len = 1024
    erased = b'\xff' * chunk_len
    for offset in range(0, SETTINGS_FLASH_LENGTH, chunk_len):
        if uctypes.bytearray_at(SETTINGS_FLASH_START + offset, chunk_len) != erased:
            from passport import SettingsFlash
            SettingsFlash().erase()
            return


async def handle_foundational_evolutions():
    # This function handles updates that need to be applied very early in the startup cycle before most 'common'
    # values have been configured.  These are "foundational" changes like moving user settings from internal
    # to external flash.  This means that it will need to do "pre-initialization" of some systems that it needs.

    if passport.IS_COLOR and not passport.IS_SIMULATOR:
        try:
            clear_internal_settings_flash()
        except Exception as e:
            # Never let this stop the device from booting. It is tried again on the next boot.
            print('clear_internal_settings_flash() failed: {}'.format(e))

    # Only for mono device since color devices will have 2.0.0 as their factory firmware already with user settings
    # in external flash from the beginning.
    if not passport.IS_COLOR:
        from settings import Settings
        old_settings = Settings(None)
        update_from_to = old_settings.get('update', None)
        if update_from_to is not None:
            parts = update_from_to.split('->')
            from_version = Version(parts[0])
            to_version = Version(parts[1])

            # print('handle_foundational_evolutions(): {}->{}'.format(from_version, to_version))

            # When updating from v1.x.x firmware to v2.x.x firmware, we migrate the user settings.
            # This will only happen once, since from this point on the from_version major version will be 2 or more.
            if to_version.major_version() == 2 and from_version.major_version() == 1:
                try:
                    # First handle the flash cache migration
                    init_flash_cache()

                    # Now copy user settings from the internal flash to the external flash
                    migrate_settings()
                except Exception as e:
                    # Never let this stop the device from booting. It is tried again on the next boot.
                    print('Settings migration failed: {}'.format(e))
                    return

                # Update the from_version in old settings so this doesn't happen again
                old_settings.set('update', '{}->{}'.format(to_version, to_version))
                await old_settings.write_out()


async def handle_schema_evolutions(update_from_to):
    from common import settings

    parts = update_from_to.split('->')
    from_version = parts[0]
    to_version = parts[1]

    # print('handle_schema_evolutions(): from_version={} -> to_version={}'.format(from_version, to_version))

    if to_version == '1.0.7' and from_version < to_version:
        # This no longer used, so clean it out
        settings.remove('backup_num')

        # This is now volatile, so clean it out
        settings.remove('chain')

    # We only reach here if no more evolutions are possible.
    # Remove the update indicator from the settings.
    # NOTE: There is a race condition here, but these evolutions should be extremely fast, and ideally
    #       coded in a way that is idempotent.
    # print('handle_schema_evolutions() Done 1')
    settings.remove('update')
    settings.save()
    # print('handle_schema_evolutions() Done 1')
    return
