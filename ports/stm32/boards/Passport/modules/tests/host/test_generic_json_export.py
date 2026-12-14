# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host test for the generic JSON export that Sparrow's single-sig export uses."""

import importlib.util
import json
import sys
import types
from pathlib import Path


MODULES = Path(__file__).resolve().parents[2]
AF_CLASSIC, AF_P2WPKH, AF_P2WPKH_P2SH, AF_P2WSH_P2SH, AF_P2WSH, AF_P2TR = range(1, 7)


class _Node:
    def __init__(self, path):
        self.path = path

    def my_fingerprint(self):
        return 0x0A1B2C3D

    def derive(self, index):
        self.path += '/%d' % index


def _load(monkeypatch):
    class SensitiveValues:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def derive_path(self, path):
            return _Node(path)

    chain = types.SimpleNamespace(
        ctype='BTC', b44_cointype=0,
        serialize_public=lambda node, fmt: 'pub %d %s' % (fmt, node.path),
        address=lambda node, fmt: 'address %d %s' % (fmt, node.path))
    values = {'xpub': 'master xpub', 'xfp': 0x0A1B2C3D}
    modules = {
        'chains': types.SimpleNamespace(current_chain=lambda: chain),
        'ujson': json,
        'stash': types.SimpleNamespace(SensitiveValues=SensitiveValues),
        'utils': types.SimpleNamespace(xfp2str=lambda xfp: '%08X' % xfp, to_str=str),
        'common': types.SimpleNamespace(
            settings=types.SimpleNamespace(get=lambda key, default=None: values.get(key, default)),
            system=types.SimpleNamespace(get_software_info=lambda: ('2.5.0',))),
        'public_constants': types.SimpleNamespace(
            AF_CLASSIC=AF_CLASSIC, AF_P2WPKH=AF_P2WPKH, AF_P2WPKH_P2SH=AF_P2WPKH_P2SH,
            AF_P2WSH_P2SH=AF_P2WSH_P2SH, AF_P2WSH=AF_P2WSH, AF_P2TR=AF_P2TR),
        'data_codecs': types.SimpleNamespace(),
        'data_codecs.qr_type': types.SimpleNamespace(QRType=types.SimpleNamespace(UR2=2)),
        'foundation': types.SimpleNamespace(ur=types.SimpleNamespace()),
    }
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)

    spec = importlib.util.spec_from_file_location(
        'wallets.generic_json_wallet', MODULES / 'wallets' / 'generic_json_wallet.py')
    generic = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(generic)
    return generic


def test_single_sig_export_keeps_the_multisig_keys(monkeypatch):
    # Sparrow imports this file as a multisig keystore too: it takes the section whose
    # name matches the multisig script type, so the BIP48 entries must stay.
    generic = _load(monkeypatch)

    msg, _ = generic.create_generic_json_wallet(sw_wallet={}, export_mode='microsd')
    data = json.loads(msg)

    assert [k for k in data if k.startswith('bip')] == [
        'bip44', 'bip49', 'bip84', 'bip48_1', 'bip48_2', 'bip86']
    assert data['bip48_1']['name'] == 'p2sh-p2wsh'
    assert data['bip48_1']['deriv'] == "m/48'/0'/0'/1'"
    assert data['bip48_2']['name'] == 'p2wsh'
    assert data['bip48_2']['deriv'] == "m/48'/0'/0'/2'"
    # Multisig keys have no first address of their own.
    assert data['bip48_2']['first'] is None
    assert data['bip84']['first'] == "address %d m/84'/0'/0'/0/0" % AF_P2WPKH
