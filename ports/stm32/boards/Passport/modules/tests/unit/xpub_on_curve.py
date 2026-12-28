# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# An xpub whose key isn't a point on the curve is refused when a multisig wallet or a
# wallet policy is imported: no address could ever be derived from it.

import chains
import tcc
import trezorcrypto
import ustruct
import utils

from multisig_wallet import MultisigWallet
from policy_errors import PolicyParseError
from public_constants import AF_CLASSIC, AF_P2SH, AF_P2WSH
from wallet_policy import MiniscriptPolicy

H = 0x80000000
PATH = (48 | H, H, H, 2 | H)
DERIVATION = "m/48'/0'/0'/2'"
BTC = chains.get_chain('BTC')
FIELD = 2 ** 256 - 2 ** 32 - 977


def account(seed_byte):
    seed = trezorcrypto.bip39.seed(trezorcrypto.bip39.from_data(bytes([seed_byte]) * 16), '')
    root = trezorcrypto.bip32.from_seed(seed, 'secp256k1')
    node = root.clone()
    for element in PATH:
        node.derive(element)
    return root.my_fingerprint(), node


def xpub_with_key(node, public_key, addr_fmt):
    raw = (ustruct.pack('>I', BTC.slip132[addr_fmt].pub) + bytes([node.depth()]) +
           ustruct.pack('>II', node.fingerprint(), node.child_num()) +
           node.chain_code() + public_key)
    assert len(raw) == 78
    return tcc.codecs.b58_encode(raw)


def compressed(prefix, x):
    return bytes([prefix]) + x.to_bytes(32, 'big')


def import_multisig(xpub):
    xpubs = []
    MultisigWallet.check_xpub(COSIGNER_XFP, xpub, DERIVATION, 'BTC', 0, xpubs)
    assert len(xpubs) == 1


def import_policy(template, xpub):
    keys = tuple("[%s/48'/0'/0'/2']%s" % (utils.xfp2str(xfp).lower(), key) for xfp, key in (
        (OUR_XFP, BTC.serialize_public(OURS, AF_P2SH)), (COSIGNER_XFP, xpub)))
    policy = MiniscriptPolicy('Vault', 'BTC', template, keys, (0,))
    assert policy.validate_extended_keys(BTC)


def refused(error, message, call, *args):
    try:
        call(*args)
    except error as exc:
        assert message in str(exc), str(exc)
    else:
        raise AssertionError('expected a refusal: ' + message)


OUR_XFP, OURS = account(1)
COSIGNER_XFP, COSIGNER = account(2)
TEMPLATES = (
    'wsh(or_d(pk(@0/**),and_v(v:pk(@1/**),older(65535))))',
    'tr(@0/**,and_v(v:pk(@1/**),older(65535)))',
)

# The key itself, then x = 1, which is also on the curve.
for public_key in (COSIGNER.public_key(), compressed(2, 1), compressed(3, 1)):
    for addr_fmt in (AF_CLASSIC, AF_P2WSH):
        import_multisig(xpub_with_key(COSIGNER, public_key, addr_fmt))
    for template in TEMPLATES:
        import_policy(template, xpub_with_key(COSIGNER, public_key, AF_CLASSIC))

real_x = COSIGNER.public_key()[1:]
for public_key in (
        compressed(2, 5),               # no point has this x
        compressed(3, 5),
        compressed(2, 0),
        compressed(2, FIELD + 1),       # x = 1, not reduced
        compressed(2, 2 ** 256 - 1),
        b'\x00' + real_x,               # not a compressed key's prefix
        b'\x04' + real_x,
        bytes(33)):
    for addr_fmt in (AF_CLASSIC, AF_P2WSH):
        refused(AssertionError, 'unable to parse xpub',
                import_multisig, xpub_with_key(COSIGNER, public_key, addr_fmt))
    for template in TEMPLATES:
        refused(PolicyParseError, 'Extended public key could not be decoded',
                import_policy, template, xpub_with_key(COSIGNER, public_key, AF_CLASSIC))

return_value.write(b'OK')
