# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# At every start, Passport shows each multisig wallet or wallet policy whose MAC
# doesn't match: one saved without a MAC is kept or held back, a changed one refused.
# One held back is left out of new backups, so keeping one asks for a new backup.
# Those of a passphrase wallet are only shown with its passphrase applied. Backups never
# have them, so keeping one says to export it.

import chains
import common
import flows
import flows.import_multisig_wallet_flow as multisig_flow_module
import menus
import pages
import trezorcrypto
import uasyncio as asyncio
import utils

from flows import ReviewMultisigWalletFlow
from flows.wallet_policy_flow import ReviewWalletPolicyFlow
from multisig_wallet import MultisigWallet
from public_constants import AF_P2SH, AF_P2WSH, AF_P2WSH_P2SH
from registration_mac import HELD, REFUSED, VERIFIED, RegistrationKey
from styles.colors import HIGHLIGHT_TEXT_HEX
from utils import recolor
from wallet_policy import MiniscriptPolicy, WalletPolicyRegistry

MULTISIG_INTRO = ('Passport now checks multisig wallets for changes. Make sure these details match your '
                  'coordinator before you continue.')
POLICY_INTRO = ('Passport now checks wallet policies for changes. Make sure these details match your '
                'coordinator before you continue.')
MULTISIG_HELD = "This wallet won't be used, and won't be in new microSD backups, until you approve or delete it."
POLICY_HELD = ("This wallet policy won't be used, and won't be in new microSD backups, until you approve or "
               "delete it.")
MULTISIG_BACKUP = 'Make a new microSD backup so it includes this wallet.'
POLICY_BACKUP = 'Make a new microSD backup so it includes this wallet policy.'
HIDDEN_MULTISIG_HELD = "This wallet won't be used until you approve or delete it."
HIDDEN_POLICY_HELD = "This wallet policy won't be used until you approve or delete it."
HIDDEN_MULTISIG_KEPT = ("This wallet uses a passphrase, so microSD backups won't include it. To keep a copy, "
                        'export it from Settings > Bitcoin > Multisig.')
HIDDEN_POLICY_KEPT = ("This wallet policy uses a passphrase, so microSD backups won't include it. To keep a copy, "
                      'export it from Settings > Bitcoin > Wallet Policies.')
REFUSED_MULTISIG = "This multisig wallet can't be verified. Delete it and import it again from your coordinator."
DERIVATION = "m/48'/0'/0'/2'"
events = []
answers = []


class Seed:
    def fetch(self):
        return bytearray(range(1, 73))


class MemorySettings:
    temporary_mode = False

    def __init__(self):
        self.current = {}

    def get(self, key, default=None):
        return self.current.get(key, default)

    def set(self, key, value):
        self.current[key] = value

    def check_room(self, key, value, spare):
        pass

    def save(self):
        pass


def mock_page(kind):
    class Page:
        def __init__(self, text=None, card_header=None, **kwargs):
            self.title = (card_header or {}).get('title')
            # The cosigners may be below the fold, so the pages that show them can't be skipped.
            assert kind != 'LongTextPage' or kwargs['require_scroll_to_end'], self.title
            self.text = None if kind == 'LongTextPage' else text

        async def show(self):
            events.append((kind, self.title, self.text))
            return answers.pop(0) if kind in ('QuestionPage', 'LongQuestionPage', 'YesNoChooserPage') else True

    return Page


class MockSeriesOfPagesFlow:
    def __init__(self, _page_class, page_args):
        self.title = page_args[0]['card_header']['title']
        assert all(args['require_scroll_to_end'] for args in page_args), self.title

    async def run(self):
        events.append(('SeriesOfPagesFlow', self.title, None))
        return True


async def mock_spinner_task(_text, task, args=(), **_options):
    results = []

    async def on_done(*result):
        results.append(result)

    await task(on_done, *args)
    return results[0]


def node_at(root, path):
    node = root.clone()
    for element in path:
        node.derive(element)
    return node


ROOT = trezorcrypto.bip32.from_seed(bytes(range(64)), 'secp256k1')
COSIGNER = trezorcrypto.bip32.from_seed(bytes(range(64, 128)), 'secp256k1')
# The same seed's wallet under a passphrase: another root.
HIDDEN = trezorcrypto.bip32.from_seed(bytes(range(128, 192)), 'secp256k1')
BTC = chains.get_chain('BTC')


def multisig_key(root):
    path = (0x80000000 | 48, 0x80000000, 0x80000000, 0x80000000 | 2)
    return (root.my_fingerprint(), DERIVATION, BTC.serialize_public(node_at(root, path), AF_P2SH))


def wallet(name, m, root=ROOT):
    return MultisigWallet(name, (m, 2), [multisig_key(root), multisig_key(COSIGNER)], name,
                          addr_fmt=AF_P2WSH, deriv=DERIVATION)


def policy_key(root):
    return "[%s/84'/0'/0']%s" % (utils.xfp2str(root.my_fingerprint()).lower(),
                                 BTC.serialize_public(node_at(root, (0x80000000 | 84, 0x80000000, 0x80000000))))


def multisig_states():
    return [(ms.name, state) for ms, state in MultisigWallet.list_states()]


async def run_tests():
    settings = common.settings
    with RegistrationKey() as key:
        kept, held, changed = (key.sign(wallet('Kept', 2)), key.sign(wallet('Held', 1)),
                               key.sign(wallet('Changed', 2)))
        hidden = key.sign(wallet('Hidden', 1, HIDDEN))
    held[3].pop('mac')
    hidden[3].pop('mac')
    # Someone who can rewrite the flash changes its address format.
    changed[3]['ft'] = AF_P2WSH_P2SH
    settings.set('multisig', [kept, held, changed, hidden])

    policy = MiniscriptPolicy('Recovery', 'BTC', 'wsh(or_d(pk(@0/**),and_v(v:pk(@1/**),older(65535))))',
                              (policy_key(ROOT), policy_key(COSIGNER)), (0,))
    WalletPolicyRegistry(settings).save(policy)
    hidden_policy = MiniscriptPolicy('Hidden', 'BTC', policy.template, (policy_key(HIDDEN), policy_key(COSIGNER)), (0,))
    WalletPolicyRegistry(settings).save(hidden_policy)
    for record in settings.get('wallet_policies'):
        record.pop('mac')
    assert WalletPolicyRegistry(settings).find(policy.registration_id)[1] == HELD

    # Settings > Multisig lists them all, and offers to check or delete the others. Without
    # its passphrase, the passphrase wallet's isn't there.
    items = menus.multisig_menu()[:-3]
    assert [item['label'] for item in items] == ['2/2: Kept', '1/2: Held', '2/2: Changed']
    assert [item['submenu'] for item in items] == [
        menus.multisig_item_menu, menus.unverified_multisig_item_menu, menus.unverified_multisig_item_menu]
    assert [item['label'] for item in menus.unverified_multisig_item_menu()] == ['Check Wallet', 'Delete']

    # The policy's Keep screen shows its checksum, as the import confirmation does.
    check = policy.descriptor_check()
    assert len(check) == 8 and '#' not in check
    keep_policy = 'Keep {}?\n\n{}\n\n{}\n{}\n'.format(
        recolor(HIGHLIGHT_TEXT_HEX, 'Recovery'), policy.format_confirmation(),
        recolor(HIGHLIGHT_TEXT_HEX, 'Policy checksum'), recolor(HIGHLIGHT_TEXT_HEX, check))

    # Declined and refused at the start. A declined one is left out of new backups.
    # Nothing about the passphrase wallet's.
    answers.extend([False, False, False])
    await flows.review_registrations()
    assert events == [
        ('InfoPage', 'Check Wallet', MULTISIG_INTRO),
        ('LongTextPage', 'Check Wallet', None),
        ('LongTextPage', 'Held', None),
        ('QuestionPage', None, 'Keep this multisig wallet?'),
        ('InfoPage', None, MULTISIG_HELD),
        ('ErrorPage', None, REFUSED_MULTISIG),
        ('InfoPage', 'Check Wallet', POLICY_INTRO),
        ('SeriesOfPagesFlow', 'Wallet policy', None),
        ('YesNoChooserPage', None, 'Review the raw descriptor and extended public keys?'),
        ('LongQuestionPage', None, keep_policy),
        ('InfoPage', None, POLICY_HELD),
    ]
    assert multisig_states() == [('Kept', VERIFIED), ('Held', HELD), ('Changed', REFUSED), ('Hidden', HELD)]
    assert not list(WalletPolicyRegistry(settings).iter_policies())

    # Their own entries ask again. Keeping one adds its MAC in place and asks for a new backup.
    events.clear()
    answers.append(True)
    assert await ReviewMultisigWalletFlow(1).run()
    assert events[-2:] == [('QuestionPage', None, 'Keep this multisig wallet?'), ('InfoPage', None, MULTISIG_BACKUP)]
    assert multisig_states() == [('Kept', VERIFIED), ('Held', VERIFIED), ('Changed', REFUSED), ('Hidden', HELD)]

    events.clear()
    answers.extend([False, True])
    assert await ReviewWalletPolicyFlow(policy.registration_id).run()
    assert events[-2:] == [('LongQuestionPage', None, keep_policy), ('InfoPage', None, POLICY_BACKUP)]
    assert [item.name for item in WalletPolicyRegistry(settings).iter_policies()] == ['Recovery']

    # Only the refused one is shown at the next start.
    events.clear()
    await flows.review_registrations()
    assert events == [('ErrorPage', None, REFUSED_MULTISIG)]
    assert not answers

    # With the passphrase applied, its wallets are asked about, and only those. Declined, they
    # are in the menu, to check or delete.
    settings.set('xfp', HIDDEN.my_fingerprint())
    events.clear()
    answers.extend([False, False, False])
    await flows.review_registrations()
    assert [event for event in events if event[0] in ('LongTextPage', 'QuestionPage', 'ErrorPage')] == [
        ('LongTextPage', 'Check Wallet', None), ('LongTextPage', 'Hidden', None),
        ('QuestionPage', None, 'Keep this multisig wallet?')], events
    assert events[events.index(('QuestionPage', None, 'Keep this multisig wallet?')) + 1] == (
        'InfoPage', None, HIDDEN_MULTISIG_HELD), events
    assert events[-2][0] == 'LongQuestionPage' and 'Keep {}?'.format(
        recolor(HIGHLIGHT_TEXT_HEX, 'Hidden')) in events[-2][2], events
    assert events[-1] == ('InfoPage', None, HIDDEN_POLICY_HELD) and not answers
    items = menus.multisig_menu()[:-3]
    assert [item['label'] for item in items] == ['1/2: Hidden']
    assert items[0]['submenu'] is menus.unverified_multisig_item_menu

    # Kept, they are in no backup.
    answers.append(True)
    assert await ReviewMultisigWalletFlow(3).run()
    assert events[-1] == ('InfoPage', None, HIDDEN_MULTISIG_KEPT)
    answers.extend([False, True])
    assert await ReviewWalletPolicyFlow(hidden_policy.registration_id).run()
    assert events[-1] == ('InfoPage', None, HIDDEN_POLICY_KEPT) and not answers

    # A multisig with a key of each wallet is in the backups.
    both = MultisigWallet('Both', (1, 2), [multisig_key(ROOT), multisig_key(HIDDEN)], 'Both',
                          addr_fmt=AF_P2WSH, deriv=DERIVATION)
    assert both.in_backups()


originals = (common.settings, common.pa, flows.SeriesOfPagesFlow, utils.spinner_task, multisig_flow_module.LongTextPage,
             multisig_flow_module.ErrorPage, pages.InfoPage, pages.QuestionPage, pages.ErrorPage, pages.LongTextPage,
             pages.LongQuestionPage, pages.YesNoChooserPage)
try:
    common.settings = MemorySettings()
    common.settings.set('xfp', ROOT.my_fingerprint())
    common.settings.set('root_xfp', ROOT.my_fingerprint())
    common.pa = Seed()
    flows.SeriesOfPagesFlow = MockSeriesOfPagesFlow
    utils.spinner_task = mock_spinner_task
    multisig_flow_module.LongTextPage = mock_page('LongTextPage')
    multisig_flow_module.ErrorPage = mock_page('ErrorPage')
    for kind in ('InfoPage', 'QuestionPage', 'ErrorPage', 'LongTextPage', 'LongQuestionPage', 'YesNoChooserPage'):
        setattr(pages, kind, mock_page(kind))
    asyncio.run(run_tests())
finally:
    (common.settings, common.pa, flows.SeriesOfPagesFlow, utils.spinner_task, multisig_flow_module.LongTextPage,
     multisig_flow_module.ErrorPage, pages.InfoPage, pages.QuestionPage, pages.ErrorPage, pages.LongTextPage,
     pages.LongQuestionPage, pages.YesNoChooserPage) = originals

return_value.write(b'OK')
