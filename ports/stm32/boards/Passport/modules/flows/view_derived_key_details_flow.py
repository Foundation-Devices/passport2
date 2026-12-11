# SPDX-FileCopyrightText: © 2023 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# view_derived_key_details_flow.py - Show user details of a derived key

from flows import Flow


class ViewDerivedKeyDetailsFlow(Flow):
    def __init__(self, context=None):
        super().__init__(initial_state=self.show_overview, name='ViewMultisigDetailsFlow')
        self.key = context

    async def show_overview(self):
        from utils import recolor
        from styles.colors import HIGHLIGHT_TEXT_HEX
        from pages import LongTextPage, ErrorPage
        from derived_key import get_key_type_from_tn
        import microns
        from utils import escape_text, spinner_task, xfp2str

        key_type = get_key_type_from_tn(self.key['tn'])

        if not key_type:
            await ErrorPage("Invalid key type number: {}".format(self.key['tn'])).show()
            self.set_result(False)
            return

        msg = "\n{}\n{}\n\n{}\n{}".format(recolor(HIGHLIGHT_TEXT_HEX, 'Key Type'),
                                          key_type['title'],
                                          recolor(HIGHLIGHT_TEXT_HEX, 'Key Index'),
                                          self.key['index'])

        # A child seed is told apart in a wallet by its fingerprint. It isn't stored with
        # the key, so it's derived again each time.
        if 'xfp_task' in key_type:
            (xfp, error) = await spinner_task(text='Retrieving Key',
                                              task=key_type['xfp_task'],
                                              args=[self.key['index']])
            if error is not None:
                await ErrorPage('Unable to retrieve the fingerprint: {}'.format(error)).show()
                self.set_result(False)
                return
            msg += "\n\n{}\n{}".format(recolor(HIGHLIGHT_TEXT_HEX, 'Fingerprint'), xfp2str(xfp))

        await LongTextPage(card_header={'title': escape_text(self.key['name'])},
                           text=msg,
                           left_micron=None,
                           right_micron=microns.Checkmark,
                           centered=True).show()
        self.set_result(True)
