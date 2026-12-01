# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The removed experimental Taproot version also accepted a raw x-only internal key,
# which BIP388 doesn't allow. Records and imports with one stay refused now that
# Taproot policies are supported, without deleting what a user has stored.

import os
import json
import sys

import pytest

MODULES = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
if MODULES not in sys.path:
    sys.path.insert(0, MODULES)

from policy_errors import WalletPolicyError  # noqa: E402
from policy_transport import decode_policy_transport  # noqa: E402
from test_wallet_policy import DerivationChain, MockSettings, OwnedNode, KEY_INFO  # noqa: E402
from descriptor import append_checksum  # noqa: E402
from wallet_policy import (MiniscriptPolicy, WalletPolicyRegistry,  # noqa: E402
                           validate_backup_policy_records)


MY_XFP = int.from_bytes(bytes.fromhex('6738736c'), 'little')
TEMPLATE = 'tr(79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798,pk(@0/**))'


@pytest.fixture
def raw_key_policy():
    record = {'v': 1, 'id': 'raw-internal-key-policy', 'n': 'Tap Recovery',
              'net': 'BTC', 't': TEMPLATE, 'k': [KEY_INFO], 'o': [0]}
    transport = json.dumps({'format': 'passport-wallet-policy', 'version': 1,
                            'name': record['n'], 'network': 'BTC',
                            'template': TEMPLATE, 'keys': [KEY_INFO]})
    descriptor = append_checksum(TEMPLATE.replace('@0', KEY_INFO))
    return descriptor, record, transport


@pytest.mark.parametrize('transport_kind', ['descriptor', 'json', 'bytes', 'bytearray'])
def test_raw_internal_key_import_is_refused(raw_key_policy, transport_kind):
    descriptor, _, transport = raw_key_policy
    payload = {'descriptor': descriptor, 'json': transport,
               'bytes': transport.encode(), 'bytearray': bytearray(transport.encode())}[transport_kind]
    with pytest.raises(WalletPolicyError):
        decode_policy_transport(payload, DerivationChain(), MY_XFP,
                                lambda path: OwnedNode(KEY_INFO.split(']')[1]))


def test_raw_internal_key_records_stay_unused(raw_key_policy):
    _, record, _ = raw_key_policy
    with pytest.raises(WalletPolicyError):
        MiniscriptPolicy.deserialize(record)
    with pytest.raises(WalletPolicyError):
        validate_backup_policy_records([record], '6738736c', None, None)
    settings = MockSettings()
    settings.set('wallet_policies', [record])
    registry = WalletPolicyRegistry(settings)
    assert list(registry.iter_policies()) == []
    assert len(registry.invalid_records) == 1
    assert registry.get(record['id']) is None
    assert settings.get('wallet_policies') == [record]
