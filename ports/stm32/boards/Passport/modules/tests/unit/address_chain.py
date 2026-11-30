# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The address explorer and the address search derive each address with one public step
# below the chain's node, not from the master key (SFT-8776). They must give the same
# addresses. Long work also keeps the screen drawing during flash I/O and between the
# levels of a key derivation.

import chains
import common
import progress
import stash
import trezorcrypto
import uasyncio as asyncio
from multisig_wallet import MultisigWallet
from public_constants import AF_CLASSIC, AF_P2WPKH, AF_P2WPKH_P2SH, AF_P2TR, AF_P2WSH
from sffile import SFFile
from stash import SensitiveValues
from utils import AddressChain, public_chain_node


class Session:
    # SensitiveValues on a fixed test seed, without the secure element.
    derive_path = SensitiveValues.derive_path
    register = SensitiveValues.register

    def __init__(self, seed=bytes(range(64))):
        self.node = trezorcrypto.bip32.from_seed(seed, 'secp256k1')
        self.chain = chains.current_chain()
        self.spots = []


class MockFlash:
    def __init__(self, size):
        self.data = bytearray(b'ÿ' * size)

    def read(self, address, buf):
        buf[:] = self.data[address:address + len(buf)]

    def write(self, address, buf):
        for i in range(len(buf)):
            self.data[address + i] &= buf[i]

    def is_busy(self):
        return False

    def wait_done(self):
        pass


def check_single_sig():
    # The same addresses as deriving each one from the master key.
    for purpose, addr_fmt in ((44, AF_CLASSIC), (49, AF_P2WPKH_P2SH), (84, AF_P2WPKH), (86, AF_P2TR)):
        account = "m/%d'/0'/0'" % purpose
        for change in (0, 1):
            sv = Session()
            chain_node = public_chain_node(sv, account, change)
            for idx in (0, 1, 7, 1000):
                node = chain_node.clone()
                node.derive(idx, True)
                expected = sv.chain.address(sv.derive_path('%s/%d/%d' % (account, change, idx)), addr_fmt)
                assert sv.chain.address(node, addr_fmt) == expected, (purpose, change, idx)


def check_multisig():
    # The same addresses as yield_addresses().
    xpubs = []
    for n in range(3):
        sv = Session(bytes([n]) * 64)
        node = sv.derive_path("m/48'/0'/0'/2'")
        xpubs.append((0x1000 + n, "m/48'/0'/0'/2'", sv.chain.serialize_public(node, AF_CLASSIC)))
    wallet = MultisigWallet('Test', (2, 3), xpubs, 1, addr_fmt=AF_P2WSH)
    for change in (0, 1):
        addresses = AddressChain(wallet.chain, True, wallet, change, None, None)
        for idx in (0, 5, 99):
            expected = list(wallet.yield_addresses(idx, 1, change_idx=change))[0][2]
            assert addresses.address(idx) == expected, (change, idx)


class WatchedChain:
    # The chain, noting each address it makes.
    def __init__(self, chain, events):
        self.chain = chain
        self.events = events

    def __getattr__(self, name):
        return getattr(self.chain, name)

    def address(self, node, addr_fmt):
        self.events.append('address')
        return self.chain.address(node, addr_fmt)


def check_search():
    # The single-sig search finds the address, and closes the session, which wipes the
    # seed, before deriving the first candidate.
    from tasks.search_for_address_task import search_for_address_task

    events = []

    class SearchSession(Session):
        def __init__(self):
            super().__init__()
            self.chain = WatchedChain(self.chain, events)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            events.append('closed')

    account = "m/84'/0'/0'"
    sv = Session()
    target = sv.chain.address(sv.derive_path(account + '/0/7'), AF_P2WPKH)
    results = []

    async def on_done(*result):
        results.append(result)

    saved = stash.SensitiveValues
    stash.SensitiveValues = SearchSession
    try:
        asyncio.run(search_for_address_task(on_done, account, 0, target, AF_P2WPKH, None, 0, 20, False))
    finally:
        stash.SensitiveValues = saved
    assert results == [(7, account + '/0/7', None)], results
    assert events[0] == 'closed' and events.count('closed') == 1, events
    assert events.count('address') == 8, events


def check_refreshes(refreshes):
    # The screen is refreshed between the levels of a derivation, and around flash I/O.
    Session().derive_path("m/84'/0'/0'/0/5")
    assert len(refreshes) == 5, len(refreshes)

    common.sf = MockFlash(4096)
    del refreshes[:]
    with SFFile(0, max_size=4096, pre_erased=True) as fd:
        fd.write(bytes(1000))
    assert len(refreshes) == 4, len(refreshes)      # one per 256-byte page

    del refreshes[:]
    fd = SFFile(0, length=1000, max_size=None, pre_erased=True)
    fd.read(100)
    fd.readinto(bytearray(100))
    assert len(refreshes) == 2, len(refreshes)


saved = (common.settings, progress.refresh, common.sf)
try:
    # chains.current_chain() reads the settings: mainnet without them.
    common.settings = {}
    check_single_sig()
    check_multisig()
    check_search()
    refreshes = []
    progress.refresh = lambda: refreshes.append(1)
    check_refreshes(refreshes)
finally:
    common.settings, progress.refresh, common.sf = saved

return_value.write(b'OK')
