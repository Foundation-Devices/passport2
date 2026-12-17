# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Labels read '#' as a colour command, so names reach them escaped: the Liana address
# request, the delete prompts and the wallet chooser draw every character, and the
# address request its address number too.

import lvgl as lv
import pages
import uasyncio as asyncio

import flows.delete_account_flow as delete_account_module
from flows.delete_multisig_flow import DeleteMultisigFlow
from flows.wallet_policy_flow import DeleteWalletPolicyFlow, VerifyWalletPolicyRequestFlow
from pages import SinglesigMultisigChooserPage

# The first BIP-84 address of the abandon seed.
ADDRESS = 'bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu'
# The font of a page's text, on colour or mono.
FONT = getattr(lv, 'font_montserrat_16', None) or lv.font_montserrat_16_mono
texts = []


def drawn(markup, plain):
    # A recoloured label skips command characters when it measures text, as when it draws it.
    return (lv.txt_get_width(markup, len(markup), FONT, 0, lv.TEXT_FLAG.RECOLOR) ==
            lv.txt_get_width(plain, len(plain), FONT, 0, lv.TEXT_FLAG.NONE))


class Page:
    def __init__(self, text=None, **kwargs):
        texts.append(text)

    async def show(self):
        return False


class Wallet:
    M, N, name = 2, 3, 'Vault #2'

    def descriptor_check(self):
        return 'MPU683VL'


class Flow:
    ms = policy = Wallet()
    account = {'name': 'Savings #2', 'acct_num': 3}
    request = {'branch': 0, 'index': 5}
    address = ADDRESS

    def back(self):
        pass

    def set_result(self, result):
        pass


async def run_tests():
    await VerifyWalletPolicyRequestFlow.confirm(Flow())
    text = texts.pop()
    # Up to the checksum, which is recoloured.
    end = text.index('checksum\n') + 9
    assert drawn(text[:end], 'Vault #2\n\nReceive address #5\n\nPolicy checksum\n'), text

    await DeleteWalletPolicyFlow.confirm(Flow())
    assert drawn(texts.pop(), 'Delete wallet policy?\n\nVault #2\n\nPassport will not sign it until reimported.')

    await DeleteMultisigFlow.confirm_delete(Flow())
    assert drawn(texts.pop(), 'Are you sure you to delete want this multisig config?\n\nVault #2')

    await delete_account_module.DeleteAccountFlow.confirm_delete(Flow())
    assert drawn(texts.pop(), 'Delete this account?\n\nSavings #2\n(#3)')
    assert not texts

    options = SinglesigMultisigChooserPage([Wallet()], policies=[Wallet()]).options
    assert drawn(options[1]['label'], '2/3: Vault #2') and drawn(options[2]['label'], 'Policy: Vault #2')


originals = (pages.LongQuestionPage, pages.QuestionPage, delete_account_module.QuestionPage)
try:
    pages.LongQuestionPage = pages.QuestionPage = delete_account_module.QuestionPage = Page
    asyncio.run(run_tests())
finally:
    pages.LongQuestionPage, pages.QuestionPage, delete_account_module.QuestionPage = originals

return_value.write(b'OK')
