# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests of what a scan does with a QR code that has no data."""

import asyncio
import runpy
import sys
import types
from pathlib import Path

import pytest


MODULES = Path(__file__).resolve().parents[2]
EMPTY = 'This QR code is empty.'


@pytest.fixture
def scan(monkeypatch):
    shown = []

    class Flow:
        def __init__(self, initial_state=None, name=None):
            self.state = initial_state
            self.results = []

        def goto(self, state):
            self.state = state

        def set_result(self, result):
            self.results.append(result)

    class Page:
        def __init__(self, text=None, **kwargs):
            self.text = text

        async def show(self, **kwargs):
            shown.append(self.text)
            return True

    class ScanQRPage(Page):
        data = None

        async def show(self, **kwargs):
            return types.SimpleNamespace(data=self.data,
                                         is_unsupported=lambda: False,
                                         is_ur_too_big=lambda: False,
                                         is_failure=lambda: False,
                                         is_oversized=lambda: False)

    replacements = {
        'flows': {'Flow': Flow},
        'pages': {'ScanQRPage': ScanQRPage, 'ErrorPage': Page, 'LongErrorPage': Page},
        'foundation': {'ur': types.SimpleNamespace(Value=type('Value', (), {}))},
        'data_codecs.qr_type': {'QRType': types.SimpleNamespace(QR=0, UR2=1)},
        'errors': {'Error': types.SimpleNamespace()},
    }
    for name, attributes in replacements.items():
        module = types.ModuleType(name)
        module.__dict__.update(attributes)
        monkeypatch.setitem(sys.modules, name, module)

    flow_class = runpy.run_path(str(MODULES / 'flows/scan_qr_flow.py'))['ScanQRFlow']

    def run(data, **kwargs):
        ScanQRPage.data = data
        flow = flow_class(data_description='a Bitcoin address', **kwargs)
        asyncio.run(flow.scan())
        asyncio.run(flow.state())
        return flow.results, shown

    return run


# The camera returns an empty text for a QR code without data.
@pytest.mark.parametrize('data', ('', b'', None))
def test_empty_code_says_so(scan, data):
    assert scan(data, empty_message=EMPTY) == ([None], [EMPTY])


def test_empty_code_without_its_own_message(scan):
    assert scan('') == ([None], ['Scan failed.\nNo data found in this QR code. Expected a Bitcoin address.'])


@pytest.mark.parametrize('data', ('0', ' ', b'\x00'))
def test_code_with_data_is_returned(scan, data):
    assert scan(data, empty_message=EMPTY) == ([data], [])
