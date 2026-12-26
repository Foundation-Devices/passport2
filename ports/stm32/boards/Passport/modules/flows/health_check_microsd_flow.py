# SPDX-FileCopyrightText: © 2023 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# health_check_flow.py - Scan and process a health check QR code in `crypto-request` format

from flows import Flow


def is_health_check(filename, path=None):
    filename = filename.lower()

    if '-signed' in filename:
        return False

    if '-hc' in filename:
        return True

    return False


def is_signable(filename, path=None):
    filename = filename.lower()

    if '-signed' in filename:
        return False

    return True


def bounded_message_read(fd):
    from bounded_read import read_at_most
    from public_constants import MSG_SIGNING_MAX_LENGTH

    return read_at_most(fd, MSG_SIGNING_MAX_LENGTH + 1)


class HealthCheckMicrosdFlow(Flow):
    def __init__(self, context=None, normal_signing=False):
        super().__init__(initial_state=self.choose_file, name='HealthCheckMicrosdFlow')
        self.file_path = None
        self.data = None
        self.signed_message = None
        self.service_name = context
        self.normal_signing = normal_signing

    async def choose_file(self):
        from flows import FilePickerFlow

        result = await FilePickerFlow(show_folders=True,
                                      filter_fn=(is_signable if self.normal_signing else is_health_check)).run()
        if result is None:
            self.set_result(False)
            return

        _filename, full_path, is_folder = result
        if not is_folder:
            self.file_path = full_path
            self.goto(self.parse_message)

    async def parse_message(self):
        from flows import ReadFileFlow

        # Bound the read inside one CardSlot() lifetime; a separate pre-stat
        # would leave a TOCTOU window if the card/file is swapped mid-flow.
        if self.normal_signing:
            from pages import ErrorPage
            from public_constants import MSG_SIGNING_MAX_LENGTH

            raw = await ReadFileFlow(self.file_path, binary=True, read_fn=bounded_message_read).run()

            if not raw:
                self.set_result(False)
                return

            if len(raw) > MSG_SIGNING_MAX_LENGTH:
                await ErrorPage(
                    'Message file is too long. Max length is {} bytes.'.format(MSG_SIGNING_MAX_LENGTH)
                ).show()
                self.set_result(False)
                return

            try:
                data = raw.decode('utf-8')
            except (UnicodeError, AttributeError):
                await ErrorPage('Message file contains invalid text.').show()
                self.set_result(False)
                return
        else:
            data = await ReadFileFlow(self.file_path, binary=False).run()

            if not data:
                self.set_result(False)
                return

        self.data = data
        self.goto(self.common_flow)

    async def common_flow(self):
        from flows import HealthCheckCommonFlow

        self.signed_message = await HealthCheckCommonFlow(self.data, normal_signing=self.normal_signing,
                                                          service=self.service_name).run()
        if self.signed_message is None:
            self.set_result(False)
            return
        self.goto(self.write_signed_file)

    async def write_signed_file(self):
        from flows import SaveToMicroSDFlow

        orig_path, basename = self.file_path.rsplit('/', 1)
        base, ext = basename.rsplit('.', 1)
        filename = base + '-signed' + '.' + ext
        success_text = "signed message" if self.normal_signing else "updated health check"
        result = await SaveToMicroSDFlow(filename=filename,
                                         data=self.signed_message,
                                         success_text=success_text,
                                         path=orig_path).run()
        self.set_result(result)
