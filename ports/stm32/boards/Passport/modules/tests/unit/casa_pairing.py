# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Connect to Casa goes on, as for other multisig wallets, to import the vault: Casa's
# descriptor, by QR code or microSD. It no longer sets the multisig policy to Skip
# Verification. A descriptor without a Name line is named after the wallet, Casa. The
# microSD reader keeps the picked file across a card retry, and reports a file it
# can't read.

import common
import stash
import trezorcrypto
import uasyncio as asyncio

import chains
import flows
import pages
import utils
import flows.connect_wallet_flow as connect_module
import flows.scan_qr_flow as scan_module
from errors import Error
from pages.scan_qr_page import QRScanResult
from passport import Noise
from public_constants import AF_P2WSH_P2SH
from utils import xfp2str, str_to_keypath
from wallets.casa import CasaWallet
from wallets.multisig_import import read_multisig_config_from_microsd


def root(seed_byte):
    seed = trezorcrypto.bip39.seed(trezorcrypto.bip39.from_data(bytes([seed_byte]) * 16), '')
    return trezorcrypto.bip32.from_seed(seed, 'secp256k1')


def derive(node, path):
    node = node.clone()
    for element in path:
        node.derive(element)
    return node


MINE = root(1)
MY_XFP = MINE.my_fingerprint()
btc = chains.get_chain('BTC')


def descriptor_key(node, origin_path, path):
    # As Casa writes a key: its origin, then a SLIP-132 Ypub.
    xpub = btc.serialize_public(derive(node, path), AF_P2WSH_P2SH)
    return '[%s%s]%s/<0;1>/*' % (xfp2str(node.my_fingerprint()).lower(), origin_path, xpub)


# Casa's own key comes with its fingerprint but not its path.
DESCRIPTOR = 'sh(wsh(sortedmulti(2,%s,%s,%s)))' % (
    descriptor_key(root(2), '/49/0/2', [49, 0, 2]),
    descriptor_key(root(3), '/', [7, 8, 9]),
    descriptor_key(MINE, '/49/0/2', [49, 0, 2]))


class Settings:
    temporary_mode = False

    def __init__(self):
        self.changes = {}

    def get(self, key, default=None):
        if key == 'xfp':
            return MY_XFP
        return self.changes.get(key, default)

    def set(self, key, value):
        self.changes[key] = value


class OwnSeed:
    # The own-key check derives Passport's key from the seed.
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def derive_path(self, deriv):
        return derive(MINE, str_to_keypath(0, deriv)[1:])


class UI:
    def get_active_account(self):
        return {'acct_num': 0}


class System:
    def get_sd_root(self):
        return '/sd'


texts = []
imported = []


class InfoPage:
    def __init__(self, text=None, **kwargs):
        texts.append(text)

    async def show(self):
        return True


class ShowQRPage:
    def __init__(self, **kwargs):
        pass

    async def show(self):
        return True


class ExportModeChooserPage:
    mode = None

    def __init__(self, sw_wallet, initial_value=None):
        self.sw_wallet = sw_wallet

    async def show(self):
        return connect_module.find_export_mode_by_id(self.sw_wallet, self.mode, None)


class ScanQRPage:
    data = None

    def __init__(self, **kwargs):
        pass

    async def show(self, **kwargs):
        return QRScanResult(data=self.data)


class SaveToMicroSDFlow:
    def __init__(self, **kwargs):
        pass

    async def run(self):
        return True


class FilePickerFlow:
    # The file picked, or None.
    picked = None

    def __init__(self, **kwargs):
        pass

    async def run(self):
        return self.picked


class InsertMicroSDPage:
    inserted = True

    def __init__(self, **kwargs):
        texts.append('Insert microSD')

    async def show(self):
        return self.inserted


class ErrorPage:
    def __init__(self, text=None, **kwargs):
        texts.append(text)

    async def show(self):
        return True


# What each read of the picked file gives, (data, error), and the paths read.
reads = []
read_paths = []


async def read_spinner_task(text, task, args=None):
    read_paths.append(args[0])
    return reads.pop(0)


class ImportMultisigWalletFlow:
    def __init__(self, ms):
        imported.append(ms)

    async def run(self):
        return True


async def spinner_task(text, task, args=None):
    return (b'Passport key for Casa', None, None)


async def run_until(flow, last):
    states = []
    while flow.state.__name__ != last:
        assert len(states) < 10, states
        states.append(flow.state.__name__)
        await flow.state()
    return states


async def run_tests():
    # By QR code: Passport's key goes to Casa, and the vault's descriptor comes back.
    ExportModeChooserPage.mode = 'qr'
    ScanQRPage.data = DESCRIPTOR
    flow = connect_module.ConnectWalletFlow(sw_wallet='Casa')
    states = await run_until(flow, 'complete')
    assert states == ['choose_sig_type', 'choose_export_mode', 'show_connect_message', 'export_by_qr',
                      'import_multisig_config_from_qr', 'do_multisig_config_import'], states
    assert texts[-1] == CasaWallet['custom_text']['multisig_import_qr'], texts
    ms = imported[-1]
    assert (ms.name, ms.M, ms.N, ms.addr_fmt) == ('Casa', 2, 3, AF_P2WSH_P2SH)
    assert flow.multisig_wallet is ms

    # A Name line still names the wallet.
    ScanQRPage.data = 'Name: Vault\n' + DESCRIPTOR
    flow = connect_module.ConnectWalletFlow(sw_wallet='Casa')
    await run_until(flow, 'complete')
    assert imported[-1].name == 'Vault'

    # By microSD: after the key file is saved, the descriptor is imported from microSD.
    ExportModeChooserPage.mode = 'microsd'
    flow = connect_module.ConnectWalletFlow(sw_wallet='Casa')
    states = await run_until(flow, 'import_multisig_config_from_microsd')
    assert states[-1] == 'export_by_microsd', states
    await flow.state()
    assert texts[-1] == CasaWallet['custom_text']['multisig_import_microsd'], texts
    # Without a file, the step waits for one.
    assert flow.state.__name__ == 'import_multisig_config_from_microsd'

    # A file is picked while the card is out. Once it's back in, the same file is read
    # again, and the vault imports.
    FilePickerFlow.picked = ('casa.txt', '/sd/casa.txt', False)
    reads[:] = [(None, Error.MICROSD_CARD_MISSING), (DESCRIPTOR.encode(), None)]
    states = await run_until(flow, 'complete')
    assert states == ['import_multisig_config_from_microsd', 'do_multisig_config_import'], states
    assert read_paths == ['/sd/casa.txt', '/sd/casa.txt'], read_paths
    assert 'Insert microSD' in texts
    assert imported[-1].name == 'Casa' and flow.multisig_wallet is imported[-1]

    # A file that can't be read shows an error, and nothing is read from it.
    reads[:] = [(None, Error.FILE_READ_ERROR)]
    assert await read_multisig_config_from_microsd() is None
    assert texts[-1] == 'Unable to read multisig config file from microSD card.', texts
    # The card stays out.
    InsertMicroSDPage.inserted = False
    reads[:] = [(None, Error.MICROSD_CARD_MISSING)]
    assert await read_multisig_config_from_microsd() is None
    assert not reads

    assert 'multisig_policy' not in common.settings.changes, common.settings.changes

    return_value.write(b'OK')


mocks = [(common, 'settings', Settings()), (common, 'ui', UI()), (common, 'system', System()),
         (common, 'noise', Noise()), (stash, 'SensitiveValues', OwnSeed),
         (stash, 'get_passphrase', lambda: ''),
         (connect_module, 'InfoPage', InfoPage), (connect_module, 'ShowQRPage', ShowQRPage),
         (connect_module, 'ExportModeChooserPage', ExportModeChooserPage),
         (connect_module, 'ImportMultisigWalletFlow', ImportMultisigWalletFlow),
         (connect_module, 'spinner_task', spinner_task), (scan_module, 'ScanQRPage', ScanQRPage),
         (flows, 'SaveToMicroSDFlow', SaveToMicroSDFlow), (flows, 'FilePickerFlow', FilePickerFlow),
         (pages, 'InsertMicroSDPage', InsertMicroSDPage), (pages, 'ErrorPage', ErrorPage),
         (utils, 'spinner_task', read_spinner_task)]
originals = [(module, name, getattr(module, name)) for module, name, _ in mocks]
for module, name, mock in mocks:
    setattr(module, name, mock)
try:
    asyncio.run(run_tests())
finally:
    for module, name, original in originals:
        setattr(module, name, original)
