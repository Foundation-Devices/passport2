# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The details pages of a 2-of-3 multisig wallet and of a wallet policy show on a heap
# that a long session has left in small pieces, with no free block as large as their
# text.

import gc

import chains
import common
import lvgl as lv
import trezorcrypto
from display import Display
from multisig_wallet import MultisigWallet
from pages import LongTextPage
from public_constants import AF_P2SH, AF_P2WSH
from utils import xfp2str
from wallet_policy import MiniscriptPolicy

H = 0x80000000
PATH = "m/48'/0'/0'/2'"
# The abandon seed and two other BIP39 test vectors.
MNEMONICS = (
    'abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about',
    'legal winner thank year wave sausage worth useful legal winner thank yellow',
    'letter advice cage absurd amount doctor acoustic avoid letter advice cage above',
)


class UI:
    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        pass


def cosigner(mnemonic):
    # Fingerprint and xpub of the BIP48 P2WSH account.
    node = trezorcrypto.bip32.from_seed(trezorcrypto.bip39.seed(mnemonic, ''), 'secp256k1')
    xfp = node.my_fingerprint()
    for index in (48, 0, 0, 2):
        node.derive(index | H)
    return xfp, chains.get_chain('BTC').serialize_public(node, AF_P2SH)


def fragment_heap(holes, hole_size):
    # Fill the heap, leaving its free memory only in holes of hole_size bytes that can't
    # merge: every other block of a run is freed.
    gc.collect()
    blocks = [None] * (2 * holes)
    for i in range(len(blocks)):
        blocks[i] = bytearray(hole_size)
    ballast = [None] * 100000
    n = 0
    size = 1 << 20
    while size >= 16:
        while n < len(ballast):
            try:
                ballast[n] = bytearray(size)
            except MemoryError:
                break
            n += 1
        size //= 2
    for i in range(0, len(blocks), 2):
        blocks[i] = None
    gc.collect()
    return ballast, blocks


def take_blocks(size):
    taken = []
    while True:
        try:
            taken.append(bytearray(size))
        except MemoryError:
            return taken


def fits(size):
    try:
        bytearray(size)
        return True
    except MemoryError:
        return False


def show(parent, title, details):
    # As the flows show it.
    page = LongTextPage(card_header={'title': title}, text=details(), centered=True)
    page.mount(parent)
    page.lvgl_root.update_layout()
    page.unmount()


def show_fragmented(parent, title, details, size):
    # About the free memory of a device, in holes smaller than the text. Any LongTextPage
    # needs a 0.6 KB block for itself.
    held = fragment_heap(64 * 1024 // 768, 768)
    try:
        # Garbage freed after the fill can leave a block the text fits in: hold those too.
        taken = take_blocks(size)
        assert not fits(size)
        show(parent, title, details)
    finally:
        held = taken = None
        gc.collect()


cosigners = [cosigner(mnemonic) for mnemonic in MNEMONICS]
assert xfp2str(cosigners[0][0]) == '73C5DA0A'
wallet = MultisigWallet('Fragmented', (2, 3), [(xfp, PATH, xpub) for xfp, xpub in cosigners], 'fragmented',
                        addr_fmt=AF_P2WSH)
policy = MiniscriptPolicy('Fragmented', 'BTC', 'wsh(multi(2,@0/**,@1/**,@2/**))',
                          ['[%s%s]%s' % (xfp2str(xfp).lower(), PATH[1:], xpub) for xfp, xpub in cosigners], (0,))
# Measured here: a text built just before fragmenting can outlive the fill, then free a block its size.
wallet_size = len('\n'.join(wallet.format_details()))
policy_size = len('\n'.join(policy.format_details()))

Display()
original_ui = common.ui
common.ui = UI()
parent = lv.obj(lv.scr_act())
parent.set_size(230, 220)
parent.set_flex_flow(lv.FLEX_FLOW.COLUMN)
try:
    # The first run also imports what showing needs.
    show(parent, wallet.name, wallet.format_details)
    show(parent, 'Technical details', policy.format_details)

    show_fragmented(parent, wallet.name, wallet.format_details, wallet_size)
    show_fragmented(parent, 'Technical details', policy.format_details, policy_size)
finally:
    parent.delete()
    common.ui = original_ui

return_value.write(b'OK')
