# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host test for Envoy's Connect Wallet export."""

import importlib.util
import json
import sys
import types
from pathlib import Path


MODULES = Path(__file__).resolve().parents[2]
AF_CLASSIC = 1
AF_P2WPKH = 2
XFP = 0x0A1B2C3D


class _Node:
    def __init__(self, path):
        self.path = path


def _load_envoy(monkeypatch, sessions):
    class SensitiveValues:
        def __init__(self):
            self.derived = []
            sessions.append(self.derived)
            self.chain = types.SimpleNamespace(serialize_public=self.serialize_public)

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return False

        def derive_path(self, path):
            self.derived.append(path)
            return _Node(path)

        def serialize_public(self, node, addr_type):
            assert addr_type == AF_CLASSIC
            return 'xpub for ' + node.path

    values = {'xfp': XFP, 'device_name': 'Desk'}
    settings = types.SimpleNamespace(get=lambda key, default=None: values.get(key, default))
    system = types.SimpleNamespace(get_serial_number=lambda: 'serial',
                                   get_software_info=lambda: ('2.5.0',))
    modules = {
        'stash': types.SimpleNamespace(SensitiveValues=SensitiveValues),
        'ujson': json,
        'chains': types.SimpleNamespace(
            current_chain=lambda: types.SimpleNamespace(b44_cointype=0)),
        'common': types.SimpleNamespace(
            settings=settings, system=system,
            ui=types.SimpleNamespace(get_active_account=lambda: None)),
        'utils': types.SimpleNamespace(to_str=str, get_accounts_by_xfp=lambda xfp: [
            {'acct_num': 0, 'name': 'Primary'}]),
        'data_codecs': types.SimpleNamespace(),
        'data_codecs.qr_type': types.SimpleNamespace(QRType=types.SimpleNamespace(UR2=2)),
        'public_constants': types.SimpleNamespace(
            AF_CLASSIC=AF_CLASSIC, AF_P2WPKH=AF_P2WPKH, AF_P2TR=3),
        'foundation': types.SimpleNamespace(ur=types.SimpleNamespace()),
        'passport': types.SimpleNamespace(IS_COLOR=True),
        'wallets': types.ModuleType('wallets'),
        'wallets.utils': types.SimpleNamespace(get_bip_num_from_addr_type=None),
    }
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)

    spec = importlib.util.spec_from_file_location('wallets.envoy', MODULES / 'wallets' / 'envoy.py')
    envoy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(envoy)
    return envoy


def test_envoy_export_reads_the_seed_once_for_both_accounts(monkeypatch):
    # Each session reads the secret from the secure element and turns the words into
    # the seed, with nothing to show meanwhile but the spinner.
    sessions = []
    envoy = _load_envoy(monkeypatch, sessions)

    export, _ = envoy.create_envoy_export(addr_type=AF_P2WPKH, acct_num=0,
                                          export_mode='microsd')

    assert sessions == [["m/84'/0'/0'", "m/86'/0'/0'"]]
    data = json.loads(export)
    assert data['acct_name'] == 'Primary'
    assert data['bip84'] == {'derivation': "m/84'/0'/0'", 'xfp': XFP,
                             'xpub': "xpub for m/84'/0'/0'"}
    assert data['bip86'] == {'derivation': "m/86'/0'/0'", 'xfp': XFP,
                             'xpub': "xpub for m/86'/0'/0'"}
