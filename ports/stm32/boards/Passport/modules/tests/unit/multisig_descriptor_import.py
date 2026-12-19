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
from ubinascii import hexlify
from utils import xfp2str, str2xfp, str_to_keypath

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

    await bsms_files(plain_keys)

    return_value.write(b'OK')


# BIP-129's example wallet (test vector 2), with its first address.
VECTOR_XPUB = ('xpub6FL8FhxNNUVnG64YurPd16AfGyvFLhh7S2uSsDqR3Qfcm6o9jtcMYwh6Dvmc'
               'BF9qozxNQmTCVvWtxLpKTnhVLN3Pgnu2D3pAoXYFgVyd8Yz')
VECTOR_RECORD = '''BSMS 1.0
wsh(sortedmulti(2,[1cf0bf7e/48'/0'/0'/2']%s/**,[4fc1dd4a/48'/0'/0'/2']xpub6EebMbEps7ZcV3FYEnddRsvrFWDrt2tiPmCeM7pPXQE\
mphvq9ZfJ1LWFUDjf3vxCeBuPrfyGrMazWUsYsetrnHatQZVLJH7LsgCjtMqdzgj/**))
/0/*,/1/*
bc1qrgc6p3kylfztu06ysl752gwwuekhvtfh9vr7zg43jvu60mutamcsv948ej''' % VECTOR_XPUB


class VectorSigner(OwnSeed):
    # Passport as the vector's signer 1: its fingerprint, and its key at the vector's path.
    def get(self, key, default=None):
        return str2xfp('1cf0bf7e') if key == 'xfp' else default

    def derive_path(self, deriv):
        assert deriv == "m/48'/0'/0'/2'", deriv
        return btc.deserialize_node(VECTOR_XPUB, AF_P2SH)


def bsms(desc, address, branches='/0/*,/1/*'):
    return '\n'.join(('BSMS 1.0', desc, branches, address))


async def bsms_files(plain_keys):
    # A BSMS file holds a descriptor, its branches and the wallet's first receive
    # address, which must match the keys.
    common.settings, stash.SensitiveValues = VectorSigner(), VectorSigner
    try:
        wallet = await MultisigWallet.from_file(VECTOR_RECORD)
    finally:
        common.settings, stash.SensitiveValues = Settings(), OwnSeed
    assert (wallet.M, wallet.N, wallet.addr_fmt, wallet.name) == (2, 2, AF_P2WSH, '2-of-2')
    assert wallet.first_address == VECTOR_RECORD.split('\n')[-1]
    assert 'First' not in wallet.format_overview()[0]
    await verify_first_address(wallet)

    # Sparrow writes the keys with /<0;1>/* and a checksum. Nunchuk has written /**
    # templates, and now xpub/* with "No path restrictions" and a receive address.
    sparrow = append_checksum('wsh(sortedmulti(2,%s))' % plain_keys)
    plain = await MultisigWallet.from_file(sparrow)
    receive, change = plain.chain_nodes(0), plain.chain_nodes(1)
    first = plain.address_at(receive, 0)[0]
    template = 'wsh(sortedmulti(2,%s))' % plain_keys.replace(BRANCHES, '/**')
    nunchuk = 'wsh(sortedmulti(2,%s))' % plain_keys.replace(BRANCHES, '/*')
    for record in (bsms(sparrow, first), bsms(sparrow, first, 'No path restrictions'),
                   bsms(sparrow, first.upper()), bsms(sparrow, first).replace('\n', '\r\n') + '\r\n',
                   bsms(template, first), bsms(append_checksum(template), first),
                   bsms(nunchuk, first, 'No path restrictions'),
                   bsms(append_checksum(nunchuk), first, 'No path restrictions')):
        wallet = await MultisigWallet.from_file(record)
        assert wallet.xpubs == plain.xpubs and wallet.first_address == first, record
        # Both branches, whatever the file calls them.
        for branch, nodes in ((0, receive), (1, change)):
            assert wallet.address_at(wallet.chain_nodes(branch), 5)[0] == plain.address_at(nodes, 5)[0], record
        assert wallet.name == '2-of-3'
    # A wallet from any other file has no first address, and import doesn't ask about one.
    await verify_first_address(plain)

    # Base58 addresses must match exactly.
    legacy = append_checksum('sh(sortedmulti(2,%s))' % plain_keys)
    legacy_wallet = await MultisigWallet.from_file(legacy)
    legacy_first = legacy_wallet.address_at(legacy_wallet.chain_nodes(0), 0)[0]
    assert (await MultisigWallet.from_file(bsms(legacy, legacy_first))).first_address == legacy_first

    # Refusals.
    mismatch = "doesn't match the one Passport calculated from the wallet keys."
    for address in (plain.address_at(receive, 1)[0], plain.address_at(change, 0)[0], 'none',
                    first[:8] + first[8:].upper()):
        await refused(bsms(sparrow, address), mismatch)
    for address in (legacy_first.lower(), legacy_first.upper()):
        assert address != legacy_first
        await refused(bsms(legacy, address), mismatch)
    bad = append_checksum(template)
    await refused(bsms(bad[:-1] + ('q' if bad[-1] != 'q' else 'p'), first), 'checksum does not match')
    bad = append_checksum(nunchuk)
    await refused(bsms(bad[:-1] + ('q' if bad[-1] != 'q' else 'p'), first, 'No path restrictions'),
                  'checksum does not match')
    # xpub/* with a first address that isn't the wallet's first receive address: the one right
    # below the xpubs, as xpub/* strictly reads, receive address 1 and change address 0.
    direct = [btc.deserialize_node(xpub, AF_P2SH) for _, _, xpub in plain.xpubs]
    for address in (plain.address_at(direct, 0)[0], plain.address_at(receive, 1)[0], plain.address_at(change, 0)[0]):
        await refused(bsms(nunchuk, address, 'No path restrictions'), mismatch)
    # A branch missing, keys on one branch, or endings that differ from key to key.
    receive_only = 'wsh(sortedmulti(2,%s))' % plain_keys.replace(BRANCHES, '/0/*')
    mixed = 'wsh(sortedmulti(2,%s))' % plain_keys.replace(BRANCHES, '/*', 1)
    part_receive = 'wsh(sortedmulti(2,%s))' % plain_keys.replace(BRANCHES, '/*', 1).replace(BRANCHES, '/0/*')
    for desc, branches in ((template, 'No path restrictions'), (template, '/0/*'), (sparrow, '/0/*'),
                           (nunchuk, '/0/*,/1/*'), (nunchuk, '/0/*'), (receive_only, 'No path restrictions'),
                           (mixed, 'No path restrictions'), (part_receive, 'No path restrictions')):
        await refused(bsms(desc, first, branches), 'requires both standard address paths')
    await refused(bsms('wsh(multi(2,%s))' % plain_keys, first), 'Only sortedmulti')
    await refused(bsms(sparrow, first).replace('BSMS 1.0', 'BSMS 2.0'), 'incomplete or uses an unsupported version')
    await refused('\n'.join(('BSMS 1.0', sparrow, first)), 'incomplete or uses an unsupported version')
    await refused(hexlify(bytes(range(100))).decode(), 'is encrypted. Export an unencrypted copy')


class Page:
    # Each page import shows, as (title, text), and the answer it gets.
    shown = []
    answers = []

    def __init__(self, text=None, card_header=None, **_kwargs):
        Page.shown.append(((card_header or {}).get('title'), text))

    async def show(self):
        return Page.answers.pop(0)


async def run_task(_text, task, args=()):
    # spinner_task without the spinner: runs the task and returns what it reports.
    results = []

    async def on_done(*result):
        results.append(result)

    await task(on_done, *args)
    return results[0]


def shown_characters(markup):
    # The characters a recolored text shows, in order, without its colour commands
    # ('#rrggbb text#') or the spacing and line breaks between them.
    return ''.join(part[7:] for part in markup.split('#') if part[6:7] == ' ')


async def verify_first_address(wallet):
    # A wallet from a BSMS file shows its full first address on its own page after
    # Confirm Import. It is saved once if the user confirms that page and the import,
    # and never if they cancel either.
    import pages
    import tasks
    import utils
    import flows.import_multisig_wallet_flow as flow_module
    from flows import ImportMultisigWalletFlow

    verify = ['Verify First Address'] if wallet.first_address else []
    titles = ['Confirm Import'] + verify + [wallet.name, None]
    runs = [([True] * len(titles), titles, True), ([True] * (len(titles) - 1) + [False], titles, False)]
    if verify:
        runs.append(([True, False], ['Confirm Import'] + verify, False))
    saves = []

    async def save(on_done, saved):
        saves.append(saved)
        await on_done(None)

    originals = (flow_module.LongTextPage, flow_module.ErrorPage, pages.LongQuestionPage, pages.QuestionPage,
                 tasks.save_multisig_wallet_task, utils.spinner_task)
    flow_module.LongTextPage = flow_module.ErrorPage = pages.LongQuestionPage = pages.QuestionPage = Page
    tasks.save_multisig_wallet_task, utils.spinner_task = save, run_task
    try:
        for answers, shown, saved in runs:
            Page.shown, Page.answers = [], answers
            saves.clear()
            assert await ImportMultisigWalletFlow(wallet).run() == saved
            assert [title for title, _ in Page.shown] == shown and not Page.answers, Page.shown
            assert saves == ([wallet] if saved else []), saves
            if verify:
                text = Page.shown[1][1]
                end = text.find('\n\n')
                assert shown_characters(text[:end]) == wallet.first_address, text
                assert text[end:] == '\n\nCheck that every cosigner shows the same address.', text
    finally:
        (flow_module.LongTextPage, flow_module.ErrorPage, pages.LongQuestionPage, pages.QuestionPage,
         tasks.save_multisig_wallet_task, utils.spinner_task) = originals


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
