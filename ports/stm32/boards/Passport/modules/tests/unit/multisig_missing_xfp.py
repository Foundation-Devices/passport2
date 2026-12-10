# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Some wallets export a cosigner's xpub without its master fingerprint, and
# coordinators then list it as 00000000, in the config and in each PSBT. One such
# cosigner is accepted and kept as 00000000, at any depth. It is never taken for
# Passport's own key, and its keys are still checked against its xpub.

import chains
import stash
import trezorcrypto

from multisig_wallet import MultisigWallet, make_redeem_script
from public_constants import AF_P2SH, AF_P2WSH

H = 0x80000000
MY_XFP = 0x12345678
ONLY_ONE = 'Only one cosigner can be imported without a fingerprint (xfp).'


def cosigner(seed_byte, path):
    seed = trezorcrypto.bip39.seed(trezorcrypto.bip39.from_data(bytes([seed_byte]) * 16), '')
    node = trezorcrypto.bip32.from_seed(seed, 'secp256k1')
    xfp = node.my_fingerprint()
    for element in path:
        node.derive(element)
    return xfp, btc.serialize_public(node, AF_P2SH)


def add(xpubs, xfp, xpub, deriv, my_xfp=MY_XFP):
    return MultisigWallet.check_xpub(xfp, xpub, deriv, 'BTC', my_xfp, xpubs)


def branch(xpub, suffix):
    node = btc.deserialize_node(xpub, AF_P2SH)
    node.derive(suffix[0], True)
    return node


def key(xpub, suffix):
    node = branch(xpub, suffix)
    node.derive(suffix[1], True)
    return node.public_key()


def refused(call, message):
    try:
        call()
    except AssertionError as exc:
        assert message in str(exc), str(exc)
    else:
        raise AssertionError('expected a refusal: ' + message)


class NoOwnKeyCheck:
    # The own-key check derives from the seed. A cosigner without a fingerprint
    # must never reach it.
    def __init__(self):
        raise AssertionError('own-key check ran for a missing fingerprint')


def check(path, deriv):
    # A 2-of-2 as a coordinator lists it: cosigner A under its fingerprint, B as
    # 00000000. C is a third key, which isn't in the wallet.
    (xfp_a, xpub_a), (xfp_b, xpub_b), (_, xpub_c) = (cosigner(n, path) for n in (1, 2, 3))

    xpubs = []
    assert not add(xpubs, xfp_a, xpub_a, deriv)
    assert not add(xpubs, 0, xpub_b, deriv)
    assert [xfp for xfp, _, _ in xpubs] == [xfp_a, 0], xpubs

    # validate_psbt_xpubs() passes 0 as Passport's fingerprint.
    assert not add([], 0, xpub_b, deriv, my_xfp=0)

    # Fingerprints tell cosigners apart, so a second missing one is refused.
    refused(lambda: add(xpubs, 0, xpub_c, deriv), ONLY_ONE)
    assert len(xpubs) == 2

    wallet = MultisigWallet('no-xfp', (2, 2), xpubs, 1, addr_fmt=AF_P2WSH)

    # An input on the receive branch, and change on the change branch. The PSBT
    # lists B as 00000000 too: that finds this wallet, and B's key must derive
    # from B's xpub.
    for suffix in ([0, 5], [1, 5]):
        paths = [[xfp_a] + path + suffix, [0] + path + suffix]
        assert wallet.matching_subpaths(paths)

        script = make_redeem_script(2, [branch(xpub_a, suffix), branch(xpub_b, suffix)], suffix[1])
        subpaths = {key(xpub_a, suffix): paths[0], key(xpub_b, suffix): paths[1]}
        assert wallet.validate_script(script, subpaths=subpaths, same_suffix=True) == suffix

    # A key that doesn't derive from B's xpub is refused under 00000000.
    suffix = [1, 5]
    script = make_redeem_script(2, [branch(xpub_a, suffix), branch(xpub_c, suffix)], suffix[1])
    subpaths = {key(xpub_a, suffix): [xfp_a] + path + suffix, key(xpub_c, suffix): [0] + path + suffix}
    refused(lambda: wallet.validate_script(script, subpaths=subpaths, same_suffix=True), 'wrong')

    return wallet, xfp_b


btc = chains.get_chain('BTC')
original_sensitive_values = stash.SensitiveValues
stash.SensitiveValues = NoOwnKeyCheck
try:
    check([48 | H, 0 | H, 0 | H, 2 | H], "m/48'/0'/0'/2'")

    # At depth one, the xpub has its parent's fingerprint, but B stays 00000000 as
    # the coordinator listed it: its PSBTs list B as 00000000, not by that one.
    wallet, xfp_b = check([45 | H], "m/45'")
    assert not wallet.matching_subpaths([[xfp_b, 45 | H, 0, 5]])
finally:
    stash.SensitiveValues = original_sensitive_values

return_value.write(b'OK')
