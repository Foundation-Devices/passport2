# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The Bitcoin Core export is an importdescriptors command, the import for
# descriptor wallets, which are the only wallets Bitcoin Core 30 and later
# have. It offers Segwit and Taproot, and its descriptors give the BIP84 and
# BIP86 addresses of the abandon seed.

import chains
import stash
import trezorcrypto
import ujson

import wallets.bitcoin_core as bitcoin_core
from descriptor import descriptor_checksum
from public_constants import AF_P2TR, AF_P2WPKH
from utils import str_to_keypath
from wallets.bitcoin_core import BitcoinCoreWallet, create_bitcoin_core_export

ROOT = trezorcrypto.bip32.from_seed(trezorcrypto.bip39.seed('abandon ' * 11 + 'about', ''), 'secp256k1')


class AbandonSeed:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def derive_path(self, deriv, master=None):
        node = (master or ROOT).clone()
        for element in str_to_keypath(0, deriv)[1:]:
            node.derive(element)
        return node


class Settings:
    def get(self, key, default=None):
        return ROOT.my_fingerprint() if key == 'xfp' else default


# Each type's account key, and its first two receive addresses (BIP84 and BIP86 vectors).
EXPECTED = (
    (AF_P2WPKH, "wpkh([73c5da0a/84h/0h/0h]"
     "xpub6CatWdiZiodmUeTDp8LT5or8nmbKNcuyvz7WyksVFkKB4RHwCD3XyuvPEbvqAQY3rAPshWcMLoP2fMFMKHPJ4ZeZXYVUhLv1VMrjPC7PW6V",
     ("m/84'/0'/0'/0/0 => bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu",
      "m/84'/0'/0'/0/1 => bc1qnjg0jd8228aq7egyzacy8cys3knf9xvrerkf9g")),
    (AF_P2TR, "tr([73c5da0a/86h/0h/0h]"
     "xpub6BgBgsespWvERF3LHQu6CnqdvfEvtMcQjYrcRzx53QJjSxarj2afYWcLteoGVky7D3UKDP9QyrLprQ3VCECoY49yfdDEHGCtMMj92pReUsQ",
     ("m/86'/0'/0'/0/0 => bc1p5cyxnuxmeuwuvkwfem96lqzszd02n6xdcjrs20cac6yqjjwudpxqkedrcr",
      "m/86'/0'/0'/0/1 => bc1p4qhjn9zdvkux4e44uhx8tc55attvtyu358kutcqkudyccelu0was9fqzwh")),
)

original = (stash.SensitiveValues, chains.current_chain, bitcoin_core.settings)
stash.SensitiveValues = AbandonSeed
chains.current_chain = lambda: chains.get_chain('BTC')
bitcoin_core.settings = Settings()
try:
    for addr_type, key, addresses in EXPECTED:
        body, _accounts = create_bitcoin_core_export(addr_type=addr_type, export_mode='microsd')
        assert 'importmulti' not in body

        start = body.index("importdescriptors '") + len("importdescriptors '")
        requests = ujson.loads(body[start:body.index("'\n", start)])
        assert [request['internal'] for request in requests] == [False, True]
        for change, request in enumerate(requests):
            # Only the fields importdescriptors takes.
            assert sorted(request) == ['active', 'desc', 'internal', 'range', 'timestamp']
            assert request['active'] is True
            assert request['range'] == [0, 1000]
            assert request['timestamp'] == 'now'
            desc, checksum = request['desc'].split('#')
            assert desc == '{}/{}/*)'.format(key, change)
            assert checksum == descriptor_checksum(desc)

        for address in addresses:
            assert '\n{}\n'.format(address) in body
finally:
    stash.SensitiveValues, chains.current_chain, bitcoin_core.settings = original

assert BitcoinCoreWallet['select_addr_type']
assert BitcoinCoreWallet['addr_options'] == [AF_P2WPKH, AF_P2TR]
assert BitcoinCoreWallet['sig_types'][0]['addr_type'] == AF_P2WPKH

return_value.write(b'OK')
