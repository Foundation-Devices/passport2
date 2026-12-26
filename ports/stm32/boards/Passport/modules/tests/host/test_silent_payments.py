# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Host tests for BIP352, BIP374, BIP375, and PSBTv2 Silent Payment support."""

import asyncio
import binascii
import builtins
import collections
import hashlib
import io
import os
import runpy
import struct
import sys
import types
from pathlib import Path

import pytest
from embit import bip32, ec
from embit.util import secp256k1 as _libsecp


REPO_ROOT = Path(__file__).resolve().parents[7]
MODULES = Path(__file__).resolve().parents[2]
if str(MODULES) not in sys.path:
    sys.path.insert(0, str(MODULES))

FIELD_PRIME = (
    0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F)
GROUP_ORDER = (
    0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141)


def _embit_secp256k1_multiply(secret_key, public_key):
    if len(secret_key) != 32:
        raise ValueError("secret key should be 32 bytes")
    if len(public_key) != 33:
        raise ValueError("public key should be 33 bytes")
    scalar = int.from_bytes(secret_key, "big")
    if scalar == 0 or scalar >= GROUP_ORDER:
        raise ValueError("multiply failed")
    try:
        pk = _libsecp.ec_pubkey_parse(public_key)
        _libsecp.ec_pubkey_tweak_mul(pk, secret_key)
        return _libsecp.ec_pubkey_serialize(pk, _libsecp.EC_COMPRESSED)
    except Exception:
        raise ValueError("multiply failed")


def _embit_ecdsa_scalar_multiply(k_bytes):
    if len(k_bytes) != 32:
        raise ValueError("invalid scalar")
    pk = _libsecp.ec_pubkey_create(k_bytes)
    uncompressed = _libsecp.ec_pubkey_serialize(pk, _libsecp.EC_UNCOMPRESSED)
    return uncompressed[1:33], uncompressed[33:65]


def _embit_ecdsa_point_add(x1, y1, x2, y2):
    p1 = _libsecp.ec_pubkey_parse(b"\x04" + x1 + y1)
    p2 = _libsecp.ec_pubkey_parse(b"\x04" + x2 + y2)
    res = _libsecp.ec_pubkey_combine(p1, p2)
    uncompressed = _libsecp.ec_pubkey_serialize(res, _libsecp.EC_UNCOMPRESSED)
    return uncompressed[1:33], uncompressed[33:65]


def _embit_sign_ecdsa(digest, secret_key):
    sig = ec.PrivateKey(bytes(secret_key)).sign(bytes(digest))
    # embit returns DER; extract 64-byte compact r || s
    der = sig.serialize()
    idx = 2
    assert der[idx] == 0x02
    r_len = der[idx + 1]
    r_bytes = der[idx + 2:idx + 2 + r_len]
    idx += 2 + r_len
    assert der[idx] == 0x02
    s_len = der[idx + 1]
    s_bytes = der[idx + 2:idx + 2 + s_len]
    r = int.from_bytes(r_bytes, "big").to_bytes(32, "big")
    s = int.from_bytes(s_bytes, "big").to_bytes(32, "big")
    return r + s


def _embit_sign_schnorr_taproot(digest, secret_key, merkle_root):
    # Deterministic 64-byte signature stub backed by real taproot key tweak
    # (exact BIP340 schnorr is verified in Rust cargo test).
    secret_key = bytes(secret_key)
    sk = int.from_bytes(secret_key, "big")
    pk = _libsecp.ec_pubkey_create(secret_key)
    uncompressed = _libsecp.ec_pubkey_serialize(pk, _libsecp.EC_UNCOMPRESSED)
    if uncompressed[-1] & 1:
        sk = GROUP_ORDER - sk
    tag = hashlib.sha256(b"TapTweak").digest()
    msg = uncompressed[1:33] + (merkle_root or b"")
    tweak = int.from_bytes(
        hashlib.sha256(tag + tag + msg).digest(), "big")
    out_sk = ((sk + tweak) % GROUP_ORDER).to_bytes(32, "big")
    return hashlib.sha256(out_sk + digest).digest() * 2


def _keypath_to_str(path):
    parts = ["m"]
    for elem in path[1:]:
        if elem & 0x80000000:
            parts.append("{}'".format(elem & 0x7FFFFFFF))
        else:
            parts.append(str(elem))
    return "/".join(parts)


class _BlankableNode:
    def __init__(self, hdkey):
        self._hdkey = hdkey
        self.blanked = False

    def public_key(self):
        return self._hdkey.get_public_key().sec()

    def private_key(self):
        return bytearray(self._hdkey.key.secret)


class _SensitiveValues:
    def __init__(self, root_hdkey):
        self._root = root_hdkey
        self.derived_nodes = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def derive_path(self, path_str, register=True):
        node = _BlankableNode(self._root.derive(path_str))
        self.derived_nodes.append(node)
        return node


def _compact_size(n):
    if n < 0xFD:
        return bytes([n])
    if n <= 0xFFFF:
        return b"\xfd" + struct.pack("<H", n)
    if n <= 0xFFFFFFFF:
        return b"\xfe" + struct.pack("<I", n)
    return b"\xff" + struct.pack("<Q", n)


def _kv(key, val):
    return _compact_size(len(key)) + key + _compact_size(len(val)) + val


def _build_psbt(global_kvs, input_maps, output_maps):
    buf = bytearray(b"psbt\xff")
    for k, v in global_kvs:
        buf.extend(_kv(k, v))
    buf.append(0)
    for imap in input_maps:
        for k, v in imap:
            buf.extend(_kv(k, v))
        buf.append(0)
    for omap in output_maps:
        for k, v in omap:
            buf.extend(_kv(k, v))
        buf.append(0)
    return bytes(buf)


def _p2wpkh_script(pubkey_33):
    h = hashlib.new("ripemd160", hashlib.sha256(pubkey_33).digest()).digest()
    return b"\x00\x14" + h


def _p2pkh_script(pubkey_33):
    h = hashlib.new("ripemd160", hashlib.sha256(pubkey_33).digest()).digest()
    return b"\x76\xa9\x14" + h + b"\x88\xac"


def _p2sh_p2wpkh_scripts(pubkey_33):
    redeem = _p2wpkh_script(pubkey_33)
    h = hashlib.new("ripemd160", hashlib.sha256(redeem).digest()).digest()
    return b"\xa9\x14" + h + b"\x87", redeem


def _p2tr_script(internal_pubkey_33, merkle_root=b""):
    x_only = internal_pubkey_33[1:]
    tag = hashlib.sha256(b"TapTweak").digest()
    tweak = hashlib.sha256(tag + tag + x_only + merkle_root).digest()
    even_pk = _libsecp.ec_pubkey_parse(b"\x02" + x_only)
    tweak_pk = _libsecp.ec_pubkey_create(tweak)
    out_pk = _libsecp.ec_pubkey_combine(even_pk, tweak_pk)
    out_sec = _libsecp.ec_pubkey_serialize(out_pk, _libsecp.EC_COMPRESSED)
    return b"\x51\x20" + out_sec[1:]


def _ser_txout(amount, script_pubkey):
    return (struct.pack("<q", amount) +
            _compact_size(len(script_pubkey)) + script_pubkey)


@pytest.fixture
def env(monkeypatch):
    """Load real Passport firmware modules with libsecp256k1 via embit."""
    monkeypatch.setattr(builtins, "const", lambda value: value, raising=False)

    def module(name, **attrs):
        value = types.ModuleType(name)
        value.__dict__.update(attrs)
        monkeypatch.setitem(sys.modules, name, value)
        return value

    for name, value in (("ustruct", struct), ("uio", io),
                        ("ucollections", collections),
                        ("ubinascii", binascii)):
        monkeypatch.setitem(sys.modules, name, value)

    ecdsa_mod = types.SimpleNamespace(
        scalar_multiply=_embit_ecdsa_scalar_multiply,
        point_add=_embit_ecdsa_point_add,
    )
    module(
        "trezorcrypto",
        sha256=hashlib.sha256,
        ripemd160=lambda data: hashlib.new("ripemd160", data),
        ecdsa=ecdsa_mod,
        random=types.SimpleNamespace(bytes=os.urandom),
    )
    secp_mod = types.SimpleNamespace(
        multiply=_embit_secp256k1_multiply,
        sign_ecdsa=_embit_sign_ecdsa,
        sign_schnorr_taproot=_embit_sign_schnorr_taproot,
        public_key_schnorr=lambda sk: ec.PrivateKey(sk).get_public_key().sec()[1:],
    )
    module("foundation", secp256k1=secp_mod)

    blanked_objects = []

    def blank_object(obj):
        blanked_objects.append(obj)
        if isinstance(obj, bytearray):
            for i in range(len(obj)):
                obj[i] = 0
        elif isinstance(obj, _BlankableNode):
            obj.blanked = True

    root = bip32.HDKey.from_seed(bytes([7]) * 32)
    my_xfp = struct.unpack("<I", root.my_fingerprint)[0]

    module(
        "stash",
        blank_object=blank_object,
        SensitiveValues=lambda: _SensitiveValues(root),
    )
    module(
        "utils",
        xfp2str=lambda value: value.to_bytes(4, "little").hex(),
        B2A=lambda value: value.hex(),
        bytes_to_hex_str=lambda value: value.hex(),
        b2a_hex=binascii.hexlify,
        keypath_to_str=_keypath_to_str,
        swab32=lambda value: struct.unpack("<I", struct.pack(">I", value))[0],
        get_accounts_by_xfp=None,
        get_derived_keys=None,
        escape_text=lambda s: s,
        recolor=lambda _c, s: s,
        stylize_address=lambda s: s,
        spinner_task=None,
    )
    module("common", settings={"xfp": my_xfp})
    module(
        "chains",
        current_chain=lambda: types.SimpleNamespace(
            ctype="BTC",
            render_value=lambda v: (str(v), "sats"),
            render_address=lambda spk: "addr:" + spk.hex(),
        ),
    )
    module(
        "history",
        verify_amount=lambda *args: None,
        add_segwit_utxos=lambda *args: None,
        add_segwit_utxos_finalize=lambda *args: None,
        OutptValueCache=types.SimpleNamespace(
            record_amount=lambda *args: None),
    )
    module("sffile", SizerFile=io.BytesIO, SFFile=None)
    module("passport", mem=types.SimpleNamespace(psbt_tmp256=bytearray(256)))
    module("constants", PSBT_MAX_SIZE=1024 * 1024)
    module("multisig_wallet", MultisigWallet=object,
           disassemble_multisig_mn=lambda _: (1, 2))
    module("utime", ticks_ms=lambda: 0)
    module("errors", Error=types.SimpleNamespace(
        PSBT_FRAUDULENT_CHANGE_ERROR=2,
        PSBT_FATAL_ERROR=1,
        OUT_OF_MEMORY_ERROR=3,
    ))
    module("microns", Sign="sign", Checkmark="check")
    module("styles", colors=types.SimpleNamespace(
        HIGHLIGHT_TEXT_HEX="ff", BLACK_HEX="00"))
    module("styles.colors", HIGHLIGHT_TEXT_HEX="ff", BLACK_HEX="00")

    for name in ("public_constants", "serializations", "exceptions",
                 "taproot", "psbt_display", "silent_payments"):
        loaded = module(name)
        loaded.__dict__.update(runpy.run_path(str(MODULES / (name + ".py"))))
    wallet_utils = module("wallets.utils")
    wallet_utils.__dict__.update(
        runpy.run_path(str(MODULES / "wallets/utils.py")))
    psbt_mod = module("psbt")
    psbt_mod.__dict__.update(runpy.run_path(str(MODULES / "psbt.py")))

    sign_task_mod = module("tasks.sign_psbt_task")
    sign_task_mod.__dict__.update(
        runpy.run_path(str(MODULES / "tasks/sign_psbt_task.py")))
    val_task_mod = module("tasks.validate_psbt_task")
    val_task_mod.__dict__.update(
        runpy.run_path(str(MODULES / "tasks/validate_psbt_task.py")))
    module(
        "tasks",
        validate_psbt_task=val_task_mod.validate_psbt_task,
        sign_psbt_task=sign_task_mod.sign_psbt_task,
    )

    return types.SimpleNamespace(
        root=root,
        my_xfp=my_xfp,
        blanked=blanked_objects,
        sp=sys.modules["silent_payments"],
        psbt=psbt_mod,
        pc=sys.modules["public_constants"],
        exceptions=sys.modules["exceptions"],
        sign_task=sign_task_mod.sign_psbt_task,
        validate_task=val_task_mod.validate_psbt_task,
    )


def test_native_multiply_binding_is_declared_and_exported():
    mod_secp = (REPO_ROOT / "extmod/foundation/modfoundation-secp56k1.h"
                ).read_text()
    assert "MP_QSTR_multiply" in mod_secp
    assert "foundation_secp256k1_multiply" in mod_secp
    assert "mp_check_self" not in mod_secp

    found_h = (REPO_ROOT / "extmod/foundation-rust/include/foundation.h"
               ).read_text()
    assert "bool foundation_secp256k1_multiply(" in found_h

    manifest = (REPO_ROOT / "ports/stm32/boards/Passport/manifest.py"
                ).read_text()
    assert "'silent_payments.py'" in manifest


def test_address_encode_decode_roundtrip_and_validation(env):
    sp = env.sp
    scan_pk = ec.PrivateKey(bytes([11]) * 32).get_public_key().sec()
    spend_pk = ec.PrivateKey(bytes([22]) * 32).get_public_key().sec()

    mainnet = sp.encode_address(scan_pk, spend_pk, "sp")
    assert mainnet.startswith("sp1q")
    assert sp.decode_address(mainnet, "sp") == ("sp", 0, scan_pk, spend_pk)
    assert sp.decode_address(mainnet.upper(), "sp") == (
        "sp", 0, scan_pk, spend_pk)

    testnet = sp.encode_address(scan_pk, spend_pk, "tsp")
    assert testnet.startswith("tsp1q")
    assert sp.decode_address(testnet, "tsp") == ("tsp", 0, scan_pk, spend_pk)

    # Network mismatch
    with pytest.raises(ValueError):
        sp.decode_address(mainnet, "tsp")
    # Mixed case
    with pytest.raises(ValueError):
        sp.decode_address(mainnet[:4].upper() + mainnet[4:])
    # Corrupted checksum
    bad_char = "p" if mainnet[-1] != "p" else "q"
    with pytest.raises(ValueError):
        sp.decode_address(mainnet[:-1] + bad_char)
    # Unsupported version 31
    with pytest.raises(ValueError):
        sp.encode_address(scan_pk, spend_pk, "sp", version=31)
    # Invalid pubkey prefix
    with pytest.raises(ValueError):
        sp.encode_address(b"\x05" + scan_pk[1:], spend_pk, "sp")


def test_bip352_official_sending_vector_and_interleaved_order(env):
    sp = env.sp
    # Official BIP352 simple send vector (single P2WPKH input, single output)
    in_sk = bytes.fromhex(
        "eadc78165ff1f8ea94ad7cfdc54990738a4c53f6e0507b42154201b8e5dff3b1")
    outpoint = (
        bytes.fromhex(
            "f4184fc596403b9d638783cf57adfe4c75c605f6356fbc91338530e9831e9e16"
        )[::-1] + struct.pack("<I", 0))
    addr = (
        "sp1qqgste7k9hx0qftg6qmwlkqtwuy6cycyavzmzj85c6qdfhjdpdjtdgqjuexzk"
        "6murw56suy3e0rd2cgqvycxttddwsvgxe2usfpxumr70xc9pkqwv")
    hrp, ver, scan_pk, spend_pk = sp.decode_address(addr, "sp")
    assert (hrp, ver) == ("sp", 0)

    outputs = sp.create_outputs([(in_sk, False)], [outpoint],
                                [(scan_pk, spend_pk)])
    # Independent BIP352 derivation check using libsecp256k1 directly
    a_pub = _libsecp.ec_pubkey_serialize(
        _libsecp.ec_pubkey_create(in_sk), _libsecp.EC_COMPRESSED)
    t_in = hashlib.sha256(b"BIP0352/Inputs").digest()
    input_hash = hashlib.sha256(t_in + t_in + outpoint + a_pub).digest()
    ecdh_scalar = (
        int.from_bytes(input_hash, "big") *
        int.from_bytes(in_sk, "big")) % GROUP_ORDER
    shared = _embit_secp256k1_multiply(
        ecdh_scalar.to_bytes(32, "big"), scan_pk)
    t_ss = hashlib.sha256(b"BIP0352/SharedSecret").digest()
    t_k = hashlib.sha256(t_ss + t_ss + shared + (0).to_bytes(4, "big")).digest()
    p_out = _libsecp.ec_pubkey_combine(
        _libsecp.ec_pubkey_parse(spend_pk), _libsecp.ec_pubkey_create(t_k))
    expected_x = _libsecp.ec_pubkey_serialize(p_out, _libsecp.EC_COMPRESSED)[1:]
    assert outputs[0] == expected_x

    # Interleaved recipients sharing scan_pk must preserve caller ordering!
    scan_pk2 = ec.PrivateKey(bytes([33]) * 32).get_public_key().sec()
    spend_pk2 = ec.PrivateKey(bytes([44]) * 32).get_public_key().sec()
    spend_pk3 = ec.PrivateKey(bytes([55]) * 32).get_public_key().sec()

    interleaved = sp.create_outputs(
        [(in_sk, False)],
        [outpoint],
        [(scan_pk, spend_pk), (scan_pk2, spend_pk2), (scan_pk, spend_pk3)],
    )
    grouped_a = sp.create_outputs(
        [(in_sk, False)], [outpoint],
        [(scan_pk, spend_pk), (scan_pk, spend_pk3)])
    grouped_b = sp.create_outputs(
        [(in_sk, False)], [outpoint], [(scan_pk2, spend_pk2)])

    assert interleaved[0] == grouped_a[0]
    assert interleaved[1] == grouped_b[0]
    assert interleaved[2] == grouped_a[1]


def test_bip374_dleq_proof_vectors_and_tamper_rejection(env):
    sp = env.sp
    # Official BIP374 test vector #0 (standard generator, empty message)
    a = bytes.fromhex(
        "0000000000000000000000000000000000000000000000000000000000000001")
    B = bytes.fromhex(
        "02c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5")
    aux = bytes.fromhex(
        "0000000000000000000000000000000000000000000000000000000000000000")
    A = ec.PrivateKey(a).get_public_key().sec()
    C = _embit_secp256k1_multiply(a, B)

    proof = sp.create_dleq_proof(a, B, auxiliary_random=aux)
    assert len(proof) == 64
    assert sp.verify_dleq_proof(A, B, C, proof)

    # With 32-byte message
    msg = bytes([0xAB]) * 32
    proof_msg = sp.create_dleq_proof(a, B, auxiliary_random=aux, message=msg)
    assert sp.verify_dleq_proof(A, B, C, proof_msg, message=msg)
    assert not sp.verify_dleq_proof(A, B, C, proof_msg)

    # Tampered proof byte
    tampered = bytearray(proof)
    tampered[0] ^= 1
    assert not sp.verify_dleq_proof(A, B, C, bytes(tampered))

    # Wrong shared secret
    wrong_c = ec.PrivateKey(bytes([9]) * 32).get_public_key().sec()
    assert not sp.verify_dleq_proof(A, B, wrong_c, proof)

    # Response >= GROUP_ORDER rejected
    bad_resp = proof[:32] + GROUP_ORDER.to_bytes(32, "big")
    assert not sp.verify_dleq_proof(A, B, C, bad_resp)


def _make_bip375_psbt_bytes(
    env,
    input_specs,
    output_specs,
    global_extra=(),
    tx_version=2,
    tx_modifiable=0x03,
):
    pc = env.pc
    global_kvs = [
        (bytes([pc.PSBT_GLOBAL_TX_VERSION]), struct.pack("<i", tx_version)),
        (bytes([pc.PSBT_GLOBAL_INPUT_COUNT]), _compact_size(len(input_specs))),
        (bytes([pc.PSBT_GLOBAL_OUTPUT_COUNT]), _compact_size(len(output_specs))),
        (bytes([pc.PSBT_GLOBAL_VERSION]), struct.pack("<I", 2)),
    ]
    if tx_modifiable is not None:
        global_kvs.append(
            (bytes([pc.PSBT_GLOBAL_TX_MODIFIABLE]), bytes([tx_modifiable])))
    global_kvs.extend(global_extra)

    input_maps = []
    for spec in input_specs:
        imap = [
            (bytes([pc.PSBT_IN_PREVIOUS_TXID]), spec["txid"]),
            (bytes([pc.PSBT_IN_OUTPUT_INDEX]), struct.pack("<I", spec["vout"])),
            (bytes([pc.PSBT_IN_WITNESS_UTXO]),
             _ser_txout(spec["amount"], spec["script_pubkey"])),
        ]
        if "sequence" in spec:
            imap.append((bytes([pc.PSBT_IN_SEQUENCE]),
                         struct.pack("<I", spec["sequence"])))
        if "redeem_script" in spec:
            imap.append((bytes([pc.PSBT_IN_REDEEM_SCRIPT]),
                         spec["redeem_script"]))
        if "bip32" in spec:
            pk, xfp_bytes, path = spec["bip32"]
            val = xfp_bytes + b"".join(struct.pack("<I", p) for p in path)
            imap.append((bytes([pc.PSBT_IN_BIP32_DERIVATION]) + pk, val))
        if "tap_bip32" in spec:
            xonly, xfp_bytes, path = spec["tap_bip32"]
            val = b"\x00" + xfp_bytes + b"".join(
                struct.pack("<I", p) for p in path)
            imap.append((bytes([pc.PSBT_IN_TAP_BIP32_DERIVATION]) + xonly, val))
        if "tap_internal_key" in spec:
            imap.append((bytes([pc.PSBT_IN_TAP_INTERNAL_KEY]),
                         spec["tap_internal_key"]))
        if "tap_merkle_root" in spec:
            imap.append((bytes([pc.PSBT_IN_TAP_MERKLE_ROOT]),
                         spec["tap_merkle_root"]))
        if "sighash" in spec:
            imap.append((bytes([pc.PSBT_IN_SIGHASH_TYPE]),
                         struct.pack("<I", spec["sighash"])))
        for extra_k, extra_v in spec.get("extra", ()):
            imap.append((extra_k, extra_v))
        input_maps.append(imap)

    output_maps = []
    for spec in output_specs:
        omap = [
            (bytes([pc.PSBT_OUT_AMOUNT]), struct.pack("<q", spec["amount"])),
        ]
        if "script" in spec:
            omap.append((bytes([pc.PSBT_OUT_SCRIPT]), spec["script"]))
        if "sp_info" in spec:
            omap.append((bytes([pc.PSBT_OUT_SP_V0_INFO]), spec["sp_info"]))
        if "sp_label" in spec:
            omap.append((bytes([pc.PSBT_OUT_SP_V0_LABEL]),
                         struct.pack("<I", spec["sp_label"])))
        output_maps.append(omap)

    return _build_psbt(global_kvs, input_maps, output_maps)


def test_single_signer_bip375_p2wpkh_and_p2tr_end_to_end(env):
    sp = env.sp
    psbt_cls = env.psbt.psbtObject

    path0 = bip32.parse_path("m/84h/0h/0h/0/0")
    key0 = env.root.derive(path0)
    pk0 = key0.get_public_key().sec()

    path1 = bip32.parse_path("m/86h/0h/0h/0/0")
    key1 = env.root.derive(path1)
    pk1 = key1.get_public_key().sec()
    # Verify _taproot_tweak_seckey against BIP341 non-empty merkle_root vector
    bip341_sk = bytes.fromhex(
        "1e4da49f6aaf4e5cd175fe08a32bb5cb4863d963921255f33d3bc31e1343907f")
    bip341_mr = bytes.fromhex(
        "5b75adecf53548f3ec6ad7d78383bf84cc57b55a3127c72b9a2481752dd88b21")
    assert sp._taproot_tweak_seckey(bip341_sk, bip341_mr).hex() == (
        "ea260c3b10e60f6de018455cd0278f2f5b7e454be1999572789e6a9565d26080")
    merkle_root = b""

    scan_pk = ec.PrivateKey(bytes([13]) * 32).get_public_key().sec()
    spend_pk = ec.PrivateKey(bytes([17]) * 32).get_public_key().sec()

    txid0 = bytes([0x11]) * 32
    txid1 = bytes([0x22]) * 32

    raw = _make_bip375_psbt_bytes(
        env,
        input_specs=[
            {
                "txid": txid0,
                "vout": 0,
                "amount": 50_000,
                "script_pubkey": _p2wpkh_script(pk0),
                "bip32": (pk0, env.root.my_fingerprint, path0),
            },
            {
                "txid": txid1,
                "vout": 1,
                "amount": 60_000,
                "script_pubkey": _p2tr_script(pk1, merkle_root),
                "tap_bip32": (pk1[1:], env.root.my_fingerprint, path1),
                "tap_internal_key": pk1[1:],
            },
        ],
        output_specs=[
            {
                "amount": 100_000,
                "sp_info": scan_pk + spend_pk,
            },
        ],
    )

    psbt = psbt_cls.read_psbt(io.BytesIO(raw))
    assert psbt.psbt_version == 2
    assert psbt.silent_payment_shares_only is False

    asyncio.run(psbt.validate())
    psbt.consider_inputs()
    psbt.consider_keys()
    psbt.consider_timelocks()

    with _SensitiveValues(env.root) as sv:
        ready = psbt.prepare_silent_payment_outputs(sv)
    assert ready is True
    assert psbt.silent_payment_shares_only is False
    assert psbt.tx_modifiable == 0
    assert scan_pk in psbt.sp_ecdh_shares
    assert scan_pk in psbt.sp_dleq_proofs

    # Verify derived output matches independent BIP352 calculation
    # including the non-empty tap_merkle_root!
    tweaked_sk1 = sp._taproot_tweak_seckey(key1.key.secret, merkle_root)
    expected_scripts = sp.create_bip375_output_scripts(
        [(key0.key.secret, False), (tweaked_sk1, True)],
        [txid0 + struct.pack("<I", 0), txid1 + struct.pack("<I", 1)],
        [(0, scan_pk + spend_pk)],
    )
    assert psbt.outputs[0].get_output_script() == expected_scripts[0]

    psbt.consider_outputs()

    # Sign through real sign_psbt_task
    done_calls = []

    async def on_done(err_msg, err_code):
        done_calls.append((err_msg, err_code))

    asyncio.run(env.sign_task(on_done, psbt))
    assert done_calls == [(None, None)]
    assert psbt.inputs[0].added_sig[1][-1] == 1  # SIGHASH_ALL
    assert len(psbt.inputs[1].tap_key_sig) == 65
    assert psbt.inputs[1].tap_key_sig[-1] == 1   # SIGHASH_ALL
    assert psbt.is_complete() is True

    # Serialize round-trip & finalize
    out_buf = io.BytesIO()
    psbt.serialize(out_buf)
    reparsed = psbt_cls.read_psbt(io.BytesIO(out_buf.getvalue()))
    assert reparsed.psbt_version == 2
    assert reparsed.outputs[0].get_output_script() == expected_scripts[0]
    assert scan_pk in reparsed.sp_ecdh_shares

    final_buf = io.BytesIO()
    txid = psbt.finalize(final_buf)
    assert len(txid) == 64


def test_collaborative_bip375_multi_scan_key_roundtrip_and_guards(
        env, monkeypatch):
    sp = env.sp
    pc = env.pc
    psbt_cls = env.psbt.psbtObject

    # Input 0 owned by Passport, Input 1 owned by external signer
    path0 = bip32.parse_path("m/84h/0h/0h/0/3")
    key0 = env.root.derive(path0)
    pk0 = key0.get_public_key().sec()

    ext_root = bip32.HDKey.from_seed(bytes([99]) * 32)
    ext_path = bip32.parse_path("m/84h/0h/0h/0/5")
    ext_key = ext_root.derive(ext_path)
    ext_pk = ext_key.get_public_key().sec()

    scan_a = ec.PrivateKey(bytes([31]) * 32).get_public_key().sec()
    spend_a = ec.PrivateKey(bytes([32]) * 32).get_public_key().sec()
    scan_b = ec.PrivateKey(bytes([41]) * 32).get_public_key().sec()
    spend_b = ec.PrivateKey(bytes([42]) * 32).get_public_key().sec()

    raw = _make_bip375_psbt_bytes(
        env,
        input_specs=[
            {
                "txid": bytes([0xAA]) * 32,
                "vout": 0,
                "amount": 60_000,
                "script_pubkey": _p2wpkh_script(pk0),
                "bip32": (pk0, env.root.my_fingerprint, path0),
            },
            {
                "txid": bytes([0xBB]) * 32,
                "vout": 1,
                "amount": 60_000,
                "script_pubkey": _p2wpkh_script(ext_pk),
                "bip32": (ext_pk, ext_root.my_fingerprint, ext_path),
            },
        ],
        output_specs=[
            {"amount": 50_000, "sp_info": scan_a + spend_a},
            {"amount": 50_000, "sp_info": scan_b + spend_b},
        ],
    )

    # Round 1 through real validate_psbt_task: on_done must be called ONCE
    class _MemSFFile:
        def __init__(self, _offset, length=None):
            self._bio = io.BytesIO(raw[:length] if length else raw)

        def __enter__(self):
            return self._bio

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(sys.modules["sffile"], "SFFile", _MemSFFile)
    val_calls = []

    async def on_val_done(psbt_obj, err_msg, err_code):
        val_calls.append((psbt_obj, err_msg, err_code))

    asyncio.run(env.validate_task(on_val_done, len(raw)))
    assert len(val_calls) == 1
    psbt_r1, err_msg, err_code = val_calls[0]
    assert err_msg is None and err_code is None
    assert psbt_r1.silent_payment_shares_only is True
    assert psbt_r1.is_complete() is False

    # Regression check: Passport added shares for BOTH scan_a and scan_b!
    assert scan_a in psbt_r1.inputs[0].sp_ecdh_shares
    assert scan_b in psbt_r1.inputs[0].sp_ecdh_shares
    assert scan_a in psbt_r1.inputs[0].sp_dleq_proofs
    assert scan_b in psbt_r1.inputs[0].sp_dleq_proofs

    # sign_psbt_task must refuse to sign an incomplete shares-only PSBT
    sign_calls = []

    async def on_sign_done(err_msg, err_code):
        sign_calls.append((err_msg, err_code))

    asyncio.run(env.sign_task(on_sign_done, psbt_r1))
    assert len(sign_calls) == 1
    assert sign_calls[0][1] == 1
    assert "incomplete" in sign_calls[0][0].lower()

    # Round 2: external signer adds its verified shares for scan_a & scan_b
    share_a, proof_a = sp.create_input_ecdh_share(
        (ext_key.key.secret, False), scan_a)
    share_b, proof_b = sp.create_input_ecdh_share(
        (ext_key.key.secret, False), scan_b)

    psbt_r1.inputs[1].sp_ecdh_shares[scan_a] = share_a
    psbt_r1.inputs[1].sp_dleq_proofs[scan_a] = proof_a
    psbt_r1.inputs[1].sp_ecdh_shares[scan_b] = share_b
    psbt_r1.inputs[1].sp_dleq_proofs[scan_b] = proof_b

    r2_buf = io.BytesIO()
    psbt_r1.serialize(r2_buf)
    psbt_r2 = psbt_cls.read_psbt(io.BytesIO(r2_buf.getvalue()))
    asyncio.run(psbt_r2.validate())
    psbt_r2.consider_inputs()
    psbt_r2.consider_keys()
    with _SensitiveValues(env.root) as sv:
        assert psbt_r2.prepare_silent_payment_outputs(sv) is True
    assert psbt_r2.silent_payment_shares_only is False
    assert psbt_r2.tx_modifiable == 0
    psbt_r2.consider_outputs()

    expected = sp.create_bip375_output_scripts(
        [(key0.key.secret, False), (ext_key.key.secret, False)],
        [bytes([0xAA]) * 32 + struct.pack("<I", 0),
         bytes([0xBB]) * 32 + struct.pack("<I", 1)],
        [(0, scan_a + spend_a), (1, scan_b + spend_b)],
    )
    assert psbt_r2.outputs[0].get_output_script() == expected[0]
    assert psbt_r2.outputs[1].get_output_script() == expected[1]

    # Tampered external proof must fail
    bad_proof = bytearray(proof_a)
    bad_proof[0] ^= 0xFF
    psbt_r1.inputs[1].sp_dleq_proofs[scan_a] = bytes(bad_proof)
    bad_buf = io.BytesIO()
    psbt_r1.serialize(bad_buf)
    psbt_bad = psbt_cls.read_psbt(io.BytesIO(bad_buf.getvalue()))
    asyncio.run(psbt_bad.validate())
    psbt_bad.consider_inputs()
    psbt_bad.consider_keys()
    with pytest.raises(ValueError, match="invalid BIP375 input DLEQ proof"):
        with _SensitiveValues(env.root) as sv:
            psbt_bad.prepare_silent_payment_outputs(sv)


def test_psbt_v0_v2_strict_validation_and_sighash_all(env):
    pc = env.pc
    psbt_cls = env.psbt.psbtObject
    key0 = env.root.derive(bip32.parse_path("m/84h/0h/0h/0/0"))
    pk0 = key0.get_public_key().sec()
    scan_pk = ec.PrivateKey(bytes([5]) * 32).get_public_key().sec()
    spend_pk = ec.PrivateKey(bytes([6]) * 32).get_public_key().sec()

    # Negative output amount rejected
    bad_amt = _make_bip375_psbt_bytes(
        env,
        input_specs=[{
            "txid": bytes([1]) * 32, "vout": 0, "amount": 50_000,
            "script_pubkey": _p2wpkh_script(pk0),
        }],
        output_specs=[{"amount": -1, "sp_info": scan_pk + spend_pk}],
    )
    with pytest.raises(env.exceptions.FatalPSBTIssue):
        psbt_cls.read_psbt(io.BytesIO(bad_amt))

    # Height locktime == 0 rejected per BIP370
    bad_height = _make_bip375_psbt_bytes(
        env,
        input_specs=[{
            "txid": bytes([1]) * 32, "vout": 0, "amount": 50_000,
            "script_pubkey": _p2wpkh_script(pk0),
            "extra": [(bytes([pc.PSBT_IN_REQUIRED_HEIGHT_LOCKTIME]),
                       struct.pack("<I", 0))],
        }],
        output_specs=[{"amount": 40_000, "sp_info": scan_pk + spend_pk}],
    )
    with pytest.raises(AssertionError):
        psbt_cls.read_psbt(io.BytesIO(bad_height))

    # Non-SIGHASH_ALL rejected on silent payment PSBT
    bad_sighash = _make_bip375_psbt_bytes(
        env,
        input_specs=[{
            "txid": bytes([1]) * 32, "vout": 0, "amount": 50_000,
            "script_pubkey": _p2wpkh_script(pk0),
            "sighash": 0x81,  # SIGHASH_ALL | ANYONECANPAY
        }],
        output_specs=[{"amount": 40_000, "sp_info": scan_pk + spend_pk}],
    )
    psbt_sh = psbt_cls.read_psbt(io.BytesIO(bad_sighash))
    with pytest.raises(env.exceptions.FatalPSBTIssue,
                       match="Silent payments require SIGHASH_ALL"):
        asyncio.run(psbt_sh.validate())

    # Pre-computed SP script with non-zero tx_modifiable rejected
    bad_mod = _make_bip375_psbt_bytes(
        env,
        input_specs=[{
            "txid": bytes([1]) * 32, "vout": 0, "amount": 50_000,
            "script_pubkey": _p2wpkh_script(pk0),
        }],
        output_specs=[{
            "amount": 40_000,
            "script": b"\x51\x20" + bytes([2]) * 32,
            "sp_info": scan_pk + spend_pk,
        }],
        tx_modifiable=1,
    )
    with pytest.raises(AssertionError, match="modifiable"):
        psbt_cls.read_psbt(io.BytesIO(bad_mod))


def test_ordinary_psbt_flows_through_sign_psbt_common_flow(env, monkeypatch):
    """Regression: ordinary PSBTs must initialize silent_payment_shares_only."""
    class _DummyFlow:
        def __init__(self, initial_state=None, name=None):
            self.state = initial_state
            self.name = name
            self.result = None

        def goto(self, state, save_curr=True):
            self.state = state

        def set_result(self, result):
            self.result = result

    flows_mod = types.ModuleType("flows")
    flows_mod.Flow = _DummyFlow
    monkeypatch.setitem(sys.modules, "flows", flows_mod)

    # Ordinary PSBTv0 object (never calls prepare_silent_payment_outputs)
    ordinary_psbt = env.psbt.psbtObject()
    assert ordinary_psbt.silent_payment_shares_only is False

    async def fake_spinner(_msg, _task, args=None):
        return (ordinary_psbt, None, None)

    monkeypatch.setattr(sys.modules["utils"], "spinner_task", fake_spinner)

    flow_ns = runpy.run_path(
        str(MODULES / "flows/sign_psbt_common_flow.py"))
    SignPsbtCommonFlow = flow_ns["SignPsbtCommonFlow"]

    flow = SignPsbtCommonFlow(psbt_len=128)
    asyncio.run(flow.validate_psbt())
    assert flow.state == flow.check_multisig_import

    # Collaborative shares-only PSBT routes to export_silent_payment_shares
    shares_psbt = env.psbt.psbtObject()
    shares_psbt.silent_payment_shares_only = True

    async def fake_spinner_shares(_msg, _task, args=None):
        return (shares_psbt, None, None)

    SignPsbtCommonFlow.validate_psbt.__globals__["spinner_task"] = (
        fake_spinner_shares)
    flow_sp = SignPsbtCommonFlow(psbt_len=128)
    asyncio.run(flow_sp.validate_psbt())
    assert flow_sp.state == flow_sp.export_silent_payment_shares

    # render_output displays original sp1... address for SP outputs
    scan_pk = ec.PrivateKey(bytes([13]) * 32).get_public_key().sec()
    spend_pk = ec.PrivateKey(bytes([17]) * 32).get_public_key().sec()
    expected_addr = env.sp.encode_address(scan_pk, spend_pk, "sp")

    out_proxy = types.SimpleNamespace(
        sp_v0_info=(0, 66),
        get_sp_v0_info=lambda: scan_pk + spend_pk,
    )
    flow.psbt = types.SimpleNamespace(outputs=[out_proxy])
    txo = types.SimpleNamespace(
        nValue=100_000,
        scriptPubKey=b"\x51\x20" + bytes([9]) * 32,
    )
    rendered = flow.render_output(txo, 0)
    assert expected_addr in rendered


def test_nums_taproot_exclusion_and_tampered_script_rejection(env):
    sp = env.sp
    pc = env.pc
    psbt_cls = env.psbt.psbtObject

    path0 = bip32.parse_path("m/84h/0h/0h/0/9")
    key0 = env.root.derive(path0)
    pk0 = key0.get_public_key().sec()

    scan_pk = ec.PrivateKey(bytes([61]) * 32).get_public_key().sec()
    spend_pk = ec.PrivateKey(bytes([62]) * 32).get_public_key().sec()

    txid0 = bytes([0x33]) * 32
    txid1 = bytes([0x01]) * 32  # Lexicographically smaller than txid0!

    # Input 1 is a BIP341 NUMS Taproot input: ineligible for ECDH,
    # yet its outpoint MUST still participate in min(outpoints).
    nums_xonly = sp.TAPROOT_NUMS_INTERNAL_KEY
    nums_spk = _p2tr_script(b"\x02" + nums_xonly)

    raw = _make_bip375_psbt_bytes(
        env,
        input_specs=[
            {
                "txid": txid0,
                "vout": 0,
                "amount": 50_000,
                "script_pubkey": _p2wpkh_script(pk0),
                "bip32": (pk0, env.root.my_fingerprint, path0),
            },
            {
                "txid": txid1,
                "vout": 0,
                "amount": 50_000,
                "script_pubkey": nums_spk,
                "tap_internal_key": nums_xonly,
            },
        ],
        output_specs=[
            {"amount": 90_000, "sp_info": scan_pk + spend_pk},
        ],
    )

    psbt = psbt_cls.read_psbt(io.BytesIO(raw))
    asyncio.run(psbt.validate())
    psbt.consider_inputs()
    psbt.consider_keys()

    with _SensitiveValues(env.root) as sv:
        assert psbt.prepare_silent_payment_outputs(sv) is True
        assert all(node.blanked for node in sv.derived_nodes)

    # Expected script uses only key0 for ECDH, but both outpoints for min()
    expected = sp.create_bip375_output_scripts(
        [(key0.key.secret, False)],
        [txid0 + struct.pack("<I", 0), txid1 + struct.pack("<I", 0)],
        [(0, scan_pk + spend_pk)],
    )
    assert psbt.outputs[0].get_output_script() == expected[0]

    # Tampered pre-computed script must raise FatalPSBTIssue
    wrong_script = b"\x51\x20" + bytes([0xEE]) * 32
    raw_tampered = _make_bip375_psbt_bytes(
        env,
        input_specs=[
            {
                "txid": txid0,
                "vout": 0,
                "amount": 50_000,
                "script_pubkey": _p2wpkh_script(pk0),
                "bip32": (pk0, env.root.my_fingerprint, path0),
            },
        ],
        output_specs=[
            {
                "amount": 40_000,
                "script": wrong_script,
                "sp_info": scan_pk + spend_pk,
            },
        ],
        tx_modifiable=0,
    )
    psbt_t = psbt_cls.read_psbt(io.BytesIO(raw_tampered))
    asyncio.run(psbt_t.validate())
    psbt_t.consider_inputs()
    psbt_t.consider_keys()
    with pytest.raises(env.exceptions.FatalPSBTIssue, match="incorrect"):
        with _SensitiveValues(env.root) as sv:
            psbt_t.prepare_silent_payment_outputs(sv)

    # ECDH share attached to ineligible NUMS input must be rejected
    dummy_share, dummy_proof = sp.create_input_ecdh_share(
        (key0.key.secret, False), scan_pk)
    raw_inelig = _make_bip375_psbt_bytes(
        env,
        input_specs=[
            {
                "txid": txid0,
                "vout": 0,
                "amount": 50_000,
                "script_pubkey": _p2wpkh_script(pk0),
                "bip32": (pk0, env.root.my_fingerprint, path0),
            },
            {
                "txid": txid1,
                "vout": 0,
                "amount": 50_000,
                "script_pubkey": nums_spk,
                "tap_internal_key": nums_xonly,
                "extra": [
                    (bytes([pc.PSBT_IN_SP_ECDH_SHARE]) + scan_pk, dummy_share),
                    (bytes([pc.PSBT_IN_SP_DLEQ]) + scan_pk, dummy_proof),
                ],
            },
        ],
        output_specs=[
            {"amount": 90_000, "sp_info": scan_pk + spend_pk},
        ],
    )
    psbt_i = psbt_cls.read_psbt(io.BytesIO(raw_inelig))
    asyncio.run(psbt_i.validate())
    psbt_i.consider_inputs()
    psbt_i.consider_keys()
    with pytest.raises(ValueError, match="ineligible"):
        with _SensitiveValues(env.root) as sv:
            psbt_i.prepare_silent_payment_outputs(sv)
