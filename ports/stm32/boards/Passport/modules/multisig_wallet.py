# SPDX-FileCopyrightText: © 2022 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# SPDX-FileCopyrightText: 2018 Coinkite, Inc. <coldcardwallet.com>
# SPDX-License-Identifier: GPL-3.0-only
#
# (c) Copyright 2018 by Coinkite Inc. This file is part of Coldcard <coldcardwallet.com>
# and is covered by GPLv3 license found in COPYING.
#
# multisig_wallet.py - MultisigWallet class (data only -- no UI code)


import progress
import stash
import chains
import ustruct
import ure
import tcc
from ubinascii import hexlify as b2a_hex
from utils import xfp2str, str2xfp, cleanup_deriv_path, keypath_to_str, str_to_keypath, swab32
from public_constants import (AF_P2SH, AF_P2WSH_P2SH, AF_P2WSH, AFC_SCRIPT,
                              MUSIG_DEFAULT, MUSIG_SKIP, MUSIG_REQUIRE, MAX_SIGNERS)
from constants import MAX_MULTISIG_NAME_LEN
from exceptions import FatalPSBTIssue
from opcodes import OP_CHECKMULTISIG
import trezorcrypto

# Most nodes MultisigWallet._cosigner_node() keeps: each cosigner's xpub, and the node
# above the leaf for each branch in use. That's 3 per cosigner for receive and change,
# 45 at the 15-cosigner maximum. Past the limit a node is derived without being kept,
# so a PSBT spread over many branches can't fill the heap.
_MAX_COSIGNER_NODES = const(48)

# The BIP45 cosigner index of the branch all cosigners share, as Copay and other BitPay
# wallets use it, besides one branch per cosigner.
BIP45_SHARED_COSIGNER = 0x7fffffff

# For a saved wallet whose MAC doesn't match (registration_mac.REFUSED).
CANT_VERIFY = "This multisig wallet can't be verified. Delete it and import it again from your coordinator."

# The descriptors that describe a multisig wallet, and its address format. sh(wsh(
# goes first, as sh( would match it too. Only sortedmulti: Passport sorts the keys
# in each script (BIP67).
_DESCRIPTOR_FORMATS = (
    ('sh(wsh(sortedmulti(', AF_P2WSH_P2SH),
    ('wsh(sortedmulti(', AF_P2WSH),
    ('sh(sortedmulti(', AF_P2SH),
)

# Below each xpub, the wallet's keys are on the receive and change branches. A wallet
# record has no way to keep a descriptor to one branch (/0/* or /1/*): it would sign and
# recognize change on both. So only descriptors with both branches are imported.
_DESCRIPTOR_KEY_ENDING = '/<0;1>/*'

# A BSMS file (BIP-129's descriptor record), as Nunchuk and Sparrow export a wallet:
#   BSMS 1.0
#   wsh(sortedmulti(2,[xfp/48'/0'/0'/2']xpub.../**,...))
#   /0/*,/1/*
#   bc1q...     (the wallet's first receive address)
# The keys end in /** with the branches on the next line, or in /<0;1>/*. Nunchuk ends them
# in /* right after the xpub, with "No path restrictions", for a wallet on both branches.
_BSMS_BRANCHES = '/0/*,/1/*'
_BSMS_ANY_PATH = 'No path restrictions'
_BSMS_ADDRESS_PATHS = 'Passport requires both standard address paths:\n\nReceive: /0/*\nChange: /1/*'


def read_bsms_record(text):
    # Returns (descriptor, first address) for a BSMS file, or None for any other file.
    text = text.strip()
    if not text.startswith('BSMS'):
        # An encrypted record is all hex: its MAC, then the ciphertext.
        if len(text) > 64 and all(ch in '0123456789abcdefABCDEF' for ch in text):
            raise AssertionError('This BSMS file is encrypted. Export an unencrypted copy from your wallet '
                                 'software and try again.')
        return None

    lines = [ln.strip() for ln in text.split('\n')]
    assert len(lines) == 4 and lines[0] == 'BSMS 1.0', \
        'This BSMS file is incomplete or uses an unsupported version. Export a new BSMS 1.0 file and try again.'
    _, desc, branches, address = lines
    # The checksum covers the keys as written, before their endings change below.
    from descriptor import split_checksum
    try:
        desc, _ = split_checksum(desc, require=False)
    except ValueError as exc:
        raise AssertionError(str(exc))

    if '/**' in desc:
        assert branches == _BSMS_BRANCHES, _BSMS_ADDRESS_PATHS
        desc = desc.replace('/**', _DESCRIPTOR_KEY_ENDING)
    elif branches == _BSMS_ANY_PATH and _DESCRIPTOR_KEY_ENDING not in desc:
        # Read strictly, xpub/* gives the addresses right below the xpub. The first address
        # check refuses a file that means those. Keys on one branch (/0/*) aren't the wallet's.
        for key in desc.split(',')[1:]:
            path = key.split(']')[-1].rstrip(')')
            assert path.endswith('/*') and path.count('/') == 1, _BSMS_ADDRESS_PATHS
        desc = desc.replace('/*', _DESCRIPTOR_KEY_ENDING)
    else:
        assert branches in (_BSMS_BRANCHES, _BSMS_ANY_PATH) and \
            desc.count('/*') == desc.count(_DESCRIPTOR_KEY_ENDING), _BSMS_ADDRESS_PATHS
    return desc, address


def parse_multisig_descriptor(desc):
    # A multisig wallet as a descriptor, as coordinators export it:
    #   sh(wsh(sortedmulti(2,[xfp/48'/0'/0'/1']xpub.../<0;1>/*,...)))#checksum
    # Returns (addr_fmt, M, [(xfp, deriv, xpub), ...]), the keys as a config file
    # lists them, for MultisigWallet.check_xpub().
    # - The checksum is optional, since Casa leaves it out, but must match if given.
    # - A key without an origin has no fingerprint (0), as in a config file.
    # - A key without a path, as Casa gives its own ([xfp/]), gets 'm', which
    #   check_xpub() takes as an unknown path.
    from descriptor import split_checksum
    try:
        body, _ = split_checksum(desc, require=False)
    except ValueError as exc:
        raise AssertionError(str(exc))

    for start, addr_fmt in _DESCRIPTOR_FORMATS:
        if body.startswith(start):
            break
    else:
        raise AssertionError('Only sortedmulti descriptors in sh, wsh or sh(wsh) can be imported.')

    end = ')' * start.count('(')
    assert body.endswith(end), 'Unbalanced descriptor.'
    args = body[len(start):-len(end)].split(',')
    assert args[0].isdigit(), 'Bad threshold in descriptor.'

    return addr_fmt, int(args[0]), [_parse_descriptor_key(arg) for arg in args[1:]]


def _parse_descriptor_key(text):
    assert text.endswith(_DESCRIPTOR_KEY_ENDING), \
        'Descriptor keys must end in /<0;1>/*, for the receive and change branches.'
    text = text[:-len(_DESCRIPTOR_KEY_ENDING)]

    if not text.startswith('['):
        return 0, 'm', text

    close = text.find(']')
    assert close > 0, 'Key origin is missing its closing bracket.'
    origin = text[1:close].split('/', 1)
    try:
        assert len(origin[0]) == 8
        xfp = str2xfp(origin[0])
    except BaseException:
        raise AssertionError('Bad key fingerprint in descriptor.')
    deriv = cleanup_deriv_path(origin[1] if len(origin) > 1 else '')
    return xfp, deriv, text[close + 1:]


def disassemble_multisig_mn(redeem_script):
    # pull out just M and N from script. Simple, faster, no memory.

    assert MAX_SIGNERS == 15, 'MAX_SIGNERS must be 15'
    assert redeem_script[-1] == OP_CHECKMULTISIG, 'need CHECKMULTISIG'

    M = redeem_script[0] - 80
    N = redeem_script[-2] - 80

    return M, N


def disassemble_multisig(redeem_script):
    # Take apart a standard multisig's redeem/witness script, and return M/N and public keys
    # - only for multisig scripts, not general purpose
    # - expect OP_1 (pk1) (pk2) (pk3) OP_3 OP_CHECKMULTISIG for 1 of 3 case
    # - returns M, N, (list of pubkeys)
    # - for very unlikely/impossible asserts, dont document reason; otherwise do.
    from serializations import disassemble

    M, N = disassemble_multisig_mn(redeem_script)
    assert 1 <= M <= N <= MAX_SIGNERS, 'M/N range'
    assert len(redeem_script) == 1 + (N * 34) + 1 + 1, 'bad len'

    # generator function
    dis = disassemble(redeem_script)

    # expect M value first
    ex_M, opcode = next(dis)
    assert ex_M == M and opcode is None, 'bad M'

    # need N pubkeys
    pubkeys = []
    for idx in range(N):
        data, opcode = next(dis)
        assert opcode is None and len(data) == 33, 'Opcode with wrong data length'
        assert data[0] == 0x02 or data[0] == 0x03, 'Y val'
        pubkeys.append(data)

    assert len(pubkeys) == N, "Wrong pubkeys length"

    # next is N value
    ex_N, opcode = next(dis)
    assert ex_N == N and opcode is None, "Bad ex_N and opcode"

    # finally, the opcode: CHECKMULTISIG
    data, opcode = next(dis)
    assert opcode == OP_CHECKMULTISIG, "Bad opcode"

    # must have reached end of script at this point
    try:
        next(dis)
        raise AssertionError("too long")
    except StopIteration:
        # expected, since we're reading past end
        pass

    return M, N, pubkeys


def make_redeem_script(M, nodes, subkey_idx):
    # take a list of BIP32 nodes, and derive Nth subkey (subkey_idx) and make
    # a standard M-of-N redeem script for that. Always applies BIP67 sorting.
    N = len(nodes)
    assert 1 <= M <= N <= MAX_SIGNERS, 'M/N range'

    pubkeys = []
    for n in nodes:
        copy = n.clone()
        copy.derive(subkey_idx, True)
        # 0x21 = 33 = len(pubkey) = OP_PUSHDATA(33)
        pubkeys.append(b'\x21' + copy.public_key())
        progress.refresh()

    pubkeys.sort()

    # serialize redeem script
    pubkeys.insert(0, bytes([80 + M]))
    pubkeys.append(bytes([80 + N, OP_CHECKMULTISIG]))

    return b''.join(pubkeys)


class MultisigWallet:
    # Capture the info we need to store long-term in order to participate in a
    # multisig wallet as a co-signer.
    # - can be saved to nvram
    # - can be imported from a simple text file
    # - can be displayed to user in a menu (and deleted)
    # - required during signing to verify change outputs
    # - can reconstruct any redeem script from this
    # Challenges:
    # - can be big, taking big % of 4k storage in nvram
    # - complex object, want to have flexibility going forward
    FORMAT_NAMES = [
        (AF_P2SH, 'p2sh'),
        (AF_P2WSH, 'p2wsh'),
        (AF_P2WSH_P2SH, 'p2sh-p2wsh'),  # new name
        (AF_P2WSH_P2SH, 'p2wsh-p2sh'),  # old name
    ]

    # The first address a BSMS file gives, checked on import and shown before saving.
    first_address = None

    def __init__(self, name, m_of_n, xpubs, id, addr_fmt=AF_P2SH, chain_type='BTC', deriv=None):
        self.storage_idx = -1

        self.name = name[:MAX_MULTISIG_NAME_LEN]
        assert len(m_of_n) == 2, "Bad m_of_n length"
        self.M, self.N = m_of_n
        self.chain_type = chain_type or 'BTC'
        assert len(xpubs[0]) == 3, "Bad xpubs[0] length"
        self.xpubs = xpubs                  # list of (xfp(int), deriv, xpub(str))
        self.id = id                        # Unique id to associate multisig info with an account
        self.addr_fmt = addr_fmt            # address format for wallet
        self.my_deriv = deriv
        self.mac = None                     # see registration_mac.py

        # calc useful cache value: numeric xfp+subpath, with lookup
        self.xfp_paths = {}
        for xfp, deriv, _ in self.xpubs:
            self.xfp_paths[xfp] = str_to_keypath(xfp, deriv)

        assert len(self.xfp_paths) == self.N, 'Duplicate XFP'         # not supported

    @classmethod
    def render_addr_fmt(cls, addr_fmt):
        for k, v in cls.FORMAT_NAMES:
            if k == addr_fmt:
                return v.upper()
        return '?'

    @property
    def chain(self):
        return chains.get_chain(self.chain_type)

    @classmethod
    def get_trust_policy(cls):
        from utils import get_multisig_policy
        return get_multisig_policy()

    def serialize(self):
        # return a JSON-able object
        from common import noise

        opts = dict()
        if self.addr_fmt != AF_P2SH:
            opts['ft'] = self.addr_fmt
        if self.chain_type != 'BTC':
            opts['ch'] = self.chain_type
        if self.mac:
            opts['mac'] = self.mac

        # Data compression: most legs will all use same derivation.
        # put a int(0) in place and set option 'pp' to be derivation
        # (used to be common_prefix assumption)
        pp = list(sorted(set(d for _, d, _ in self.xpubs)))
        if len(pp) == 1:
            # generate old-format data, to preserve firmware downgrade path
            xp = [(a, c) for a, deriv, c in self.xpubs]
            opts['pp'] = pp[0]
        else:
            # allow for distinct deriv paths on each leg
            opts['d'] = pp
            xp = [(a, pp.index(deriv), c) for a, deriv, c in self.xpubs]

        return (self.name, (self.M, self.N), xp, opts, self.id, self.my_deriv)

    @classmethod
    def deserialize(cls, vals, idx=-1):
        # take json object, make instance.
        name, m_of_n, xpubs, opts, id, deriv = vals

        # TODO: This looks like CC legacy code - we can probably remove
        if len(xpubs[0]) == 2:
            # promote from old format to new: assume common prefix is the derivation
            # for all of them
            # PROBLEM: we don't have enough info if no common prefix can be assumed
            common_prefix = opts.get('pp', None)
            if not common_prefix:
                # TODO: this should raise a warning, not supported anymore
                common_prefix = 'm'
            xpubs = [(a, common_prefix, b) for a, b in xpubs]
        else:
            # new format decompression
            if 'd' in opts:
                derivs = opts.get('d', None)
                xpubs = [(a, derivs[b], c) for a, b, c in xpubs]

        rv = cls(name, m_of_n, xpubs, id, addr_fmt=opts.get('ft', AF_P2SH),
                 chain_type=opts.get('ch', 'BTC'), deriv=deriv)
        rv.storage_idx = idx
        rv.mac = opts.get('mac')

        return rv

    def mac_fields(self):
        # What decides the wallet's addresses and signing. Not the name, so a rename
        # keeps the MAC.
        fields = ['multisig', self.M, self.N, self.addr_fmt, self.chain_type]
        for cosigner in self.xpubs:
            fields.extend(cosigner)
        return fields

    @classmethod
    def iter_wallets(cls, M=None, N=None, not_idx=None, addr_fmt=None, chain_type=None):
        # yield MS wallets we know about, that match at least right M,N if known,
        # and whose MAC matches (see registration_mac.py)
        from registration_mac import VERIFIED
        for ms, state in cls.list_states(M, N, not_idx, addr_fmt, chain_type):
            if state == VERIFIED:
                yield ms

    @classmethod
    def list_states(cls, M=None, N=None, not_idx=None, addr_fmt=None, chain_type=None):
        # Each matching wallet with its registration_mac state, used or not.
        # - this is only place we should be searching this list, please!!
        from common import settings
        from registration_mac import RegistrationKey
        lst = settings.get('multisig', [])
        found = []

        with RegistrationKey() as key:
            for idx, rec in enumerate(lst):
                if idx == not_idx:
                    # ignore one by index
                    continue

                if M or N:
                    # peek at M/N
                    has_m, has_n = tuple(rec[1])
                    if M is not None and has_m != M:
                        continue
                    if N is not None and has_n != N:
                        continue

                if addr_fmt is not None:
                    opts = rec[3]
                    af = opts.get('ft', AF_P2SH)
                    if af != addr_fmt:
                        continue

                if chain_type is not None and rec[3].get('ch', 'BTC') != chain_type:
                    continue

                ms = cls.deserialize(rec, idx)
                found.append((ms, key.state(ms)))

        return found

    def in_backups(self):
        # Backups leave out the wallets of a passphrase (see render_backup_contents()).
        from common import settings
        return settings.get('root_xfp') in self.xfp_paths

    def get_xfp_paths(self):
        # return list of lists [xfp, *deriv]
        return list(self.xfp_paths.values())

    @classmethod
    def find_match(cls, M, N, xfp_paths, addr_fmt=None, chain_type=None):
        # Find index of matching wallet
        # - xfp_paths is list of lists: [xfp, *path] like in psbt files
        # - M and N must be known
        # - returns instance, or None if not found
        for rv in cls.iter_wallets(M, N, addr_fmt=addr_fmt, chain_type=chain_type):
            if rv.matching_subpaths(xfp_paths):
                return rv

        return None

    @classmethod
    def find_candidates(cls, xfp_paths, addr_fmt=None, M=None, chain_type=None):
        # Return a list of matching wallets for various M values.
        # - xpfs_paths hsould already be sorted
        # - returns set of matches, of any M value

        # we know N, but not M at this point. A wallet with a different N
        # only shares some cosigners, so it is a different wallet.
        N = len(xfp_paths)

        matches = []
        for rv in cls.iter_wallets(M=M, N=N, addr_fmt=addr_fmt, chain_type=chain_type):
            if rv.matching_subpaths(xfp_paths):
                matches.append(rv)

        return matches

    def matching_subpaths(self, xfp_paths):
        # Does this wallet use same set of xfp values, and
        # the same prefix path per-each xfp, as indicated
        # xfp_paths (unordered)?
        # - could also check non-prefix part is all non-hardened
        for x in xfp_paths:
            if x[0] not in self.xfp_paths:
                return False
            prefix = self.xfp_paths[x[0]]

            if len(x) < len(prefix):
                # PSBT specs a path shorter than wallet's xpub
                # print('path len: %d vs %d' % (len(prefix), len(x)))
                return False

            comm = len(prefix)
            if tuple(prefix[:comm]) != tuple(x[:comm]):
                # xfp => maps to wrong path
                # print('path mismatch:\n%r\n%r\ncomm=%d' % (prefix[:comm], x[:comm], comm))
                return False

        return True

    def assert_matching(self, M, N, xfp_paths):
        # compare in-memory wallet with details recovered from PSBT
        # - xfp_paths must be sorted already
        assert (self.M, self.N) == (M, N), "M/N mismatch"
        assert len(xfp_paths) == N, "XFP count"
        assert self.matching_subpaths(xfp_paths), "wrong XFP/derivs"

    @classmethod
    def quick_check(cls, M, N, xfp_xor):
        # quicker? USB method.
        rv = []
        for ms in cls.iter_wallets(M, N):
            x = 0
            for xfp in ms.xfp_paths.keys():
                x ^= xfp
            if x != xfp_xor:
                continue

            return True

        return False

    @classmethod
    def get_all(cls):
        # return them all, as a generator
        return cls.iter_wallets()

    @classmethod
    def get_count(cls):
        from common import settings
        lst = settings.get('multisig', [])
        return len(lst)

    @classmethod
    def get_by_idx(cls, nth):
        # instance from index number (used in menu), if its MAC matches
        from registration_mac import VERIFIED
        ms, state = cls.get_state_by_idx(nth)
        return ms if state == VERIFIED else None

    @classmethod
    def get_state_by_idx(cls, nth):
        from common import settings
        from registration_mac import RegistrationKey
        lst = settings.get('multisig', [])
        try:
            obj = lst[nth]
        except IndexError:
            return None, None

        ms = cls.deserialize(obj, nth)
        with RegistrationKey() as key:
            return ms, key.state(ms)

    @classmethod
    def get_by_id(cls, id):
        # instance from unique id
        from common import settings

        lst = settings.get('multisig', [])
        # print('get_by_id(): settings.multisig={}'.format(lst))

        for idx, v in enumerate(lst):
            if v[4] == id:
                return cls.get_by_idx(idx)

        return None

    @classmethod
    def get_by_xfp(cls, xfp):
        lst = cls.get_all()
        lst_by_xfp = []

        for ms in lst:
            for xpub in ms.xpubs:
                if xfp == xpub[0]:  # XFP entry in the multisig's xpub tuple
                    lst_by_xfp.append(ms)
                    break

        return lst_by_xfp

    @classmethod
    def delete_by_id(cls, id):
        from utils import to_str
        from common import settings

        lst = settings.get('multisig', [])
        # print('delete_by_id(): BEFORE: settings.multisig={}'.format(to_str(lst)))

        for idx, v in enumerate(lst):
            if v[4] == id:
                del lst[idx]
                # print('delete_by_id(): AFTER:  settings.multisig={}'.format(to_str(lst)))
                settings.set('multisig', lst)
                # Assumes caller will call save if it's important to do immediately
                # We do this as part of updating 'accounts' too, so we only want one save call.

    def has_similar(self):
        # check if we already have a saved duplicate to this proposed wallet
        # - return (name_change, diff_items, count_similar) where:
        #   - name_change is existing wallet that has exact match, different name
        #   - diff_items: text list of similarity/differences
        #   - count_similar: same N, same xfp+paths

        lst = self.get_xfp_paths()
        c = self.find_match(self.M, self.N, lst, addr_fmt=self.addr_fmt)
        if c:
            # All details are same: M/N, paths, addr fmt
            if self.xpubs != c.xpubs:
                return None, ['xpubs'], 0
            elif self.name == c.name:
                return None, [], 1
            else:
                return c, ['name'], 0

        similar = MultisigWallet.find_candidates(lst)
        if not similar:
            # no matches, good.
            return None, [], 0

        # See if the xpubs are changing, which is risky... other differences like
        # name are okay.
        diffs = set()
        name_diff = None
        for c in similar:
            if c.M != self.M:
                diffs.add('M differs')
            if c.addr_fmt != self.addr_fmt:
                diffs.add('address type')
            if c.name != self.name:
                diffs.add('name')
            if c.xpubs != self.xpubs:
                diffs.add('xpubs')

        return None, diffs, len(similar)

    def find_unverified(self):
        # A saved copy of this wallet, under any name or cosigner order, whose MAC doesn't
        # match, and its registration_mac state.
        from registration_mac import VERIFIED
        for ms, state in self.list_states(self.M, self.N, addr_fmt=self.addr_fmt):
            if state != VERIFIED and ms.chain_type == self.chain_type and sorted(ms.xpubs) == sorted(self.xpubs):
                return ms, state
        return None, None

    def xpubs_with_xfp(self, xfp):
        # return set of indexes of xpubs with indicated xfp
        return set(xp_idx for xp_idx, (wxfp, _, _) in enumerate(self.xpubs)
                   if wxfp == xfp)

    def yield_addresses(self, start_idx, count, change_idx=0):
        # Assuming a suffix of /0/0 on the defined prefix's, yield
        # possible deposit addresses for this wallet. Never show
        # user the resulting addresses because we cannot be certain
        # they are valid and could be signed. And yet, dont blank too many
        # spots or else an attacker could grid out a suitable replacement.
        nodes = self.chain_nodes(change_idx)

        # indicate path used (for UX)
        paths = ["(m=%s)/%s/%d/{idx}" % (xfp2str(xfp), deriv, change_idx)
                 for xfp, deriv, _ in self.xpubs]

        idx = start_idx
        while count:
            addr, script = self.address_at(nodes, idx)

            yield idx, [p.format(idx=idx) for p in paths], addr, script

            idx += 1
            count -= 1

    def chain_nodes(self, change_idx):
        # Each cosigner's public node for one chain: receive (0) or change (1). Every
        # address of that chain is then one public derivation per cosigner below these.
        assert self.addr_fmt, 'no addr fmt known'

        nodes = []
        for xfp, deriv, xpub in self.xpubs:
            node = self.chain.deserialize_node(xpub, AF_P2SH)
            node.derive(change_idx, True)
            nodes.append(node)
            progress.refresh()
        return nodes

    def address_at(self, nodes, idx):
        # The address and script at idx, below the nodes from chain_nodes().
        script = make_redeem_script(self.M, nodes, idx)
        return self.chain.p2sh_address(self.addr_fmt, script), script

    def validate_script(self, redeem_script, subpaths=None, xfp_paths=None, same_suffix=False):
        # Check we can generate all pubkeys in the redeem script, raise on errors.
        # - working from pubkeys in the script, because duplicate XFP can happen
        #
        # redeem_script: what we expect and we were given
        # subpaths: pubkey => (xfp, *path)
        # xfp_paths: (xfp, *path) in same order as pubkeys in redeem script
        # same_suffix: require every cosigner's path below its xpub to be the same, as
        #   for change, and return that suffix. A wallet derives each address's keys
        #   along one suffix, such as <change>/<index>; a cosigner key elsewhere puts
        #   the funds where the wallet never looks.

        used = set()
        suffix = None
        ch = self.chain

        M, N, pubkeys = disassemble_multisig(redeem_script)
        assert M == self.M and N == self.N, 'wrong M/N in script'

        for pk_order, pubkey in enumerate(pubkeys):
            check_these = []

            if subpaths:
                # in PSBT, we are given a map from pubkey to xfp/path, use it
                # while remembering it's potentially one-2-many
                # TODO: this could be simpler now
                assert pubkey in subpaths, "unexpected pubkey"
                xfp, *path = subpaths[pubkey]

                for xp_idx, (wxfp, _, xpub) in enumerate(self.xpubs):
                    if wxfp != xfp:
                        continue
                    if xp_idx in used:
                        continue      # only allow once
                    check_these.append((xp_idx, path))
            else:
                # Without PSBT, USB caller must provide xfp+path
                # in same order as they occur inside redeem script.
                # Working solely from the redeem script's pubkeys, we
                # wouldn't know which xpub to use, nor correct path for it.
                xfp, *path = xfp_paths[pk_order]

                for xp_idx in self.xpubs_with_xfp(xfp):
                    if xp_idx in used:
                        continue      # only allow once
                    check_these.append((xp_idx, path))

            here = None
            too_shallow = False
            for xp_idx, path in check_these:
                # matched fingerprint, try to make pubkey that needs to match
                node, dp = self._cosigner_node(ch, xp_idx, path)

                # print("%s => deriv=%s dp=%d len(path)=%d path=%s" %
                #        (xfp2str(xfp), self.xpubs[xp_idx][1], dp, len(path), path))

                if node is None:
                    # obscure case: xpub isn't deep enough to represent
                    # indicated path... not wrong really.
                    too_shallow = True
                    continue

                found_pk = node.public_key()

                # Document path(s) used. Not sure this is useful info to user tho.
                # - Do not show what we can't verify: we don't really know the hardeneded
                #   part of the path from fingerprint to here.
                here = '(m=%s)\n' % xfp2str(xfp)
                if dp != len(path):
                    here += 'm' + ('/_' * dp) + keypath_to_str(path[dp:], '/', 0)

                if found_pk != pubkey:
                    # Not a match but not an error by itself, since might be
                    # another dup xfp to look at still.

                    # print('pk mismatch: %s => %s != %s' % (
                    #                here, b2a_hex(found_pk), b2a_hex(pubkey)))
                    continue

                if same_suffix:
                    if suffix is None:
                        suffix = path[dp:]
                    elif path[dp:] != suffix:
                        raise AssertionError('pk#%d derives along %s, not %s' % (
                            pk_order + 1, keypath_to_str(path[dp:], 'm/', 0),
                            keypath_to_str(suffix, 'm/', 0)))

                used.add(xp_idx)
                break
            else:
                msg = 'pk#%d wrong' % (pk_order + 1)
                if not check_these:
                    msg += ', unknown XFP'
                elif here:
                    msg += ', tried: ' + here
                if too_shallow:
                    msg += ', too shallow'
                raise AssertionError(msg)

            if pk_order:
                # verify sorted order
                assert bytes(pubkey) > bytes(pubkeys[pk_order - 1]), 'BIP67 violation'

        assert len(used) == self.N, 'not all keys used: %d of %d' % (len(used), self.N)

        return suffix

    def scans_change(self, suffix):
        # Whether wallets look for change at this suffix below the xpubs: <0;1>/index,
        # or, below BIP45's m/45', cosigner/<0;1>/index. BIP45 discovery looks on one
        # branch per cosigner, 0 to N-1, and Copay-style wallets on the shared one too.
        # Change anywhere else would be shown as change, but no wallet would ever find
        # it (SFT-8765).
        if len(suffix) == 3 and all(deriv == "m/45'" for _, deriv, _ in self.xpubs):
            if not (suffix[0] < self.N or suffix[0] == BIP45_SHARED_COSIGNER):
                return False
            suffix = suffix[1:]
        return len(suffix) == 2 and suffix[0] in (0, 1)

    def _cosigner_node(self, ch, xp_idx, path):
        # Public node for this cosigner's key at path, or (None, depth) when the xpub
        # is deeper than the path. The decoded xpub and the node one level above the
        # leaf are cached on this wallet, so each further input on the same branch
        # costs one public derivation per cosigner instead of decoding the xpub and
        # deriving every level again. These are public keys; nothing secret is kept.
        cache = getattr(self, '_cosigner_nodes', None)
        if cache is None:
            cache = {}
            self._cosigner_nodes = cache

        base = cache.get(xp_idx)
        if base is None:
            base = ch.deserialize_node(self.xpubs[xp_idx][-1], AF_P2SH)
            assert base, "Missing node"
            if len(cache) < _MAX_COSIGNER_NODES:
                cache[xp_idx] = base
        dp = base.depth()
        if not (0 <= dp <= len(path)):
            return None, dp

        rest = path[dp:]
        for sp in rest:
            assert not (sp & 0x80000000), 'hard deriv'
        if not rest:
            return base.clone(), dp

        key = (xp_idx, tuple(rest[:-1]))
        parent = cache.get(key)
        if parent is None:
            parent = base.clone()
            for sp in rest[:-1]:
                parent.derive(sp, True)     # works in-place
            if len(cache) < _MAX_COSIGNER_NODES:
                cache[key] = parent
        node = parent.clone()
        node.derive(rest[-1], True)
        return node, dp

    @classmethod
    def from_file(cls, config, name=None):
        from utils import spinner_task
        from tasks import apply_passphrase_task, delay_task
        # Given a simple text file, parse contents and create instance (unsaved).
        # format is:         label: value
        # where label is:
        #       name: nameforwallet
        #       policy: M of N
        #       format: p2sh  (+etc)
        #       derivation: m/45'/0     (common prefix)
        #       (8digithex): xpub of cosigner
        #
        # quick checks:
        # - name: 1-20 ascii chars
        # - M of N line (assume N of N if not spec'd)
        # - xpub: any bip32 serialization we understand, but be consistent
        #
        from common import settings

        my_xfp = settings.get('xfp')
        deriv = None
        xpubs = []
        M, N = -1, -1
        has_mine = 0
        addr_fmt = AF_P2SH
        my_deriv = None
        expect_chain = chains.current_chain().ctype
        # A descriptor gives the policy, format and keys itself, so it may only come
        # with a Name line, before or after it.
        only_name = 'A descriptor can only come with a Name line, import aborted.'
        has_descriptor = False
        has_config = False
        given = set()

        if isinstance(config, (bytes, bytearray)):
            config = config.decode('utf-8')

        # A BSMS file comes down to its descriptor, and the first address it gives is
        # checked against the wallet below.
        first_address = None
        bsms = read_bsms_record(config)
        if bsms:
            config, first_address = bsms

        lines = config.split('\n')

        for ln in lines:
            # A descriptor lists all the keys, and may come with a Name line. It is read
            # before comments are removed, since its checksum starts with '#'.
            desc = ln.strip()
            if first_address or desc.startswith('sh(') or desc.startswith('wsh('):
                assert not has_descriptor and not has_config, only_name
                has_descriptor = True
                addr_fmt, M, keys = parse_multisig_descriptor(desc)
                N = len(keys)
                for xfp, key_deriv, xpub in keys:
                    if cls.check_xpub(xfp, xpub, key_deriv, expect_chain, my_xfp, xpubs):
                        my_deriv = key_deriv
                        has_mine += 1
                continue

            # remove comments
            ln = desc
            comm = ln.find('#')
            if comm == 0:
                # Some wallets write the keys' derivation path in a comment. Any other
                # setting in one was turned off by whoever wrote it.
                ln = ln[1:]
                if ln.split(':', 1)[0].strip().lower() != 'derivation':
                    continue
            elif comm != -1 and ln[0:4] != "Name":
                if not ln[comm + 1:comm + 2].isdigit():
                    ln = ln[0:comm]

            ln = ln.strip()

            if ':' not in ln:
                if 'pub' in ln:
                    # pointless optimization: allow bare xpub if we can calc xfp
                    label = '0' * 8
                    value = ln
                else:
                    # complain?
                    # if ln: print("no colon: " + ln)
                    continue
            else:
                label, value = ln.split(':', 1)
                label = label.strip().lower()

            value = value.strip()

            # Each of these is for the whole wallet, so a second one contradicts the first.
            # A Derivation line is only for the keys below it, and can come again.
            if label in ('name', 'policy', 'format'):
                assert label not in given, \
                    'More than one %s line, import aborted.' % (label[0].upper() + label[1:])
                given.add(label)

            if label in ('policy', 'derivation', 'format') or len(label) == 8:
                assert not has_descriptor, only_name
                has_config = True

            if label == 'name':
                name = value
            elif label == 'policy':
                try:
                    # accepts: 2 of 3    2/3    2,3    2 3   etc
                    mat = ure.search(r'(\d+)\D*(\d+)', value)
                    assert mat, "Missing mat"
                    M = int(mat.group(1))
                    N = int(mat.group(2))
                    assert 1 <= M <= N <= MAX_SIGNERS, "M/N range"
                except BaseException:
                    raise AssertionError('Bad policy line, import aborted.')

            elif label == 'derivation':
                # reveal the path derivation for following key(s)
                try:
                    assert value, 'No value'
                    deriv = cleanup_deriv_path(value)
                except BaseException as exc:
                    raise AssertionError('Bad derivation line: ' + str(exc) + ', import aborted.')

            elif label == 'format':
                # pick segwit vs. classic vs. wrapped version
                value = value.lower()
                for fmt_code, fmt_label in cls.FORMAT_NAMES:
                    if value == fmt_label:
                        addr_fmt = fmt_code
                        break
                else:
                    raise AssertionError('Bad format line, import aborted.')
            elif len(label) == 8:
                try:
                    xfp = str2xfp(label)
                except BaseException:
                    # complain?
                    # print("Bad xfp: " + ln)
                    continue

                # deserialize, update list and lots of checks
                is_mine = cls.check_xpub(xfp, value, deriv, expect_chain, my_xfp, xpubs)
                if is_mine:
                    # HACK: We need to know which deriv path is for our XPUB when creating a new account
                    #       This is ugly, but avoids
                    my_deriv = deriv  # Use the last-parsed (pattern is Derivation, then XFP: XPUB
                    has_mine += 1

        assert len(xpubs), 'No XPUBS found. Import aborted.'

        if M == N == -1:
            # default policy: all keys
            N = M = len(xpubs)

        # The fonts draw only printable ASCII, and spacing alone mustn't tell two names apart.
        name = ' '.join((name or '').split()) or '%d-of-%d' % (M, N)
        assert all(' ' <= ch <= '~' for ch in name), 'Name must be ASCII, and 1 to 20 characters long. Import aborted.'
        name = name[:MAX_MULTISIG_NAME_LEN]

        assert 1 <= M <= N <= MAX_SIGNERS, 'M of N parameters out of bounds, import aborted'
        assert N == len(xpubs), 'wrong # of xpubs, expect %d' % N
        assert addr_fmt & AFC_SCRIPT, 'must use script style addr fmt'

        # check we're included... do not insert ourselves, even tho we
        # have enough info, simply because other signers need to know my xpubkey anyway
        assert has_mine != 0, 'File does not include a key owned by this Passport, import aborted'
        assert has_mine == 1, 'User key included more than once, import aborted'

        from common import noise
        # Hacky way to give the wallet a unique ID and pass it back to the New Account flow for correlation
        unique_id = bytearray(8)
        noise.random_bytes(unique_id, noise.MCU)
        unique_id = b2a_hex(unique_id).decode('utf-8')

        # TODO: why does this band-aid "multisig object is not iterable" error?
        passphrase = stash.get_passphrase()
        if passphrase != '':
            await spinner_task('Checking Multisig Config', apply_passphrase_task, args=[passphrase])

        # done. have all the parts
        wallet = cls(name, (M, N), xpubs, unique_id, addr_fmt=addr_fmt, chain_type=expect_chain, deriv=my_deriv)

        if first_address:
            # A changed file must also change this address, so the cosigners compare it.
            # Bech32 may be all uppercase but never mixed case (BIP-173). Base58 is exact.
            addr, _ = wallet.address_at(wallet.chain_nodes(0), 0)
            if addr_fmt == AF_P2WSH and first_address == first_address.upper():
                first_address = first_address.lower()
            assert addr == first_address, "The first receive address in this file doesn't match the one " \
                "Passport calculated from the wallet keys.\n\nDon't use this file. Ask your coordinator for a new one."
            wallet.first_address = addr

        return wallet

    def to_file(self):
        from public_constants import MULTISIG_EXPORT_TEMPLATE, MULTISIG_DERIV_TEMPLATE
        file_string = MULTISIG_EXPORT_TEMPLATE.format(self.name,
                                                      self.M,
                                                      self.N,
                                                      self.render_addr_fmt(self.addr_fmt))

        for xfp, deriv, xpub in self.xpubs:
            file_string += MULTISIG_DERIV_TEMPLATE.format(deriv, xfp2str(xfp), xpub)

        return file_string

    @classmethod
    def check_xpub(cls, xfp, xpub, deriv, expect_chain, my_xfp, xpubs):
        # Shared code: consider an xpub for inclusion into a wallet, if ok, append
        # to list: xpubs with a tuple: (xfp, deriv, xpub)
        # return T if it's our own key
        # - deriv can be None, and in very limited cases can recover derivation path
        # - could enforce all same depth, and/or all depth >= 1, but
        #   seems like more restrictive than needed, so "m" is allowed

        try:
            # Note: addr fmt detected here via SLIP-132 isn't useful
            node, chain, _ = import_xpub(xpub)
        except BaseException:
            raise AssertionError('unable to parse xpub')

        # print('node={}'.format(node))
        # print('node.private_key()={}'.format(node.private_key()))
        # print('xfp={}'.format(xfp))
        # print('xpub={}'.format(xpub))
        # print('expect_chain={}'.format(expect_chain))
        # print('my_xfp={}'.format(my_xfp))
        # print('xpubs={}'.format(xpubs))

        # assert node.private_key() == None       # 'no privkeys plz'

        # Each cosigner must be a different key, whatever fingerprint it is
        # listed under. Compare x-coordinates, as Passport Prime does.
        key = node.public_key()[1:]
        for _, _, accepted in xpubs:
            assert import_xpub(accepted)[0].public_key()[1:] != key, 'Duplicate cosigner key.'

        assert chain.ctype == expect_chain, \
            "The imported chain type doesn't match passport's current chain."  # 'wrong chain'

        depth = node.depth()

        if depth == 1 and xfp:
            # The xpub records its parent's fingerprint, here the master's. fingerprint()
            # reads it big-endian; Passport keeps fingerprints little-endian.
            assert swab32(node.fingerprint()) == xfp, 'xfp depth=1 wrong'

        if not xfp:
            # Some wallets, like Ledger Live, export a cosigner's xpub without its master
            # fingerprint, and coordinators list it as 00000000, in the config and in each
            # PSBT. Passport finds a cosigner's xpub by the fingerprint a PSBT gives, so it
            # stays 00000000, even at depth one, where the xpub has its parent's. Passport
            # can't check another cosigner's fingerprint anyway: inputs and change are
            # checked against keys derived from the xpubs. Fingerprints tell cosigners
            # apart, so only one can be missing.
            assert all(other for other, _, _ in xpubs), \
                'Only one cosigner can be imported without a fingerprint (xfp).'

        # In most cases, we cannot verify the derivation path because it's hardened
        # and we know none of the private keys involved.
        if depth == 1:
            # but derivation is implied at depth==1
            guess = keypath_to_str([node.child_num()], skip=0)

            if deriv and deriv != 'm':
                assert guess == deriv, 'Guess %s != Deriv %s' % (guess, deriv)
            else:
                deriv = guess

        assert deriv, 'empty deriv'         # or force to be 'm'?
        assert deriv[0] == 'm', "deriv must start with 'm'"

        # A missing fingerprint is never ours. validate_psbt_xpubs() passes my_xfp=0
        # to skip this check.
        is_mine = bool(xfp) and xfp == my_xfp

        # path length of derivation given needs to match xpub's depth, unless the path
        # is unknown: a descriptor can give a cosigner's fingerprint without its path, as
        # Casa's does for its own key, and it's kept as 'm'. Another cosigner's path down
        # to its xpub can't be checked anyway, being hardened. Below the xpub, each key a
        # PSBT lists is still derived from the xpub. Passport's own key needs its path,
        # to be checked against the seed.
        p_len = deriv.count('/')
        assert p_len == depth or (p_len == 0 and not is_mine), \
            'Key info of (xfp=%s) invalid, key derivation path length = (%d) while \
configured derivation path length = (%d).' % (xfp2str(xfp), p_len, depth)
        if is_mine:
            # its supposed to be my key, so I should be able to generate pubkey
            # - might indicate collision on xfp value between co-signers,
            #   and that's not supported
            with stash.SensitiveValues() as sv:
                chk_node = sv.derive_path(deriv)
                assert node.public_key() == chk_node.public_key() and \
                    node.chain_code() == chk_node.chain_code(), \
                    "(m=%s)/%s wrong xpub" % (xfp2str(xfp), deriv[2:])

        # serialize xpub w/ BIP32 standard now.
        # - this has effect of stripping SLIP-132 confusion away
        xpubs.append((xfp, deriv, chain.serialize_public(node, AF_P2SH)))

        return is_mine

    def make_fname(self, prefix, suffix='txt'):
        rv = '%s-%s.%s' % (prefix, self.name, suffix)
        return rv.replace(' ', '_')

    # def render_export(self, fp):
    #     # print("Name: %s\nPolicy: %d of %d" % (self.name, self.M, self.N), file=fp)

    #     if self.addr_fmt != AF_P2SH:
    #         print("Format: " + self.render_addr_fmt(self.addr_fmt), file=fp)

    #     last_deriv = None
    #     for xfp, deriv, val in self.xpubs:
    #         if last_deriv != deriv:
    #             print("\nDerivation: %s\n" % deriv, file=fp)
    #             last_deriv = deriv

    #         print('%s: %s' % (xfp2str(xfp), val), file=fp)

    @classmethod
    def guess_addr_fmt(cls, npath):
        # Assuming  the bips are being respected, what address format will be used,
        # based on indicated numeric subkey path observed.
        # - return None if unsure, no errors
        #
        # ( "m/45'", 'p2sh', AF_P2SH),
        # ( "m/48'/{coin}'/0'/1'", 'p2sh_p2wsh', AF_P2WSH_P2SH),
        # ( "m/48'/{coin}'/0'/2'", 'p2wsh', AF_P2WSH)

        top = npath[0] & 0x7fffffff
        if top == npath[0]:
            # non-hardened top? rare/bad
            return

        if top == 45:
            return AF_P2SH

        if top == 48:
            if len(npath) < 4:
                return

            last = npath[3] & 0x7fffffff
            if last == 1:
                return AF_P2WSH_P2SH
            if last == 2:
                return AF_P2WSH

    @classmethod
    def import_from_psbt(cls, M, N, xpubs_list):
        # given the raw data fro PSBT global header, offer the user
        # the details, and/or bypass that all and just trust the data.
        # - xpubs_list is a list of (xfp+path, binary BIP32 xpub)
        # - already know not in our records.
        from common import settings
        from registration_mac import HELD, REFUSED

        trust_mode = cls.get_trust_policy()
        # print('import_from_psbt(): trust_mode = {}'.format(trust_mode))

        # build up an in-memory version of the wallet.
        #  - capture address format based on path used for my leg (if standards compliant)

        assert N == len(xpubs_list), "N != len(xpubs_list)"
        assert 1 <= M <= N <= MAX_SIGNERS, 'M/N range'
        my_xfp = settings.get('xfp')

        expect_chain = chains.current_chain().ctype
        xpubs = []
        has_mine = 0

        for k, v in xpubs_list:
            xfp, *path = ustruct.unpack_from('<%dI' % (len(k) // 4), k, 0)
            xpub = tcc.codecs.b58_encode(v)
            is_mine = cls.check_xpub(xfp, xpub, keypath_to_str(path, skip=0),
                                     expect_chain, my_xfp, xpubs)
            if is_mine:
                has_mine += 1
                addr_fmt = cls.guess_addr_fmt(path)

        assert has_mine == 1, 'my key not included'

        name = 'PSBT-%d-of-%d' % (M, N)
        ms = cls(name, (M, N), xpubs, -1, chain_type=expect_chain, addr_fmt=addr_fmt or AF_P2SH)

        if trust_mode == MUSIG_REQUIRE:
            # Not a wallet in use, so fail, saying why if it's saved.
            state = ms.find_unverified()[1]
            if state == HELD:
                raise FatalPSBTIssue('This multisig wallet needs your approval. Open the wallet and select '
                                     'Check Wallet, then try again.')
            if state == REFUSED:
                raise FatalPSBTIssue(CANT_VERIFY)
            raise FatalPSBTIssue("XPUBs in PSBT do not match any existing wallet as required by multisig policy")

        # may just keep just in-memory version, no approval required, if we are
        # trusting PSBT's today, otherwise caller will need to handle UX w.r.t new wallet
        return ms, (trust_mode != MUSIG_SKIP)

    def validate_psbt_xpubs(self, xpubs_list):
        # The xpubs provided in PSBT must be exactly right, compared to our record.
        # But we're going to use our own values from setup time anyway.
        # Check:
        # - chain codes match what we have stored already
        # - pubkey vs. path will be checked later
        # - xfp+path already checked when selecting this wallet
        # - some cases we cannot check, so count those for a warning
        # Any issue here is a fraud attempt in some way, not innocent.
        # But it would not have tricked us and so the attack targets some other signer.
        assert len(xpubs_list) == self.N, "bad len(xpubs_list)"

        for k, v in xpubs_list:
            xfp, *path = ustruct.unpack_from('<%dI' % (len(k) // 4), k, 0)
            xpub = tcc.codecs.b58_encode(v)

            # cleanup and normalize xpub
            tmp = []
            self.check_xpub(xfp, xpub, keypath_to_str(path, skip=0), self.chain_type, 0, tmp)
            (_, deriv, xpub_reserialized) = tmp[0]
            assert deriv, "missing deriv"            # because given as arg

            # find in our records.
            for (x_xfp, x_deriv, x_xpub) in self.xpubs:
                if x_xfp != xfp:
                    continue
                # found matching XFP. A cosigner imported without its path ('m', see
                # check_xpub()) may give any path here.
                assert deriv == x_deriv or x_deriv == 'm', "deriv must match x_deriv"

                assert xpub_reserialized == x_xpub, 'xpub wrong (xfp=%s)' % xfp2str(xfp)
                break
            else:
                # not reachable, since we picked wallet based on xfps
                assert False, "There should be xpubs"

    def get_deriv_paths(self):
        # List of unique derivation paths being used. Often length one.
        # - also a rendered single-value summary
        derivs = sorted(set(d for _, d, _ in self.xpubs))

        if len(derivs) == 1:
            dsum = derivs[0]
        else:
            dsum = 'Varies (%d)' % len(derivs)

        return derivs, dsum

    def format_overview(self, importing=True):
        from utils import recolor, escape_text
        from styles.colors import HIGHLIGHT_TEXT_HEX, COPPER_HEX

        M, N = self.M, self.N

        if M == N == 1:
            exp = 'The one signer must approve transactions.'
        if M == N:
            exp = 'All {} co-signers must approve transactions.'.format(recolor(HIGHLIGHT_TEXT_HEX, '%d' % N))
        elif M == 1:
            exp = 'Any signature from {} co-signers will approve transactions.'.format(
                recolor(
                    HIGHLIGHT_TEXT_HEX, '%d' % N))
        else:
            exp = '{M} signatures, from {N} possible co-signers, will be required to approve transactions.'.format(
                M=recolor(HIGHLIGHT_TEXT_HEX, '%d' % M), N=recolor(HIGHLIGHT_TEXT_HEX, '%d' % N))

        # Look for duplicate stuff
        name_change, diff_items, num_dups = self.has_similar()

        is_dup = False
        if name_change:
            msg = 'Update only the name of existing multisig config?'
        if diff_items:
            # Concern here is overwrite when similar, but we don't overwrite anymore, so
            # more of a warning about funny business.
            msg = '''\
{} This new wallet is similar to an existing wallet, but will NOT replace it. Consider deleting previous \
wallet first. Differences: '''.format(recolor(COPPER_HEX, 'WARNING:')) + ', '.join(diff_items)
            is_dup = True
        elif importing and num_dups:
            msg = 'Duplicate wallet. All details are the same as an existing wallet, so it will not be added.\n\n'
            is_dup = True
        else:
            msg = ''

        derivs, dsum = self.get_deriv_paths()

        msg += '''{name_title}
{name}

{policy_title} {M} of {N}

{exp}

{cosigners_title}
{cosigners}

{network_title}
{network}

{addr_title}
{at}

{deriv_title}
  {dsum}'''.format(
            M=M,
            N=N,
            name_title=recolor(HIGHLIGHT_TEXT_HEX, 'Wallet Name'),
            name=escape_text(self.name),
            policy_title=recolor(HIGHLIGHT_TEXT_HEX, 'Policy:'),
            exp=exp,
            cosigners_title=recolor(HIGHLIGHT_TEXT_HEX, 'Cosigners'),
            cosigners='\n'.join(xfp2str(xfp) for xfp, _, _ in self.xpubs),
            network_title=recolor(HIGHLIGHT_TEXT_HEX, 'Network'),
            network=self.chain.name,
            addr_title=recolor(HIGHLIGHT_TEXT_HEX, 'Addresses'),
            deriv_title=recolor(HIGHLIGHT_TEXT_HEX, 'Derivation'),
            dsum=dsum,
            at=MultisigWallet.render_addr_fmt(self.addr_fmt))
        return msg, is_dup

    def format_details(self):
        from utils import xfp2str
        from public_constants import AF_P2SH

        # One text per cosigner, each shown as its own label: a long session can leave no
        # free block as large as all of them. Joined with newlines, they are the whole text.
        parts = []
        # Concern: the order of keys here is non-deterministic
        for idx, (xfp, deriv, xpub) in enumerate(self.xpubs):
            node = self.chain.deserialize_node(xpub, AF_P2SH)
            if deriv == 'm' and node.depth():
                # A cosigner imported without its path (see check_xpub()).
                deriv = 'Unknown path'
            text = '%s:\n  %s\n\n%s\n' % (xfp2str(xfp), deriv, xpub)

            if self.addr_fmt != AF_P2SH:
                # SLIP-132 format [yz]pubs here when not p2sh mode.
                # - has same info as proper bitcoin serialization, but looks much different
                xp = self.chain.serialize_public(node, self.addr_fmt)

                text += '\nSLIP-132 equiv:\n%s\n' % xp

            if idx < len(self.xpubs) - 1:
                text += '\n----------\n'
            parts.append(text)

        return parts


def import_xpub(ln):
    # read an xpub/ypub/etc and return BIP32 node and what chain it's on.
    # - can handle any garbage line
    # - returns (node, chain, addr_fmt)
    # - people are using SLIP132 so we need this
    import chains
    import ure

    pat = ure.compile(r'.pub[A-Za-z0-9]+')

    found = pat.search(ln)
    if not found:
        return None

    found = found.group(0)

    for ch in chains.AllChains:
        for kk in ch.slip132:
            if found[0] == ch.slip132[kk].hint:
                try:
                    node = trezorcrypto.bip32.deserialize(found, ch.slip132[kk].pub, True)
                    chain = ch
                    addr_fmt = kk
                    return (node, ch, kk)
                except ValueError as e:
                    pass

    # looked like one, but failed to deserialize
    return None


def _backup_record_usable(record, root_xfp, derive_node):
    # A field of the wrong type raises partway through the checks below. That
    # must drop only this record, never fail the restore of the seed.
    try:
        return _backup_record_checks_pass(record, root_xfp, derive_node)
    except MemoryError:
        # This says nothing about the record.
        raise
    except Exception:
        return False


def _backup_record_checks_pass(record, root_xfp, derive_node):
    wallet = MultisigWallet.deserialize(record)

    if not (1 <= wallet.M <= wallet.N <= MAX_SIGNERS) or wallet.N != len(wallet.xpubs):
        return False
    if not wallet.addr_fmt & AFC_SCRIPT:
        return False

    keys = set()
    for xfp, deriv, xpub in wallet.xpubs:
        parsed = import_xpub(xpub) if isinstance(xpub, str) else None
        if parsed is None:
            return False
        node, chain, _ = parsed
        if chain.ctype != wallet.chain_type:
            return False

        # Each cosigner must be a different key, as on import.
        key = node.public_key()[1:]
        if key in keys:
            return False
        keys.add(key)
        if not isinstance(deriv, str) or deriv[0:1] != 'm':
            return False
        # 'm' above a deeper xpub is another cosigner's unknown path, as on import.
        if deriv.count('/') != node.depth() and (deriv != 'm' or xfp == root_xfp):
            return False

        # Keys under any other fingerprint, including a passphrase wallet's
        # own key, cannot be checked against the backup's root here.
        if xfp == root_xfp:
            own = derive_node(wallet.xfp_paths[xfp][1:])
            try:
                if own.public_key() != node.public_key() or own.chain_code() != node.chain_code():
                    return False
            finally:
                stash.blank_object(own)

    return True


def validate_backup_multisig_records(records, root_xfp, derive_node):
    """Return the multisig records from a backup that this firmware can use.

    A record is kept when it deserializes, its M-of-N and key count are in
    range, it uses a script address format, every xpub parses on the record's
    chain with a derivation path of matching depth (or 'm', another cosigner's
    unknown path), no two cosigners share a key, and any key claiming the
    backup's root fingerprint derives from that root. Records that fail are dropped instead of failing the restore: a
    multisig config can be imported again, and the seed is still recovered.
    """
    if not isinstance(records, list):
        return []
    return [record for record in records if _backup_record_usable(record, root_xfp, derive_node)]

# EOF
