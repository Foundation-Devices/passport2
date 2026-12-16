# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# SPDX-FileCopyrightText: 2018 Coinkite, Inc. <coldcardwallet.com>
# SPDX-License-Identifier: GPL-3.0-only
#
# Read and validate encrypted Passport backup files without changing device state.

import compat7z

from constants import BACKUP_FILE_HEADER, MAX_BACKUP_FILE_SIZE
from errors import Error
from files import CardMissingError, CardSlot


def _clear_contents(contents):
    if contents is not None:
        for index in range(len(contents)):
            contents[index] = 0


class _Plaintext:
    # Checks the decrypted backup as Restore requires it, a block at a time, without
    # copying any of it.
    def __init__(self):
        self.header = BACKUP_FILE_HEADER.encode()
        self.header_matches = True
        self.size = 0
        self.first = None
        self.last = None

    def check(self, pos, block):
        for i in range(min(len(block), len(self.header) - pos)):
            if block[i] != self.header[pos + i]:
                self.header_matches = False
        if len(block):
            if pos == 0:
                self.first = block[0]
            self.last = block[-1]
        self.size = pos + len(block)

    def error(self):
        if self.first != ord('#') or self.last != ord('\n'):
            return Error.INVALID_BACKUP_CODE
        # Restore refuses a backup that doesn't start with this exact line, so Verify checks it too.
        if not self.header_matches or self.size < len(self.header):
            return Error.CORRUPT_BACKUP_FILE
        return None


def read_backup_file(decryption_password, backup_file_path, validate_only=False):
    contents = None
    # Only a successful Restore read hands the plaintext to the caller. Every other way out,
    # including an exception raised by the checks below, clears it in the finally.
    caller_owns_contents = False

    try:
        with CardSlot():
            fd = open(backup_file_path, 'rb')

            try:
                try:
                    compat7z.check_file_headers(fd)
                except MemoryError:
                    return None, Error.OUT_OF_MEMORY_ERROR
                except OSError:
                    return None, Error.FILE_READ_ERROR
                except Exception:
                    return None, Error.INVALID_BACKUP_FILE_HEADER

                try:
                    zz = compat7z.Builder()
                    plaintext = _Plaintext()
                    if validate_only:
                        # Verify keeps no copy of the plaintext, so it needs no free block its size.
                        zz.read_header(fd, MAX_BACKUP_FILE_SIZE)
                        zz.decrypt_body(fd, decryption_password, plaintext.check)
                    else:
                        _fname, contents = zz.read_file(
                            fd,
                            decryption_password,
                            MAX_BACKUP_FILE_SIZE,
                            progress_fcn=None)
                        plaintext.check(0, contents)

                    error = plaintext.error()
                    if error is not None:
                        return None, error
                except MemoryError:
                    return None, Error.OUT_OF_MEMORY_ERROR
                except OSError:
                    return None, Error.FILE_READ_ERROR
                except Exception:
                    # The plaintext CRC deliberately does not distinguish a
                    # wrong code from damaged encrypted contents.
                    return None, Error.INVALID_BACKUP_CODE
            finally:
                fd.close()

        if validate_only:
            return None, None

        # Building the tuple allocates, so it must happen while the finally would still clear.
        result = (contents, None)
        caller_owns_contents = True
        return result
    except CardMissingError:
        return None, Error.MICROSD_CARD_MISSING
    except MemoryError:
        return None, Error.OUT_OF_MEMORY_ERROR
    except OSError:
        return None, Error.FILE_READ_ERROR
    except Exception:
        return None, Error.FILE_READ_ERROR
    finally:
        if not caller_owns_contents:
            _clear_contents(contents)


def verify_backup_file(decryption_password, backup_file_path):
    # This confirms the supplied code or password decrypts the archive, the plaintext CRC matches
    # and the Passport backup header is valid. Restore still checks the contents afterwards,
    # including that a valid raw_secret is present, so it can refuse a backup that passes here.
    # Each decrypted block is wiped once it is checked.
    _contents, error = read_backup_file(
        decryption_password, backup_file_path, validate_only=True)
    return error
