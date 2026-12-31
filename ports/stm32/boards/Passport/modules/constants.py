# SPDX-FileCopyrightText: © 2020 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# constants.py

import lvgl as lv

# External SPI Flash constants

# ==============================================
# External Flash Layout - Gen 1.2
# ==============================================
# 7,936K  Firmware updates / PSBT signing buffer
#   128K  Flash cache
#   128K  User settings
# ==============================================
# 8,192K  Total external flash size
# ==============================================

# Must write with a multiple of this size
SPI_FLASH_PAGE_SIZE = 256

# Must erase with a multiple of these sizes
SPI_FLASH_SECTOR_SIZE = 4096
SPI_FLASH_BLOCK_SIZE = 65536
SPI_FLASH_TOTAL_SIZE = 8192 * 1024

# Firmware updates

# Gen 1:   1792K = 2048K - 256K for bootloader
# Gen 1.2: 1792K = 2048K - 128K bootloader - 128K user settings
# We use 256 bytes to store an update hash in external flash, so just subtract this off for simplicity
FW_MAX_SIZE = (1792 * 1024) - 256
FW_START = 0
FW_HEADER_SIZE = 2048
FW_HEADER_INFORMATION_SIZE = 34  # sizeof(fw_info_t)
FW_ACTUAL_HEADER_SIZE = 170  # passport_firmware_header_t uses this many bytes

# PSBT signing (uses same memory as firmware updates)
PSBT_MAX_SIZE = 7936 * 1024  # Total size available for both input and output

# Most inputs a PSBT may have. More can run out of memory partway through, after
# many minutes, so a PSBT over this is refused as soon as its input count is read.
# 1500 single-sig inputs signed on a device: about 100 kvB, the largest standard
# transaction.
PSBT_MAX_INPUTS = 1500

# Most inputs a PSBT may have when any input spends a script (multisig or a wallet
# policy): checking each costs more. Known only after the first pass over the inputs.
# A 2-of-3 multisig PSBT with 1000 inputs signed on a device, and one with 1500 ran out
# of memory. 1000 such inputs are already past the largest standard transaction.
PSBT_MAX_SCRIPT_INPUTS = 1000

# User Settings - end of memory
USER_SETTINGS_SIZE = 128 * 1024
USER_SETTINGS_START = SPI_FLASH_TOTAL_SIZE - USER_SETTINGS_SIZE
USER_SETTINGS_END = USER_SETTINGS_START + USER_SETTINGS_SIZE
USER_SETTINGS_SLOT_SIZE = 8 * 1024

# Flash cache
FLASH_CACHE_SIZE = 128 * 1024
FLASH_CACHE_START = (USER_SETTINGS_START - FLASH_CACHE_SIZE)
FLASH_CACHE_END = FLASH_CACHE_START + FLASH_CACHE_SIZE
FLASH_CACHE_SLOT_SIZE = 16 * 1024


# Some old values only used when migrating flash cache to next-gen firmware
FLASH_CACHE_SIZE_OLD = None
FLASH_CACHE_START_OLD = None
FLASH_CACHE_END_OLD = None

# Other constants

# This is what mnemonic_to_seed() feeds to the KDF - it reads the passphrase with
# strnlen(passphrase, 256) into a salt of 8 + 256 bytes. Entry is ASCII only, so
# characters and bytes are the same count here. Do not raise it past what the KDF
# reads: anything beyond would be dropped without the user being told, and the
# wallet they got here would not be reproducible on any other BIP39 wallet.
MAX_PASSPHRASE_LENGTH = 256
MAX_TEXT_INPUT_LENGTH = 1000
MAX_ACCOUNT_NAME_LEN = 20
MAX_MULTISIG_NAME_LEN = 20
MAX_ACCOUNTS = 20
MAX_DERIVED_KEYS = 20


DEFAULT_ACCOUNT_ENTRY = {'name': 'Primary', 'acct_num': 0}


# Unit types for labeling conversions
UNIT_TYPE_BTC = 0
UNIT_TYPE_SATS = 1

# Maximum amount of characters in a text entry screen
MAX_MESSAGE_LEN = 64

# Overall layout sizes
STATUSBAR_HEIGHT = 50
CARD_HEADER_HEIGHT = 41
CARD_CHEVRON_HEIGHT = lv.IMAGE_CARD_BOTTOM.header.h
CARD_PAD_LEFT = 6
CARD_PAD_RIGHT = 6
CARD_PAD_BOTTOM = 18
CARD_BORDER_WIDTH = 4
CARD_EXTRA_HEIGHT = 10  # Some extra so we spill over visually a bit into the chevron
CARD_OUTER_MONO_BORDER_WIDTH = 2

OUTER_CORNER_RADIUS = 18
INNER_CORNER_RADIUS = 16
MENU_ITEM_CORNER_RADIUS = 13

MAX_PIN_LEN = 12

# TODO: Can we reference Display.HEIGHT here instead of 320?
CARD_CONTENT_HEIGHT_WITHOUT_HEADER = (
    320 - STATUSBAR_HEIGHT - CARD_CHEVRON_HEIGHT - CARD_PAD_BOTTOM) + CARD_EXTRA_HEIGHT
CARD_CONTENT_HEIGHT_WITH_HEADER = CARD_CONTENT_HEIGHT_WITHOUT_HEADER - CARD_HEADER_HEIGHT
MICRON_BAR_HEIGHT = 36

NUM_BACKUP_CODE_SECTIONS = 5
NUM_DIGITS_PER_BACKUP_CODE_SECTION = 4
TOTAL_BACKUP_CODE_DIGITS = NUM_BACKUP_CODE_SECTIONS * NUM_DIGITS_PER_BACKUP_CODE_SECTION

MAX_BACKUP_FILE_SIZE = const(10000)     # bytes

# First line of every backup Passport writes. Restore requires it, so it must
# never change, or existing backups would stop restoring.
BACKUP_FILE_HEADER = '# Passport backup file! DO NOT CHANGE.\n'

# Constants for legacy backup password
NUM_BACKUP_PASSWORD_WORDS = 6


# ==============================================
# External Flash Layout - Gen 1 (This firmware)
# ==============================================
# 1,792K  Firmware updates / PSBT signing buffer
#   128K  Flash cache
#   128K  User settings
# ==============================================
# 2,048K  Total external flash size
# ==============================================


def set_gen1_constants():
    # Only the differences are modified below
    global SPI_FLASH_TOTAL_SIZE, FLASH_CACHE_SIZE, FLASH_CACHE_START, FLASH_CACHE_END, FW_MAX_SIZE, PSBT_MAX_SIZE
    global PSBT_MAX_INPUTS, PSBT_MAX_SCRIPT_INPUTS
    global FLASH_CACHE_SIZE_OLD, FLASH_CACHE_START_OLD, FLASH_CACHE_END_OLD
    global CARD_CONTENT_HEIGHT_WITHOUT_HEADER, CARD_CONTENT_HEIGHT_WITH_HEADER, CARD_PAD_BOTTOM, STATUSBAR_HEIGHT
    global OUTER_CORNER_RADIUS, CARD_PAD_LEFT, CARD_PAD_RIGHT, CARD_EXTRA_HEIGHT

    SPI_FLASH_TOTAL_SIZE = 2048 * 1024

    # Flash cache - fewer slots so that we can move user settings into external flash like Gen 1.2
    #
    # USER_SETTINGS_START keeps its Gen 1.2 value. This chip ignores the address bits above
    # 2,048K, so it is the start of the user settings here too. A slot's address is part of
    # how it is encrypted: with another value, saved settings could no longer be read.
    FLASH_CACHE_START = (USER_SETTINGS_START - FLASH_CACHE_SIZE)
    FLASH_CACHE_END = FLASH_CACHE_START + FLASH_CACHE_SIZE

    FLASH_CACHE_SIZE_OLD = 256 * 1024
    FLASH_CACHE_START_OLD = SPI_FLASH_TOTAL_SIZE - FLASH_CACHE_SIZE_OLD
    FLASH_CACHE_END_OLD = SPI_FLASH_TOTAL_SIZE

    # PSBT signing
    PSBT_MAX_SIZE = 1792 * 1024  # Total size available for both input and output

    # The PSBT area here takes files up to 896 KB: about 880 multisig inputs.
    PSBT_MAX_INPUTS = 700
    PSBT_MAX_SCRIPT_INPUTS = 700

    # Display constants
    # TODO: Can we reference Display.HEIGHT here instead of 303?
    STATUSBAR_HEIGHT = 40
    CARD_PAD_BOTTOM = 26
    CARD_PAD_LEFT = 4
    CARD_PAD_RIGHT = 4
    OUTER_CORNER_RADIUS = 16
    CARD_EXTRA_HEIGHT = 14

    CARD_CONTENT_HEIGHT_WITHOUT_HEADER = (
        303 - STATUSBAR_HEIGHT - CARD_CHEVRON_HEIGHT - CARD_PAD_BOTTOM) + CARD_EXTRA_HEIGHT
    CARD_CONTENT_HEIGHT_WITH_HEADER = CARD_CONTENT_HEIGHT_WITHOUT_HEADER - CARD_HEADER_HEIGHT


# Applied here, on the first import, because other modules copy these values when they are
# imported, and public_constants is imported before main.py runs. On Gen 1 its PSBT areas
# must not have the Gen 1.2 size: they would reach the flash cache and the user settings.
try:
    from passport import IS_COLOR
except ImportError:
    IS_COLOR = True

if not IS_COLOR:
    set_gen1_constants()
