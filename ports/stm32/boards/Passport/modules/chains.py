# SPDX-FileCopyrightText: © 2020 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# SPDX-FileCopyrightText: 2018 Coinkite, Inc. <coldcardwallet.com>
# SPDX-License-Identifier: GPL-3.0-only
#
# (c) Copyright 2018 by Coinkite Inc. This file is part of Coldcard <coldcardwallet.com>
# and is covered by GPLv3 license found in COPYING.
#
# chains.py - Magic values for the bitcoin testnet and mainnet chains
#
import trezorcrypto
import tcc
from public_constants import AF_CLASSIC, AF_P2SH, AF_P2WPKH, AF_P2WSH, AF_P2WPKH_P2SH, AF_P2WSH_P2SH, AF_P2TR
from public_constants import AFC_PUBKEY, AFC_SEGWIT, AFC_BECH32, AFC_SCRIPT, AFC_WRAPPED, AFC_BECH32M
from serializations import hash160, ser_compact_size
from ucollections import namedtuple
from opcodes import OP_CHECKMULTISIG
from taproot import output_script
from ubinascii import hexlify as b2a_hex

# See SLIP 132 <https://github.com/satoshilabs/slips/blob/master/slip-0132.md>
# for background on these version bytes. Not to be confused with SLIP-32 which involves Bech32.
Slip132Version = namedtuple('Slip132Version', ('pub', 'priv', 'hint'))

# See also:
# - <https://github.com/satoshilabs/slips/blob/master/slip-0132.md>
#   - defines ypub/zpub/Xprc variants
# - <https://github.com/satoshilabs/slips/blob/master/slip-0032.md>
#   - nice bech32 encoded scheme for going forward
# - <https://lists.linuxfoundation.org/pipermail/bitcoin-dev/2017-September/014907.html>
#   - mailing list post proposed ypub, etc.
#   - from <https://github.com/Bit-Wasp/bitcoin-php/issues/576>
# - also electrum source: electrum/lib/constants.py


class ChainsBase:

    curve = 'secp256k1'
    menu_name = None        # use 'name' if this isn't defined
    core_name = None        # name of chain's "core" p2p software

    # b44_cointype comes from
    #    <https://github.com/satoshilabs/slips/blob/master/slip-0044.md>
    # but without high bit set

    @classmethod
    def msg_signing_prefix(cls):
        # see strMessageMagic ... but usually just the coin's name
        # prefixed w/ a length byte
        return '\x18Bitcoin Signed Message:\n'

    @classmethod
    def serialize_private(cls, node, addr_fmt=AF_CLASSIC):
        # output a xprv
        return node.serialize_private(cls.slip132[addr_fmt].priv)

    @classmethod
    def serialize_public(cls, node, addr_fmt=AF_CLASSIC):
        # output a xpub
        addr_fmt = AF_CLASSIC if (addr_fmt == AF_P2SH or addr_fmt == AF_P2TR) else addr_fmt
        return node.serialize_public(cls.slip132[addr_fmt].pub)

    @classmethod
    def deserialize_node(cls, text, addr_fmt):
        # xpub/xprv to object
        addr_fmt = AF_CLASSIC if addr_fmt == AF_P2SH else addr_fmt
        return trezorcrypto.bip32.deserialize(text, cls.slip132[addr_fmt].pub, True)

    @classmethod
    def p2sh_address(cls, addr_fmt, witdeem_script):
        # Multisig and general P2SH support
        # - witdeem => witness script for segwit, or redeem script otherwise
        # - redeem script can be generated from witness script if needed.
        # - this function needs a witdeem script to be provided, not simple to make
        # - more verification needed to prove it's change/included address (NOT HERE)
        # - reference: <https://bitcoincore.org/en/segwit_wallet_dev/>
        # - returns: str(address)

        assert addr_fmt & AFC_SCRIPT, 'for p2sh only'
        assert witdeem_script, "need witness/redeem script"

        if addr_fmt & AFC_SEGWIT:
            digest = trezorcrypto.sha256(witdeem_script).digest()
        else:
            digest = hash160(witdeem_script)

        if addr_fmt & AFC_BECH32:
            # bech32 encoded segwit p2sh
            addr = tcc.codecs.bech32_encode(cls.bech32_hrp, 0, digest)
        elif addr_fmt == AF_P2WSH_P2SH:
            # segwit p2wsh encoded as classic P2SH
            addr = tcc.codecs.b58_encode(cls.b58_script + hash160(b'\x00\x20' + digest))
        else:
            # P2SH classic
            addr = tcc.codecs.b58_encode(cls.b58_script + digest)

        return addr

    @classmethod
    def address(cls, node, addr_fmt):
        # return a human-readable, properly formatted address

        if addr_fmt == AF_CLASSIC:
            # olde fashioned P2PKH
            assert len(cls.b58_addr) == 1
            return node.address(cls.b58_addr[0])

        if addr_fmt & AFC_SCRIPT:
            # use p2sh_address() instead.
            raise ValueError(hex(addr_fmt))

        # so must be P2PKH, fetch it.
        assert addr_fmt & AFC_PUBKEY
        raw = node.address_raw()
        assert len(raw) == 20

        if addr_fmt & AFC_BECH32:
            # bech32 encoded segwit p2pkh
            return tcc.codecs.bech32_encode(cls.bech32_hrp, 0, raw)

        elif addr_fmt & AFC_BECH32M:
            pubkey = node.public_key()
            internal_key = pubkey[1::]
            output_key = output_script(internal_key, None)[2::]
            return tcc.codecs.bech32_encode(cls.bech32_hrp, 1, output_key)

        # see bip-141, "P2WPKH nested in BIP16 P2SH" section
        assert addr_fmt == AF_P2WPKH_P2SH
        assert len(cls.b58_script) == 1
        digest = hash160(b'\x00\x14' + raw)

        return tcc.codecs.b58_encode(cls.b58_script + digest)

    @classmethod
    def privkey(cls, node):
        # serialize a private key (generally shouldn't be!)
        return node.serialize_private(cls.b58_privkey)

    @classmethod
    def hash_message(cls, msg=None, msg_len=0):
        # Perform sha256 for message-signing purposes (only)
        # - or get setup for that, if msg == None
        s = trezorcrypto.sha256()

        s.update(cls.msg_signing_prefix())

        msg_len = msg_len or len(msg)

        s.update(ser_compact_size(msg_len))

        if msg is None:
            return s

        s.update(msg)

        return trezorcrypto.sha256(s.digest()).digest()

    @classmethod
    def render_value(cls, val, unpad=False):
        # convert nValue from a transaction into either BTC or sats
        # - always be precise
        # - return (string, units label)
        from common import settings
        from constants import UNIT_TYPE_BTC, UNIT_TYPE_SATS

        # BTC is the default if not set yet
        units = settings.get('units', UNIT_TYPE_BTC)
        if units == UNIT_TYPE_BTC:
            label = cls.ctype
            if unpad:
                if (val % 1E8):
                    # precise but unpadded
                    txt = ('%d.%08d' % (val // 1E8, val % 1E8)).rstrip('0')
                else:
                    # round BTC amount, show no decimal
                    txt = '%d' % (val // 1E8)
            else:
                # all the zeros
                txt = '%d.%08d' % (val // 1E8, val % 1E8)
        else:
            label = cls.ctype_sats
            txt = ('%d' % (val))
        return txt, label

    @staticmethod
    def op_return_pushes(script):
        # Return what an OP_RETURN script pushes, in order: bytes for each data push, or the
        # name of an opcode that pushes a number, such as the OP_13 that starts a Runestone.
        # None when the script holds anything else. Sizes are checked against the actual
        # script length, so a mis-declared push can never over-read.
        ll = len(script)
        pushes = []
        pos = 1

        while pos < ll:
            opcode = script[pos]
            pos += 1

            if opcode == 0x00:
                pushes.append('OP_0')
                continue
            if opcode == 0x4f:
                pushes.append('OP_1NEGATE')
                continue
            if 0x51 <= opcode <= 0x60:
                pushes.append('OP_%d' % (opcode - 0x50))
                continue

            if opcode <= 0x4b:
                # direct push: the opcode itself is the payload length
                size = opcode
            elif opcode == 0x4c and pos + 1 <= ll:
                # OP_PUSHDATA1
                size = script[pos]
                pos += 1
            elif opcode == 0x4d and pos + 2 <= ll:
                # OP_PUSHDATA2, little-endian length
                size = script[pos] | (script[pos + 1] << 8)
                pos += 2
            else:
                return None

            if pos + size > ll:
                return None

            pushes.append(script[pos:pos + size])
            pos += size

        return pushes

    @classmethod
    def op_return_message(cls, script):
        # The text to show for an OP_RETURN script, or None when it isn't a form we can render.
        pushes = cls.op_return_pushes(script)
        if pushes is None:
            return None
        if not pushes:
            # bare OP_RETURN, no payload
            return ''

        if len(pushes) == 1 and not isinstance(pushes[0], str):
            try:
                return pushes[0].decode()
            except UnicodeError:
                # Not valid UTF-8, so show the raw bytes rather than failing the render.
                # This build defines UnicodeError but not UnicodeDecodeError, and its
                # bytes type has no .hex(), so both differ from CPython here.
                return b2a_hex(pushes[0]).decode()

        # One line per push, the data always in hex, so no push can pass for another. An
        # empty data push still gets a line.
        return '\n'.join(push if isinstance(push, str) else b2a_hex(push).decode() or '(empty)'
                         for push in pushes)

    @classmethod
    def render_address(cls, script):
        # take a scriptPubKey (part of the TxOut) and convert into conventional human-readable
        # string... aka: the "payment address"

        ll = len(script)  # locking script length

        # P2PKH
        if ll == 25 and script[0:3] == b'\x76\xA9\x14' and script[23:26] == b'\x88\xAC':
            return tcc.codecs.b58_encode(cls.b58_addr + script[3:3 + 20])

        # P2SH
        if ll == 23 and script[0:2] == b'\xA9\x14' and script[22] == 0x87:
            return tcc.codecs.b58_encode(cls.b58_script + script[2:2 + 20])

        # P2WPKH
        if ll == 22 and script[0:2] == b'\x00\x14':
            return tcc.codecs.bech32_encode(cls.bech32_hrp, 0, script[2:])

        # P2WSH
        if ll == 34 and script[0:2] == b'\x00\x20':
            return tcc.codecs.bech32_encode(cls.bech32_hrp, 0, script[2:])

        # P2TR
        if ll == 34 and script[0:2] == b'\x51\x20':
            return tcc.codecs.bech32_encode(cls.bech32_hrp, 1, script[2:], tcc.codecs.BECH32_ENCODING_BECH32M)

        # OP_RETURN: bare, or followed only by pushes
        if ll >= 1 and script[0] == 0x6a:
            message = cls.op_return_message(script)
            if message is not None:
                # Always keep the "OP_RETURN:\n" prefix: render_output() splits on that
                # newline to recover the message body.
                return 'OP_RETURN:\n{}'.format(message)

        # This goes on the error's details page. A script can have thousands of bytes, so only
        # its start: 80 bytes are enough for a whole P2PK or 1-of-2 multisig script.
        raise ValueError('Unknown payment script: {}{}'.format(b2a_hex(script[:80]).decode(),
                                                               '...' if ll > 80 else ''))


class BitcoinMain(ChainsBase):
    # see <https://github.com/bitcoin/bitcoin/blob/master/src/chainparams.cpp#L140>
    ctype = 'BTC'
    ctype_sats = 'sats'
    name = 'Bitcoin'
    core_name = 'Bitcoin Core'
    menu_name = 'Bitcoin Mainnet'

    slip132 = {
        AF_CLASSIC: Slip132Version(0x0488B21E, 0x0488ADE4, 'x'),
        AF_P2WPKH_P2SH: Slip132Version(0x049d7cb2, 0x049d7878, 'y'),
        AF_P2WPKH: Slip132Version(0x04b24746, 0x04b2430c, 'z'),
        AF_P2WSH_P2SH: Slip132Version(0x0295b43f, 0x0295b005, 'Y'),
        AF_P2WSH: Slip132Version(0x02aa7ed3, 0x02aa7a99, 'Z'),
    }

    bech32_hrp = 'bc'

    b58_addr = bytes([0])
    b58_script = bytes([5])
    b58_privkey = bytes([128])

    b44_cointype = 0


class BitcoinTestnet(BitcoinMain):
    ctype = 'TBTC'
    ctype_sats = 'tsats'
    name = 'Bitcoin Testnet'
    menu_name = 'Bitcoin Testnet'

    slip132 = {
        AF_CLASSIC: Slip132Version(0x043587cf, 0x04358394, 't'),
        AF_P2WPKH_P2SH: Slip132Version(0x044a5262, 0x044a4e28, 'u'),
        AF_P2WPKH: Slip132Version(0x045f1cf6, 0x045f18bc, 'v'),
        AF_P2WSH_P2SH: Slip132Version(0x024289ef, 0x024285b5, 'U'),
        AF_P2WSH: Slip132Version(0x02575483, 0x02575048, 'V'),
    }

    bech32_hrp = 'tb'

    b58_addr = bytes([111])
    b58_script = bytes([196])
    b58_privkey = bytes([239])

    b44_cointype = 1


# Add to this list of all choices; keep testnet stuff near bottom
# because this order matches UI as presented to users.
#
AllChains = [
    BitcoinMain,
    BitcoinTestnet,
]


def get_chain(short_name, btc_default=False):
    # lookup 'LTC' for example

    for c in AllChains:
        if c.ctype == short_name:
            return c

    if btc_default:
        return BitcoinMain
    else:
        raise KeyError(short_name)


def current_chain():
    # return chain matching current setting
    from common import settings

    chain = settings.get('chain', 'BTC')

    return get_chain(chain)


# Some common/useful derivation paths and where they may be used.
# see bip49 for meaning of the meta vars
CommonDerivations = [
    # name, path.format(), addr format
    ('Electrum (not BIP44)', "m/{change}/{idx}", AF_CLASSIC),
    ('BIP44 / Electrum', "m/44'/{coin_type}'/{account}'/{change}/{idx}", AF_CLASSIC),
    ('BIP49 (P2WPKH-nested-in-P2SH)', "m/49'/{coin_type}'/{account}'/{change}/{idx}",
     AF_P2WPKH_P2SH),   # generates 3xxx/2xxx p2sh-looking addresses

    ('BIP84 (Native Segwit P2WPKH)', "m/84'/{coin_type}'/{account}'/{change}/{idx}",
     AF_P2WPKH),           # generates bc1 bech32 addresses
    ('BIP86 (Taproot P2TR)', "m/86'/{coin_type}'/{account}'/{change}/{idx}",
     AF_P2TR),
]


# EOF
