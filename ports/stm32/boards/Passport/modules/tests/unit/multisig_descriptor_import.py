# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A multisig wallet can be imported as a sortedmulti descriptor in sh(wsh(...)),
# wsh(...) or sh(...), as coordinators export it. Casa's comes without a checksum,
# with SLIP-132 Ypubs, and gives its own key's fingerprint but not its path. Such a
# cosigner is kept under the path 'm': any PSBT path is accepted for it, but its
# keys must still derive from its xpub.

import common
import passport
import stash
import tcc
import trezorcrypto
import ustruct
import uasyncio as asyncio

import chains
from descriptor import append_checksum
from multisig_wallet import MultisigWallet, make_redeem_script, validate_backup_multisig_records
from public_constants import AF_P2SH, AF_P2WSH, AF_P2WSH_P2SH
from utils import xfp2str, str_to_keypath

H = 0x80000000
BRANCHES = '/<0;1>/*'


def root(seed_byte):
    seed = trezorcrypto.bip39.seed(trezorcrypto.bip39.from_data(bytes([seed_byte]) * 16), '')
    return trezorcrypto.bip32.from_seed(seed, 'secp256k1')


def derive(node, path):
    node = node.clone()
    for element in path:
        node.derive(element)
    return node


MINE = root(1)
MY_XFP = MINE.my_fingerprint()
btc = chains.get_chain('BTC')


class Settings:
    def get(self, key, default=None):
        return MY_XFP if key == 'xfp' else default


class OwnSeed:
    # The own-key check derives Passport's key from the seed.
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def derive_path(self, deriv):
        return derive(MINE, str_to_keypath(0, deriv)[1:])


def cosigner(node, path, addr_fmt=AF_P2WSH_P2SH):
    # Fingerprint, and xpub as the descriptor writes it, SLIP-132 like Casa's.
    return node.my_fingerprint(), btc.serialize_public(derive(node, path), addr_fmt)


def origin(xfp, path_text):
    return '[%s%s]' % (xfp2str(xfp).lower(), path_text)


def branch(xpub, suffix):
    node = btc.deserialize_node(xpub, AF_P2SH)
    node.derive(suffix[0], True)
    return node


def key(xpub, suffix):
    node = branch(xpub, suffix)
    node.derive(suffix[1], True)
    return node.public_key()


def psbt_xpub(xfp, path, xpub):
    # A PSBT's global xpub: its key is fingerprint and path, its value the BIP32 bytes.
    node = btc.deserialize_node(xpub, AF_P2SH)
    raw = (ustruct.pack('>I', 0x0488B21E) + bytes([node.depth()]) +
           ustruct.pack('>II', node.fingerprint(), node.child_num()) +
           node.chain_code() + node.public_key())
    assert tcc.codecs.b58_encode(raw) == btc.serialize_public(node, AF_P2SH)
    return ustruct.pack('<%dI' % (1 + len(path)), xfp, *path), raw


async def refused(config, message):
    try:
        await MultisigWallet.from_file(config)
    except AssertionError as exc:
        assert message in str(exc), str(exc)
    else:
        raise AssertionError('expected a refusal: ' + message)


async def run_tests():
    casa_path = [49, 0, 2]
    a_root, casa_root = root(2), root(3)
    xfp_a, xpub_a = cosigner(a_root, casa_path)
    # Casa's key is three levels deep, under a path it doesn't give.
    casa_hidden = [7, 8, 9]
    xfp_casa, xpub_casa = cosigner(casa_root, casa_hidden)
    _, xpub_mine = cosigner(MINE, casa_path)

    keys = [origin(xfp_a, '/49/0/2') + xpub_a + BRANCHES,
            origin(xfp_casa, '/') + xpub_casa + BRANCHES,
            origin(MY_XFP, '/49/0/2') + xpub_mine + BRANCHES]
    casa = 'sh(wsh(sortedmulti(2,%s)))' % ','.join(keys)

    # Casa's descriptor, as it exports it: no checksum, no name.
    wallet = await MultisigWallet.from_file(casa)
    assert (wallet.M, wallet.N, wallet.addr_fmt, wallet.name) == (2, 3, AF_P2WSH_P2SH, '2-of-3')
    assert [(xfp, deriv) for xfp, deriv, _ in wallet.xpubs] == \
        [(xfp_a, 'm/49/0/2'), (xfp_casa, 'm'), (MY_XFP, 'm/49/0/2')], wallet.xpubs
    assert wallet.my_deriv == 'm/49/0/2'
    assert 'Unknown path' in '\n'.join(wallet.format_details())

    # A PSBT lists Casa's key under its real path. That finds this wallet, and its key
    # must derive from Casa's xpub. Cosigner A's path is still checked.
    xpub_casa_plain = wallet.xpubs[1][2]
    for suffix in ([0, 5], [1, 5]):
        paths = [[xfp_a] + casa_path + suffix, [xfp_casa] + casa_hidden + suffix,
                 [MY_XFP] + casa_path + suffix]
        assert wallet.matching_subpaths(paths)
        nodes = [branch(xpub, suffix) for _, _, xpub in wallet.xpubs]
        script = make_redeem_script(2, nodes, suffix[1])
        subpaths = {key(xpub, suffix): path for (_, _, xpub), path in zip(wallet.xpubs, paths)}
        assert wallet.validate_script(script, subpaths=subpaths, same_suffix=True) == suffix

    # Cosigner A under another path is a different wallet.
    paths[0] = [xfp_a, 49, 0, 3] + suffix
    assert not wallet.matching_subpaths(paths)

    # A key that doesn't derive from Casa's xpub is refused under its fingerprint.
    other = cosigner(root(4), casa_hidden, AF_P2SH)[1]
    suffix = [0, 5]
    nodes = [branch(wallet.xpubs[0][2], suffix), branch(other, suffix), branch(wallet.xpubs[2][2], suffix)]
    script = make_redeem_script(2, nodes, suffix[1])
    subpaths = {key(wallet.xpubs[0][2], suffix): [xfp_a] + casa_path + suffix,
                key(other, suffix): [xfp_casa] + casa_hidden + suffix,
                key(wallet.xpubs[2][2], suffix): [MY_XFP] + casa_path + suffix}
    try:
        wallet.validate_script(script, subpaths=subpaths, same_suffix=True)
    except AssertionError as exc:
        assert 'wrong' in str(exc), str(exc)
    else:
        raise AssertionError('a key not derived from the xpub was accepted')

    # The PSBT's global xpubs give Casa's real path, and the xpub must still match.
    wallet.validate_psbt_xpubs([psbt_xpub(xfp_a, casa_path, wallet.xpubs[0][2]),
                                psbt_xpub(xfp_casa, casa_hidden, xpub_casa_plain),
                                psbt_xpub(MY_XFP, casa_path, wallet.xpubs[2][2])])
    try:
        wallet.validate_psbt_xpubs([psbt_xpub(xfp_a, casa_path, wallet.xpubs[0][2]),
                                    psbt_xpub(xfp_casa, casa_hidden, other),
                                    psbt_xpub(MY_XFP, casa_path, wallet.xpubs[2][2])])
    except AssertionError as exc:
        assert 'xpub wrong' in str(exc), str(exc)
    else:
        raise AssertionError('a different xpub for the pathless cosigner was accepted')

    # Passport's export of this wallet imports again, and its backup record is kept.
    again = await MultisigWallet.from_file(wallet.to_file())
    assert again.xpubs == wallet.xpubs and again.addr_fmt == AF_P2WSH_P2SH
    record = wallet.serialize()
    kept = validate_backup_multisig_records([record], MY_XFP,
                                            lambda path: derive(MINE, path))
    assert kept == [record], kept

    # A checksum, when given, must match. A name line can come with the descriptor.
    for named in ('Name: Vault\n' + append_checksum(casa), append_checksum(casa) + '\nName: Vault'):
        wallet = await MultisigWallet.from_file(named)
        assert wallet.name == 'Vault' and wallet.N == 3
    bad = append_checksum(casa)
    bad = bad[:-1] + ('q' if bad[-1] != 'q' else 'p')
    await refused(bad, 'checksum does not match')

    # wsh and sh, with hardened BIP48 paths written with h, and keys as xpubs.
    bip48 = [48 | H, 0 | H, 0 | H, 2 | H]
    plain = [cosigner(node, bip48, AF_P2SH) for node in (root(2), root(3), MINE)]
    plain_keys = ','.join(origin(xfp, '/48h/0h/0h/2h') + xpub + BRANCHES for xfp, xpub in plain)
    for start, addr_fmt in (('wsh(', AF_P2WSH), ('sh(', AF_P2SH)):
        desc = append_checksum('%ssortedmulti(2,%s)%s' % (start, plain_keys, ')' * start.count('(')))
        wallet = await MultisigWallet.from_file(desc)
        assert wallet.addr_fmt == addr_fmt, desc
        assert all(deriv == "m/48'/0'/0'/2'" for _, deriv, _ in wallet.xpubs)

    # Refusals.
    await refused('wsh(multi(2,%s))' % plain_keys, 'Only sortedmulti')
    await refused('wsh(sortedmulti(2,%s))' % plain_keys.replace(BRANCHES, '/0/5'), 'must end in')
    # One branch only, or keys on different branches: the imported wallet would sign for
    # and recognize change on both branches, which such a descriptor doesn't describe.
    for ending in ('/0/*', '/1/*'):
        await refused('wsh(sortedmulti(2,%s))' % plain_keys.replace(BRANCHES, ending), 'must end in')
        await refused('wsh(sortedmulti(2,%s))' % plain_keys.replace(BRANCHES, ending, 1), 'must end in')
    await refused('wsh(sortedmulti(2,%s)' % plain_keys, 'Unbalanced')
    await refused('wsh(sortedmulti(x,%s))' % plain_keys, 'Bad threshold')
    # Passport's own key needs its path, to be checked against the seed.
    await refused(casa.replace(origin(MY_XFP, '/49/0/2'), origin(MY_XFP, '/')), 'path length')
    # A descriptor gives the keys, policy and format itself: none of these lines may
    # come with it, before or after. The key line comes with the Derivation line it
    # would need on its own.
    key_line = "Derivation: m/48'/0'/0'/2'\n%s: %s" % (xfp2str(plain[0][0]), plain[0][1])
    for extra in (key_line, 'Policy: 1 of 3', 'Format: P2WSH', "Derivation: m/49'/0'/2'"):
        await refused(extra + '\n' + casa, 'only come with a Name line')
        await refused(casa + '\n' + extra, 'only come with a Name line')
    await refused(casa + '\n' + casa, 'only come with a Name line')

    return_value.write(b'OK')


original_settings = common.settings
original_noise = common.noise
original_sensitive_values = stash.SensitiveValues
original_get_passphrase = stash.get_passphrase
common.settings = Settings()
# Import gives each wallet a random ID. Unit tests run without main.py setting this.
common.noise = passport.Noise()
stash.SensitiveValues = OwnSeed
stash.get_passphrase = lambda: ''
try:
    asyncio.run(run_tests())
finally:
    common.settings = original_settings
    common.noise = original_noise
    stash.SensitiveValues = original_sensitive_values
    stash.get_passphrase = original_get_passphrase
