# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Multisig change must be where the wallet looks for it (SFT-8765):
# - every cosigner key on the same suffix below its xpub, or the output is refused;
# - that suffix <0;1>/index, or cosigner/<0;1>/index for BIP45 with one of the wallet's
#   cosigners or the shared one, or the output shows as a payment for the user to review
#   instead of hiding as change;
# - a wallet registered as P2WSH or P2SH-P2WSH also only scans that script type; P2SH,
#   what an import falls back to when it names no format, takes any;
# - either way, the script must be the one the output pays, or the output is refused;
#   for P2WSH, that is its witness script.
# Inputs still accept any suffix: they spend what's already there.

import common
import trezorcrypto
from exceptions import (FatalPSBTIssue, FraudulentChangeOutput, CHANGE_ADDRESS_NOT_OURS,
                        CHANGE_MULTISIG_SETUP_MISMATCH)
from multisig_wallet import MultisigWallet
from public_constants import AF_P2SH, AF_P2WSH, AF_P2WSH_P2SH
from psbt import psbtOutputProxy
from serializations import CTxOut, hash160
from utils import keypath_to_str

H = 0x80000000
BIP48 = [48 | H, 0 | H, 0 | H, 2 | H]
BIP45 = [45 | H]
XFPS = (0x11111111, 0x22222222, 0x33333333)
MY_XFP = XFPS[0]
# A script no output in these tests pays to.
OTHER_SCRIPT = b'\x51'


class Mainnet:
    # Settings with no network set: Mainnet, the coin type of BIP48 above.
    def get(self, _key, default=None):
        return default


original_settings = common.settings
common.settings = Mainnet()


class Node:
    # A stand-in public node: its key is a hash of the cosigner and the path below its xpub.
    def __init__(self, xpub, depth, path=()):
        self.xpub = xpub
        self._depth = depth
        self.path = list(path)

    def depth(self):
        return self._depth

    def clone(self):
        return Node(self.xpub, self._depth, self.path)

    def derive(self, index, public):
        assert public
        self.path.append(index)

    def public_key(self):
        return key(self.xpub, self.path)


def key(xpub, suffix):
    return b'\x02' + trezorcrypto.sha256(('%s %s' % (xpub, suffix)).encode()).digest()


class Chain:
    def __init__(self, depth):
        self.depth = depth

    def deserialize_node(self, xpub, af):
        return Node(xpub, self.depth)


class Wallet:
    validate_script = MultisigWallet.validate_script
    scans_change = MultisigWallet.scans_change
    _cosigner_node = MultisigWallet._cosigner_node

    def __init__(self, account, addr_fmt=AF_P2SH):
        self.M, self.N = 2, 3
        self.addr_fmt = addr_fmt
        self.chain = Chain(len(account))
        deriv = keypath_to_str(account, skip=0)
        self.xpubs = [(xfp, deriv, 'xpub%d' % idx) for idx, xfp in enumerate(XFPS)]


class Output:
    validate = psbtOutputProxy.validate
    other_chain_path = psbtOutputProxy.other_chain_path

    def __init__(self, account, suffixes, wrapper=None, pays=None):
        # wrapper: legacy P2SH by default for BIP45, P2WSH for BIP48. pays: the script the
        # output really pays, when it isn't the one the PSBT gives.
        self.script, self.subpaths = script_and_subpaths(account, suffixes)
        self.tap_subpaths = None
        self.redeem_script = self.witness_script = None
        wrapper = wrapper or ('p2sh' if account == BIP45 else 'p2wsh')
        paid = pays or self.script
        p2wsh = b'\x00\x20' + trezorcrypto.sha256(paid).digest()
        if wrapper == 'p2sh':
            self.redeem_script = self.script
            script_pubkey = b'\xa9\x14' + hash160(paid) + b'\x87'
        elif wrapper == 'p2wsh':
            self.witness_script = self.script
            script_pubkey = p2wsh
        else:
            # P2SH-P2WSH: the PSBT gives the right redeem script for its witness script.
            self.witness_script = self.script
            self.redeem_script = b'\x00\x20' + trezorcrypto.sha256(self.script).digest()
            script_pubkey = b'\xa9\x14' + hash160(p2wsh) + b'\x87'
        self.is_change = False
        self.change_key = None
        self.txo = CTxOut(0, script_pubkey)

    def parse_subpaths(self, my_xfp):
        return 1

    def get(self, value):
        return value


def script_and_subpaths(account, suffixes):
    # A 2-of-3 script, keys sorted as BIP67 requires, and the PSBT's derivation map.
    keys = [key('xpub%d' % idx, suffix) for idx, suffix in enumerate(suffixes)]
    subpaths = {k: [XFPS[idx]] + account + suffix for idx, (k, suffix) in enumerate(zip(keys, suffixes))}
    script = b'\x52' + b''.join(b'\x21' + k for k in sorted(keys)) + b'\x53\xae'
    return script, subpaths


def is_change(account, suffix, wrapper=None, pays=None, addr_fmt=AF_P2SH):
    # Whether an output with every cosigner on this suffix is shown as change.
    wallet = Wallet(account, addr_fmt)
    output = Output(account, [suffix, suffix, suffix], wrapper, pays)
    output.validate(0, output.txo, MY_XFP, wallet)
    return output.is_change


def refused(reason, step):
    try:
        step()
    except FraudulentChangeOutput as exc:
        assert exc.args[0] == reason, exc.args[0]
        return True
    return False


# Where wallets look for change: shown as change. For BIP45, each of the wallet's three
# cosigners, and Copay's shared cosigner index.
for account, suffix in ((BIP48, [1, 7]), (BIP48, [0, 7]), (BIP45, [0, 1, 7]), (BIP45, [2, 1, 7]),
                        (BIP45, [0x7fffffff, 1, 7]), (BIP45, [1, 7])):
    assert is_change(account, suffix), (account, suffix)

# Ours, but where no wallet looks: shown as a payment. For BIP45, the first cosigner index
# past the wallet's, and the one below the shared index.
for account, suffix in ((BIP48, [1, 7, 4, 9]), (BIP48, [0, 1, 7]), (BIP48, [7, 7]), (BIP48, [7]),
                        (BIP48, []), (BIP45, [0, 7, 7]), (BIP45, [0, 1, 7, 4, 9]), (BIP45, [3, 1, 7]),
                        (BIP45, [0x7ffffffe, 1, 7])):
    assert not is_change(account, suffix), (account, suffix)

# Whatever the path and the wrapper, the script must be the one the output pays. Then the
# output is change or a payment; otherwise it's refused.
for account, suffix, expected in ((BIP48, [1, 7], True), (BIP48, [1, 7, 4, 9], False),
                                  (BIP45, [0, 1, 7], True), (BIP45, [3, 1, 7], False)):
    for wrapper in ('p2sh', 'p2wsh', 'p2sh-p2wsh'):
        case = (account, suffix, wrapper)
        assert is_change(account, suffix, wrapper) == expected, case
        assert refused(CHANGE_ADDRESS_NOT_OURS, lambda: is_change(account, suffix, wrapper, OTHER_SCRIPT)), case

# A P2WSH or P2SH-P2WSH wallet: change in its own script type, a payment under another
# wrapper, and refused whenever the output pays another script.
for addr_fmt, own in ((AF_P2WSH, 'p2wsh'), (AF_P2WSH_P2SH, 'p2sh-p2wsh')):
    for wrapper in ('p2sh', 'p2wsh', 'p2sh-p2wsh'):
        case = (addr_fmt, wrapper)
        assert is_change(BIP48, [1, 7], wrapper, addr_fmt=addr_fmt) == (wrapper == own), case
        assert refused(CHANGE_ADDRESS_NOT_OURS,
                       lambda: is_change(BIP48, [1, 7], wrapper, OTHER_SCRIPT, addr_fmt)), case

for account, same in ((BIP48, [1, 7]), (BIP45, [0, 1, 7])):
    wallet = Wallet(account)

    # One cosigner deeper, or on the other branch: refused as change, still a valid input.
    for odd in (same + [4, 9], same[:-2] + [0, 7]):
        output = Output(account, [same, odd, same])
        assert refused(CHANGE_MULTISIG_SETUP_MISMATCH, lambda: output.validate(0, output.txo, MY_XFP, wallet))
        assert wallet.validate_script(output.script, subpaths=output.subpaths) is None

# A P2WSH output whose script is given only as a redeem script is refused for the
# missing witness script, rather than failing while hashing it.
output = Output(BIP48, [[1, 7]] * 3)
output.redeem_script, output.witness_script = output.witness_script, None
try:
    output.validate(0, output.txo, MY_XFP, Wallet(BIP48))
except FatalPSBTIssue as exc:
    assert exc.args[0] == 'Missing witness script for output #0', exc.args[0]
else:
    raise AssertionError('P2WSH change without its witness script accepted')

common.settings = original_settings
return_value.write(b'OK')
