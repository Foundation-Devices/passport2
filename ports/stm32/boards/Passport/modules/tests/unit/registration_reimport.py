# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Importing a multisig wallet or wallet policy that is saved but held back, from a
# PSBT's xpubs or a file, approves the saved copy in place, under its own names.
# Cancelling leaves it held back. One that is refused stays refused: the user
# deletes it first.

import chains
import common
import flows
import flows.import_multisig_wallet_flow as multisig_flow_module
import pages
import passport
import stash
import trezorcrypto
import uasyncio as asyncio
import ustruct
import utils

from exceptions import FatalPSBTIssue
from flows import ImportMultisigWalletFlow, MainFlow
from flows.wallet_policy_flow import ImportWalletPolicyFlow
from multisig_wallet import MultisigWallet
from psbt import psbtObject
from public_constants import AF_P2SH, AF_P2WSH, MUSIG_ASK, MUSIG_REQUIRE
from registration_mac import HELD, REFUSED, VERIFIED, RegistrationKey
from styles.colors import HIGHLIGHT_TEXT_HEX
from utils import recolor
from wallet_policy import MiniscriptPolicy, WalletPolicyRegistry

REFUSED_MULTISIG = "This multisig wallet can't be verified. Delete it and import it again from your coordinator."
NEEDS_APPROVAL = 'This multisig wallet needs your approval. Open the wallet and select Check Wallet, then try again.'
NOT_EXISTING = 'XPUBs in PSBT do not match any existing wallet as required by multisig policy'
TEMPLATE = 'wsh(or_d(pk(@0/**),and_v(v:pk(@1/**),older(65535))))'
H = 0x80000000
ACCOUNT = [48 | H, H, H, 2 | H]
DERIVATION = "m/48'/0'/0'/2'"
BTC = chains.get_chain('BTC')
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


def node_at(root, path):
    node = root.clone()
    for element in path:
        node.derive(element)
    return node


ROOT = trezorcrypto.bip32.from_seed(bytes(range(64)), 'secp256k1')
COSIGNER = trezorcrypto.bip32.from_seed(bytes(range(64, 128)), 'secp256k1')
MY_XFP = ROOT.my_fingerprint()


class OwnSeed:
    # Import checks Passport's own key against the seed.
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def derive_path(self, deriv):
        return node_at(ROOT, utils.str_to_keypath(0, deriv)[1:])


def cosigner(root):
    return (root.my_fingerprint(), DERIVATION, BTC.serialize_public(node_at(root, ACCOUNT), AF_P2SH))


def psbt_xpub(root):
    # A PSBT's global xpub: its key is fingerprint and path, its value the BIP32 bytes.
    node = node_at(root, ACCOUNT)
    raw = (ustruct.pack('>I', 0x0488B21E) + bytes([node.depth()]) +
           ustruct.pack('>II', node.fingerprint(), node.child_num()) + node.chain_code() + node.public_key())
    return ustruct.pack('<5I', root.my_fingerprint(), *ACCOUNT), raw


class Psbt:
    handle_xpubs = psbtObject.handle_xpubs

    def __init__(self):
        # The cosigner first, unlike the saved wallet.
        self.xpubs = [psbt_xpub(COSIGNER), psbt_xpub(ROOT)]
        self.my_xfp = MY_XFP
        self.active_multisig = None
        self.active_policy = None
        self.multisig_import_needs_approval = False


def mock_page(kind):
    class Page:
        def __init__(self, text=None, card_header=None, **_kwargs):
            self.title = (card_header or {}).get('title')
            self.text = None if kind == 'LongTextPage' else text

        async def show(self):
            events.append((kind, self.title, self.text))
            return answers.pop(0) if kind in ('QuestionPage', 'LongQuestionPage', 'YesNoChooserPage',
                                              'ChooserPage') else True

    return Page


class MockSeriesOfPagesFlow:
    def __init__(self, _page_class, page_args):
        self.title = page_args[0]['card_header']['title']
        self.texts = tuple(args['text'] for args in page_args)

    async def run(self):
        events.append(('SeriesOfPagesFlow', self.title, self.texts))
        return True


class MockAutoBackupFlow:
    async def run(self):
        events.append(('AutoBackupFlow', None, None))


async def mock_spinner_task(_text, task, args=(), **_options):
    results = []

    async def on_done(*result):
        results.append(result)

    await task(on_done, *args)
    return results[0]


def save_vault(mac):
    # Vault, saved before MACs (mac=None) or with a MAC that doesn't match.
    vault = MultisigWallet('Vault', (2, 2), [cosigner(ROOT), cosigner(COSIGNER)], 'vault-id',
                           addr_fmt=AF_P2WSH, deriv=DERIVATION)
    with RegistrationKey() as key:
        record = key.sign(vault)
    if mac is None:
        record[3].pop('mac')
    else:
        record[3]['mac'] = mac
    common.settings.set('multisig', [record])
    return record


def saved():
    return [(ms.name, ms.id, ms.my_deriv, state) for ms, state in MultisigWallet.list_states()]


def require_existing_error():
    try:
        Psbt().handle_xpubs(2, 2)
    except FatalPSBTIssue as error:
        return error.args[0]


def policy_key(root):
    return "[%s/84'/0'/0']%s" % (utils.xfp2str(root.my_fingerprint()).lower(),
                                 BTC.serialize_public(node_at(root, (84 | H, H, H))))


def policy(name, signer):
    return MiniscriptPolicy(name, 'BTC', TEMPLATE, (policy_key(ROOT), policy_key(COSIGNER)), (0,), ('', signer))


def save_recovery():
    # Recovery, with its signer named Sister, saved before MACs.
    common.settings.set('wallet_policies', [])
    WalletPolicyRegistry(common.settings).save(policy('Recovery', 'Sister'))
    common.settings.get('wallet_policies')[0].pop('mac')


def saved_policies():
    return [(item.name, tuple(item.key_names), state)
            for item, state in WalletPolicyRegistry(common.settings).list_states()]


def questions():
    return [(kind, text) for kind, _title, text in events if kind.endswith('QuestionPage')]


async def run_tests():
    approved = [('Vault', 'vault-id', DERIVATION, VERIFIED)]
    reviewed = [('LongTextPage', 'Confirm Import', None), ('LongTextPage', 'Vault', None),
                ('QuestionPage', None, 'Approve this saved multisig wallet?')]

    # A PSBT that carries the held-back wallet's xpubs offers it for approval, as
    # signing does. Approving it approves the saved one.
    save_vault(None)
    psbt = Psbt()
    psbt.handle_xpubs(2, 2)
    assert psbt.multisig_import_needs_approval
    answers.append(True)
    assert await ImportMultisigWalletFlow(psbt.active_multisig).run()
    assert events == reviewed, events
    assert saved() == approved, saved()

    # The next PSBT for it finds it, with nothing to import.
    psbt = Psbt()
    psbt.handle_xpubs(2, 2)
    assert not psbt.multisig_import_needs_approval and psbt.active_multisig.name == 'Vault'

    # The same from a config file, on microSD or a QR code, under another name.
    config = MultisigWallet('Copy', (2, 2), [cosigner(COSIGNER), cosigner(ROOT)], 0, addr_fmt=AF_P2WSH).to_file()
    save_vault(None)
    events.clear()
    answers.append(True)
    assert await ImportMultisigWalletFlow(await MultisigWallet.from_file(config)).run()
    assert events == reviewed, events
    assert saved() == approved, saved()

    # A refused one isn't approved or added again.
    record = save_vault('00' * 32)
    psbt = Psbt()
    psbt.handle_xpubs(2, 2)
    for wallet in (psbt.active_multisig, await MultisigWallet.from_file(config)):
        events.clear()
        assert not await ImportMultisigWalletFlow(wallet).run()
        assert events == [('ErrorPage', None, REFUSED_MULTISIG)], events
        assert common.settings.get('multisig') == [record]
        assert MultisigWallet.list_states()[0][1] == REFUSED

    # Require Existing says a held-back wallet needs approval, and a refused one
    # can't be verified. An unknown one fails as before.
    common.settings.set('multisig_policy', MUSIG_REQUIRE)
    assert require_existing_error() == REFUSED_MULTISIG
    save_vault(None)
    assert require_existing_error() == NEEDS_APPROVAL
    common.settings.set('multisig', [])
    assert require_existing_error() == NOT_EXISTING
    common.settings.set('multisig_policy', MUSIG_ASK)

    # A wallet policy file for a held-back policy, under other names, skips naming
    # and shows the saved names. Registering it approves the saved one.
    save_recovery()
    recovery = policy('Recovery', 'Sister')
    register = 'Register {}?\n\n{}\n\n{}\n{}\n'.format(
        recolor(HIGHLIGHT_TEXT_HEX, 'Recovery'), recovery.format_confirmation(),
        recolor(HIGHLIGHT_TEXT_HEX, 'Policy checksum'), recolor(HIGHLIGHT_TEXT_HEX, recovery.descriptor_check()))
    assert 'Sister' in register
    policy_reviewed = [('SeriesOfPagesFlow', 'Wallet policy', recovery.format_review_pages()),
                       ('YesNoChooserPage', None, 'Review the raw descriptor and extended public keys?'),
                       ('LongQuestionPage', None, register)]
    events.clear()
    answers.extend([False, True, 'finish'])
    assert await ImportWalletPolicyFlow(policy('Family', 'Brother')).run()
    assert events == policy_reviewed + [
        ('AutoBackupFlow', None, None), ('SuccessPage', None, 'Wallet policy registered'),
        ('ChooserPage', 'Wallet registered', 'Recommended next steps')], events
    assert saved_policies() == [('Recovery', ('', 'Sister'), VERIFIED)], saved_policies()

    # Cancelling either leaves it held back, with no second copy, and the next
    # start asks about both again.
    save_vault(None)
    psbt = Psbt()
    psbt.handle_xpubs(2, 2)
    events.clear()
    answers.append(False)
    assert not await ImportMultisigWalletFlow(psbt.active_multisig).run()
    assert events == reviewed, events
    save_recovery()
    events.clear()
    answers.extend([False, False])
    assert not await ImportWalletPolicyFlow(policy('Family', 'Brother')).run()
    assert events == policy_reviewed, events
    assert saved() == [('Vault', 'vault-id', DERIVATION, HELD)], saved()
    assert saved_policies() == [('Recovery', ('', 'Sister'), HELD)], saved_policies()

    events.clear()
    answers.extend([False, False, False])
    await MainFlow().review_registrations()
    assert questions() == [('QuestionPage', 'Keep this multisig wallet?'),
                           ('LongQuestionPage', 'Keep' + register[len('Register'):])], events
    assert not answers


# One wallet is recognised by its scripts, however its template is written.
def written_as(template, keys=(ROOT, COSIGNER)):
    return MiniscriptPolicy('Recovery', 'BTC', template, tuple(policy_key(key) for key in keys), (0,))


for template, another_way, another_wallet in (
        (TEMPLATE, 'wsh(or_d(c:pk_k(@0/<0;1>/*),and_v(vc:pk_k(@1/<0;1>/*),older(65535))))',
         TEMPLATE.replace('65535', '65534')),
        ('tr(@0/**,and_v(v:pk(@1/**),older(65535)))', 'tr(@0/<0;1>/*,and_v(vc:pk_k(@1/<0;1>/*),older(65535)))',
         'tr(@0/**,and_v(v:pk(@1/**),older(65534)))')):
    assert written_as(template).policy_id != written_as(another_way).policy_id
    assert written_as(template).same_wallet(written_as(another_way))
    assert not written_as(template).same_wallet(written_as(another_wallet))


PAGES = ('InfoPage', 'QuestionPage', 'ErrorPage', 'LongQuestionPage', 'YesNoChooserPage', 'TextInputPage',
         'SuccessPage', 'ChooserPage')
originals = (common.settings, common.pa, common.noise, stash.SensitiveValues, stash.get_passphrase,
             utils.spinner_task, multisig_flow_module.LongTextPage, multisig_flow_module.ErrorPage,
             flows.SeriesOfPagesFlow, flows.AutoBackupFlow, [getattr(pages, kind) for kind in PAGES])
try:
    common.settings = MemorySettings()
    common.settings.set('xfp', MY_XFP)
    common.pa = Seed()
    # Import gives each wallet a random ID. Unit tests run without main.py setting this.
    common.noise = passport.Noise()
    stash.SensitiveValues = OwnSeed
    stash.get_passphrase = lambda: ''
    utils.spinner_task = mock_spinner_task
    multisig_flow_module.LongTextPage = mock_page('LongTextPage')
    multisig_flow_module.ErrorPage = mock_page('ErrorPage')
    flows.SeriesOfPagesFlow = MockSeriesOfPagesFlow
    flows.AutoBackupFlow = MockAutoBackupFlow
    for kind in PAGES:
        setattr(pages, kind, mock_page(kind))
    asyncio.run(run_tests())
finally:
    (common.settings, common.pa, common.noise, stash.SensitiveValues, stash.get_passphrase,
     utils.spinner_task, multisig_flow_module.LongTextPage, multisig_flow_module.ErrorPage,
     flows.SeriesOfPagesFlow, flows.AutoBackupFlow, page_classes) = originals
    for kind, page_class in zip(PAGES, page_classes):
        setattr(pages, kind, page_class)

return_value.write(b'OK')
