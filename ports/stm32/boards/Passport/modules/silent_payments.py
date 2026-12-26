# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# silent_payments.py - BIP352, BIP374, and BIP375 Silent Payment sender helpers

import trezorcrypto
from foundation import secp256k1
from trezorcrypto import ecdsa


FIELD_PRIME = (
    0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F)
GROUP_ORDER = (
    0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141)
K_MAX = 2323
BECH32M_CONST = 0x2BC830A3
_BECH32_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
_BECH32_GENERATORS = (
    0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
GENERATOR_PUBLIC_KEY = bytes.fromhex(
    "0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798")
TAPROOT_NUMS_INTERNAL_KEY = bytes.fromhex(
    "50929b74c1a04954b78b4b6035e97a5e078a5a0f28ec96d547bfee9ace803ac0")


def _bytes32(value):
    return value.to_bytes(32, "big")


def _tagged_hash(tag, message):
    tag_hash = trezorcrypto.sha256(tag.encode()).digest()
    return trezorcrypto.sha256(tag_hash + tag_hash + message).digest()


def _checked_scalar(value):
    if len(value) != 32:
        raise ValueError("invalid secp256k1 scalar length")
    scalar = int.from_bytes(value, "big")
    if scalar == 0 or scalar >= GROUP_ORDER:
        raise ValueError("invalid secp256k1 scalar")
    return scalar


def _hash160(value):
    digest = trezorcrypto.sha256(value).digest()
    return trezorcrypto.ripemd160(digest).digest()


def _bech32_polymod(values):
    checksum = 1
    for value in values:
        top = checksum >> 25
        checksum = ((checksum & 0x1FFFFFF) << 5) ^ value
        for index, generator in enumerate(_BECH32_GENERATORS):
            if (top >> index) & 1:
                checksum ^= generator
    return checksum


def _bech32_hrp_expand(hrp):
    return ([ord(char) >> 5 for char in hrp] + [0] +
            [ord(char) & 31 for char in hrp])


def _convert_bits(values, from_bits, to_bits, pad):
    accumulator = 0
    bit_count = 0
    result = []
    max_value = (1 << to_bits) - 1
    max_accumulator = (1 << (from_bits + to_bits - 1)) - 1

    for value in values:
        if value < 0 or value >> from_bits:
            raise ValueError("invalid bech32 data value")
        accumulator = ((accumulator << from_bits) | value) & max_accumulator
        bit_count += from_bits
        while bit_count >= to_bits:
            bit_count -= to_bits
            result.append((accumulator >> bit_count) & max_value)

    if pad:
        if bit_count:
            result.append((accumulator << (to_bits - bit_count)) & max_value)
    elif bit_count >= from_bits or (
            (accumulator << (to_bits - bit_count)) & max_value):
        raise ValueError("invalid bech32 padding")

    return bytes(result)


def decode_address(address, expected_hrp=None):
    """Decode a BIP352 address into (hrp, version, scan_key, spend_key)."""

    if not isinstance(address, str) or not address or len(address) > 1023:
        raise ValueError("invalid silent payment address length")
    if address.lower() != address and address.upper() != address:
        raise ValueError("mixed-case silent payment address")

    address = address.lower()
    separator = address.rfind("1")
    if separator < 1 or separator + 7 > len(address):
        raise ValueError("invalid silent payment address separator")

    hrp = address[:separator]
    if hrp not in ("sp", "tsp"):
        raise ValueError("invalid silent payment address network")
    if expected_hrp is not None and hrp != expected_hrp:
        raise ValueError("silent payment address network mismatch")

    try:
        data = [_BECH32_CHARSET.index(c) for c in address[separator + 1:]]
    except ValueError:
        raise ValueError("invalid character in silent payment address")
    if _bech32_polymod(_bech32_hrp_expand(hrp) + data) != BECH32M_CONST:
        raise ValueError("invalid silent payment address checksum")

    payload = data[:-6]
    if not payload:
        raise ValueError("missing silent payment address version")
    version = payload[0]
    if version == 31:
        raise ValueError("unsupported silent payment address version")

    key_data = _convert_bits(payload[1:], 5, 8, False)
    if version == 0 and len(key_data) != 66:
        raise ValueError(
            "version 0 silent payment address must contain 66 key bytes")
    if version > 0 and len(key_data) < 66:
        raise ValueError("silent payment address key data is too short")

    scan_public_key = key_data[:33]
    spend_public_key = key_data[33:66]
    _parse_public_key(scan_public_key)
    _parse_public_key(spend_public_key)
    return hrp, version, scan_public_key, spend_public_key


def encode_address(scan_public_key, spend_public_key, hrp="sp", version=0):
    """Encode scan and spend public keys as a BIP352 Bech32m address."""

    if hrp not in ("sp", "tsp"):
        raise ValueError("invalid silent payment address network")
    if not isinstance(version, int) or version < 0 or version > 30:
        raise ValueError("invalid silent payment address version")
    _parse_public_key(scan_public_key)
    _parse_public_key(spend_public_key)
    payload = bytes([version]) + _convert_bits(
        scan_public_key + spend_public_key, 8, 5, True)
    polymod = _bech32_polymod(
        _bech32_hrp_expand(hrp) + list(payload) + [0] * 6) ^ BECH32M_CONST
    checksum = [(polymod >> (5 * (5 - index))) & 31 for index in range(6)]
    return hrp + "1" + "".join(
        _BECH32_CHARSET[value] for value in list(payload) + checksum)


def _lift_x(x_coord):
    if x_coord >= FIELD_PRIME:
        raise ValueError("invalid secp256k1 x coordinate")

    y_squared = (pow(x_coord, 3, FIELD_PRIME) + 7) % FIELD_PRIME
    y_coord = pow(y_squared, (FIELD_PRIME + 1) // 4, FIELD_PRIME)
    if pow(y_coord, 2, FIELD_PRIME) != y_squared:
        raise ValueError("public key is not on secp256k1")
    if y_coord & 1:
        y_coord = FIELD_PRIME - y_coord
    return x_coord, y_coord


def _parse_public_key(public_key):
    if len(public_key) == 33 and public_key[0] in (2, 3):
        point = _lift_x(int.from_bytes(public_key[1:], "big"))
        if (point[1] & 1) != (public_key[0] & 1):
            point = point[0], FIELD_PRIME - point[1]
        return point

    if len(public_key) == 65 and public_key[0] == 4:
        point = (int.from_bytes(public_key[1:33], "big"),
                 int.from_bytes(public_key[33:], "big"))
        if point[0] >= FIELD_PRIME or point[1] >= FIELD_PRIME:
            raise ValueError("invalid secp256k1 public key")
        if (pow(point[1], 2, FIELD_PRIME) -
                (pow(point[0], 3, FIELD_PRIME) + 7)) % FIELD_PRIME:
            raise ValueError("public key is not on secp256k1")
        return point

    raise ValueError("public key must be compressed or uncompressed")


def _compress_point(point):
    return bytes([2 | (point[1] & 1)]) + _bytes32(point[0])


def _generator_multiply(scalar):
    x_coord, y_coord = ecdsa.scalar_multiply(_bytes32(scalar))
    return int.from_bytes(x_coord, "big"), int.from_bytes(y_coord, "big")


def _point_add(left, right):
    if left[0] == right[0] and (left[1] + right[1]) % FIELD_PRIME == 0:
        raise ValueError("point addition produced the point at infinity")
    x_coord, y_coord = ecdsa.point_add(
        _bytes32(left[0]), _bytes32(left[1]),
        _bytes32(right[0]), _bytes32(right[1]))
    return int.from_bytes(x_coord, "big"), int.from_bytes(y_coord, "big")


def _point_multiply(scalar, point):
    result = secp256k1.multiply(_bytes32(scalar), _compress_point(point))
    return _parse_public_key(result)


def _optional_point_multiply(scalar, point):
    scalar %= GROUP_ORDER
    if scalar == 0:
        return None
    return _point_multiply(scalar, point)


def _optional_point_subtract(left, right):
    if right is None:
        return left
    negated = (right[0], (FIELD_PRIME - right[1]) % FIELD_PRIME)
    if left is None:
        return negated
    if left[0] == negated[0] and (left[1] + negated[1]) % FIELD_PRIME == 0:
        return None
    return _point_add(left, negated)


def _taproot_tweak_seckey(internal_seckey, merkle_root=b""):
    scalar = _checked_scalar(internal_seckey)
    point = _generator_multiply(scalar)
    if point[1] & 1:
        scalar = GROUP_ORDER - scalar
    tweak = _checked_scalar(
        _tagged_hash("TapTweak", _bytes32(point[0]) + merkle_root))
    output_scalar = (scalar + tweak) % GROUP_ORDER
    if output_scalar == 0:
        raise ValueError("taproot tweaked private key is zero")
    return _bytes32(output_scalar)


def _normalize_input_key(secret_key, is_taproot):
    scalar = _checked_scalar(secret_key)
    if is_taproot:
        point = _generator_multiply(scalar)
        if point[1] & 1:
            scalar = GROUP_ORDER - scalar
    return scalar


def _aggregate_input_key(input_private_keys):
    aggregate_key = 0
    for secret_key, is_taproot in input_private_keys:
        aggregate_key = (
            aggregate_key + _normalize_input_key(secret_key, is_taproot)
        ) % GROUP_ORDER
    if aggregate_key == 0:
        raise ValueError("aggregate input private key is zero")
    return aggregate_key


def _aggregate_public_keys(public_keys):
    aggregate = None
    for public_key in public_keys:
        point = _parse_public_key(public_key)
        aggregate = point if aggregate is None else _point_add(
            aggregate, point)
    if aggregate is None:
        raise ValueError("no eligible silent payment input public keys")
    return _compress_point(aggregate)


def create_dleq_proof(secret_key, public_key, auxiliary_random=None,
                      generator=GENERATOR_PUBLIC_KEY, message=None):
    """Create a BIP374 proof that a*G and a*B share secret a."""

    secret = _checked_scalar(secret_key)
    public_point = _parse_public_key(public_key)
    generator_point = _parse_public_key(generator)
    if message is None:
        message = bytes()
    elif len(message) not in (0, 32):
        raise ValueError("BIP374 message must contain 32 bytes")
    if auxiliary_random is None:
        auxiliary_random = trezorcrypto.random.bytes(32)
    if len(auxiliary_random) != 32:
        raise ValueError("BIP374 auxiliary random data must contain 32 bytes")

    secret_bytes = _bytes32(secret)
    public_a = _point_multiply(secret, generator_point)
    shared_secret = _point_multiply(secret, public_point)
    auxiliary_hash = _tagged_hash("BIP0374/aux", auxiliary_random)
    masked_secret = bytes(
        left ^ right for left, right in zip(secret_bytes, auxiliary_hash))
    nonce = int.from_bytes(_tagged_hash(
        "BIP0374/nonce",
        masked_secret + _compress_point(public_a) +
        _compress_point(shared_secret) + message), "big") % GROUP_ORDER
    if nonce == 0:
        raise ValueError("BIP374 nonce is zero")

    nonce_g = _point_multiply(nonce, generator_point)
    nonce_b = _point_multiply(nonce, public_point)
    challenge = int.from_bytes(_tagged_hash(
        "BIP0374/challenge",
        _compress_point(public_a) + _compress_point(public_point) +
        _compress_point(shared_secret) + _compress_point(generator_point) +
        _compress_point(nonce_g) + _compress_point(nonce_b) + message), "big")
    response = (nonce + challenge * secret) % GROUP_ORDER
    proof = _bytes32(challenge) + _bytes32(response)

    if not verify_dleq_proof(
            _compress_point(public_a), public_key,
            _compress_point(shared_secret), proof, generator, message):
        raise ValueError("generated BIP374 proof did not verify")
    return proof


def verify_dleq_proof(public_a, public_b, shared_secret, proof,
                      generator=GENERATOR_PUBLIC_KEY, message=None):
    """Return whether a BIP374 discrete-log equality proof is valid."""

    try:
        if len(proof) != 64:
            return False
        if message is None:
            message = bytes()
        elif len(message) not in (0, 32):
            return False

        point_a = _parse_public_key(public_a)
        point_b = _parse_public_key(public_b)
        point_c = _parse_public_key(shared_secret)
        generator_point = _parse_public_key(generator)
        challenge = int.from_bytes(proof[:32], "big")
        response = int.from_bytes(proof[32:], "big")
        if response >= GROUP_ORDER:
            return False

        nonce_g = _optional_point_subtract(
            _optional_point_multiply(response, generator_point),
            _optional_point_multiply(challenge, point_a))
        nonce_b = _optional_point_subtract(
            _optional_point_multiply(response, point_b),
            _optional_point_multiply(challenge, point_c))
        if nonce_g is None or nonce_b is None:
            return False
        expected = int.from_bytes(_tagged_hash(
            "BIP0374/challenge",
            _compress_point(point_a) + _compress_point(point_b) +
            _compress_point(point_c) + _compress_point(generator_point) +
            _compress_point(nonce_g) + _compress_point(nonce_b) + message),
            "big")
        return challenge == expected
    except (TypeError, ValueError):
        return False


def create_global_ecdh_share(input_private_keys, scan_public_key,
                             auxiliary_random=None):
    """Create the BIP375 global ECDH share and matching BIP374 proof."""

    aggregate_key = _aggregate_input_key(input_private_keys)
    scan_point = _parse_public_key(scan_public_key)
    share = _compress_point(_point_multiply(aggregate_key, scan_point))
    proof = create_dleq_proof(
        _bytes32(aggregate_key), scan_public_key, auxiliary_random)
    return share, proof


def create_input_ecdh_share(input_private_key, scan_public_key,
                            auxiliary_random=None):
    """Create a BIP375 per-input ECDH share and BIP374 proof."""

    private_key, is_taproot = input_private_key
    scalar = _normalize_input_key(private_key, is_taproot)
    scan_point = _parse_public_key(scan_public_key)
    share = _compress_point(_point_multiply(scalar, scan_point))
    proof = create_dleq_proof(
        _bytes32(scalar), scan_public_key, auxiliary_random)
    return share, proof


def create_outputs_with_shared_secrets(input_private_keys, outpoints,
                                       recipients):
    """Derive BIP352 x-only outputs and compressed ECDH shared secrets.

    Preserves the caller's recipient ordering even when multiple recipients
    sharing a scan key are interleaved with other recipients.
    """

    if not input_private_keys or not outpoints:
        raise ValueError("input keys and outpoints must be non-empty")
    if not recipients:
        raise ValueError("at least one recipient is required")
    if any(len(outpoint) != 36 for outpoint in outpoints):
        raise ValueError("outpoints must use 36-byte Bitcoin serialization")

    aggregate_key = _aggregate_input_key(input_private_keys)
    aggregate_public_key = _generator_multiply(aggregate_key)
    input_hash = _checked_scalar(_tagged_hash(
        "BIP0352/Inputs",
        min(outpoints) + _compress_point(aggregate_public_key)))

    ecdh_scalar = (input_hash * aggregate_key) % GROUP_ORDER
    if ecdh_scalar == 0:
        raise ValueError("invalid ECDH scalar")

    groups = []
    group_indexes = {}
    for recipient_index, (scan_pk, spend_pk) in enumerate(recipients):
        scan_point = _parse_public_key(scan_pk)
        spend_point = _parse_public_key(spend_pk)
        scan_key = _compress_point(scan_point)
        group_index = group_indexes.get(scan_key)
        if group_index is None:
            group_index = len(groups)
            group_indexes[scan_key] = group_index
            groups.append([scan_point, []])
        groups[group_index][1].append((recipient_index, spend_point))
        if len(groups[group_index][1]) > K_MAX:
            raise ValueError("silent payment recipient group exceeds K_MAX")

    outputs = [None] * len(recipients)
    shared_secrets = []

    for scan_point, entries in groups:
        shared_secret = _point_multiply(ecdh_scalar, scan_point)
        compressed_secret = _compress_point(shared_secret)
        shared_secrets.append(compressed_secret)

        for k_value, (recipient_index, spend_point) in enumerate(entries):
            tweak = _checked_scalar(_tagged_hash(
                "BIP0352/SharedSecret",
                compressed_secret + k_value.to_bytes(4, "big")))
            output_point = _point_add(spend_point, _generator_multiply(tweak))
            outputs[recipient_index] = _bytes32(output_point[0])

    return outputs, shared_secrets


def create_outputs(input_private_keys, outpoints, recipients):
    outputs, _ = create_outputs_with_shared_secrets(
        input_private_keys, outpoints, recipients)
    return outputs


def _ordered_bip375_outputs(output_info):
    """Validate and sort BIP375 output metadata for deterministic k."""

    ordered = []
    seen_indexes = set()
    for output_index, info in output_info:
        if not isinstance(output_index, int) or output_index < 0:
            raise ValueError("invalid BIP375 output index")
        if output_index in seen_indexes:
            raise ValueError("duplicate BIP375 output index")
        if len(info) != 66:
            raise ValueError("BIP375 output info must contain 66 bytes")
        scan_key = info[:33]
        spend_key = info[33:]
        _parse_public_key(scan_key)
        _parse_public_key(spend_key)
        ordered.append((scan_key, spend_key, output_index))
        seen_indexes.add(output_index)

    if not ordered:
        raise ValueError("at least one BIP375 output is required")

    ordered.sort(key=lambda item: (item[0], item[1], item[2]))
    return ordered


def create_bip375_output_scripts(input_private_keys, outpoints, output_info):
    """Return BIP375 P2TR output scripts keyed by original PSBT output index."""

    ordered = _ordered_bip375_outputs(output_info)
    recipients = [(scan_key, spend_key)
                  for scan_key, spend_key, _ in ordered]
    output_keys = create_outputs(input_private_keys, outpoints, recipients)
    return {item[2]: b"\x51\x20" + key
            for item, key in zip(ordered, output_keys)}


def create_bip375_output_scripts_from_shares(
        public_keys_by_input, outpoints, output_info,
        global_shares, input_shares):
    """Derive BIP375 scripts from verified global or per-input shares."""

    if not outpoints or any(len(outpoint) != 36 for outpoint in outpoints):
        raise ValueError("outpoints must use 36-byte Bitcoin serialization")
    ordered = _ordered_bip375_outputs(output_info)
    aggregate_public_key = _aggregate_public_keys(
        public_keys_by_input.values())
    input_hash = _checked_scalar(_tagged_hash(
        "BIP0352/Inputs", min(outpoints) + aggregate_public_key))

    grouped = []
    for scan_key, spend_key, output_index in ordered:
        if not grouped or grouped[-1][0] != scan_key:
            grouped.append([scan_key, []])
        grouped[-1][1].append((spend_key, output_index))

    scripts = {}
    for scan_key, outputs in grouped:
        if len(outputs) > K_MAX:
            raise ValueError("silent payment recipient group exceeds K_MAX")
        if scan_key in global_shares:
            share_point = _parse_public_key(global_shares[scan_key])
        else:
            share_point = None
            for input_index in public_keys_by_input:
                share = input_shares.get(input_index, {}).get(scan_key)
                if share is None:
                    raise ValueError("incomplete BIP375 ECDH coverage")
                point = _parse_public_key(share)
                share_point = (point if share_point is None
                               else _point_add(share_point, point))

        shared_secret = _compress_point(
            _point_multiply(input_hash, share_point))
        for k_value, (spend_key, output_index) in enumerate(outputs):
            tweak = _checked_scalar(_tagged_hash(
                "BIP0352/SharedSecret",
                shared_secret + k_value.to_bytes(4, "big")))
            output_point = _point_add(
                _parse_public_key(spend_key),
                _generator_multiply(tweak))
            scripts[output_index] = b"\x51\x20" + _bytes32(output_point[0])
    return scripts


def verify_bip375_output_scripts(input_private_keys, outpoints, output_info,
                                 output_scripts):
    """Verify every silent-payment PSBT output script and reject extras."""

    expected = create_bip375_output_scripts(
        input_private_keys, outpoints, output_info)
    if set(output_scripts) != set(expected):
        return False
    return all(output_scripts[index] == script
               for index, script in expected.items())


def _matching_public_key(subpaths, key_hash):
    matches = [public_key for public_key in subpaths
               if len(public_key) == 33 and public_key[0] in (2, 3) and
               _hash160(public_key) == key_hash]
    if len(matches) != 1:
        raise ValueError("silent payment input public key is unavailable")
    return matches[0]


def _read_proxy_value(owner, value):
    return owner.get(value) if isinstance(value, tuple) else value


def _collect_psbt_inputs(psbt, sensitive_values, require_all_owned=False):
    import stash
    from utils import keypath_to_str, swab32

    outpoints = []
    input_private_keys = []
    private_keys_by_input = {}
    public_keys_by_input = {}
    eligible_input_indexes = []
    try:
        for input_index, txin in psbt.input_iter():
            outpoints.append(txin.prevout.serialize())
            psbt_input = psbt.inputs[input_index]
            if not psbt_input.has_utxo():
                raise ValueError("silent payment input is missing its UTXO")

            utxo = psbt_input.get_utxo(txin.prevout.n)
            address_type, address_data, is_segwit = utxo.get_address()
            is_taproot = address_type == "p2tr"
            redeem_script = None

            if address_type == "p2pkh":
                is_eligible = True
            elif address_type == "p2sh":
                redeem_script = (psbt_input.get(psbt_input.redeem_script)
                                 if psbt_input.redeem_script else None)
                is_eligible = (not is_segwit and
                               redeem_script is not None and
                               len(redeem_script) == 22 and
                               redeem_script[:2] == b"\x00\x14")
            elif address_type == "p2tr":
                tap_internal_key = getattr(
                    psbt_input, "tap_internal_key", None)
                internal_key = (psbt_input.get(tap_internal_key)
                                if tap_internal_key else None)
                is_eligible = internal_key != TAPROOT_NUMS_INTERNAL_KEY
            else:
                is_eligible = False

            if not is_eligible:
                continue

            which_key = psbt_input.required_key
            owned_path = None
            if isinstance(which_key, bytes):
                if is_taproot:
                    path_info = psbt_input.tap_subpaths.get(which_key)
                    if path_info is not None and not path_info[1]:
                        owned_path = path_info[0]
                else:
                    owned_path = psbt_input.subpaths.get(which_key)
            is_owned = bool(
                owned_path and
                owned_path[0] in (psbt.my_xfp, swab32(psbt.my_xfp)))
            if not is_owned and require_all_owned:
                raise ValueError(
                    "silent payment eligible input is not controlled "
                    "by Passport")

            if is_taproot:
                if len(address_data) != 32:
                    raise ValueError("invalid taproot silent payment input")
                input_public_key = b"\x02" + address_data
            elif is_owned:
                input_public_key = which_key
            elif address_type == "p2pkh":
                input_public_key = _matching_public_key(
                    psbt_input.subpaths, address_data)
            else:
                if address_data and _hash160(redeem_script) != address_data:
                    raise ValueError("invalid P2SH-P2WPKH redeem script")
                input_public_key = _matching_public_key(
                    psbt_input.subpaths, redeem_script[2:])

            _parse_public_key(input_public_key)
            public_keys_by_input[input_index] = input_public_key
            eligible_input_indexes.append(input_index)

            if not is_owned:
                continue

            node = sensitive_values.derive_path(
                keypath_to_str(owned_path), register=False)
            raw_private_key = None
            try:
                public_key = node.public_key()
                expected_pk = public_key[1:] if is_taproot else public_key
                if expected_pk != which_key:
                    raise ValueError(
                        "silent payment input path produced wrong key")

                raw_private_key = node.private_key()
                if is_taproot:
                    merkle_root = (
                        psbt_input.get(psbt_input.tap_merkle_root)
                        if psbt_input.tap_merkle_root else b"")
                    output_private_key = _taproot_tweak_seckey(
                        raw_private_key, merkle_root)
                    stash.blank_object(raw_private_key)
                    raw_private_key = None
                    # Verify the tweaked output key matches the UTXO script.
                    derived_x = _bytes32(_generator_multiply(
                        _checked_scalar(output_private_key))[0])
                    if derived_x != address_data:
                        stash.blank_object(output_private_key)
                        raise ValueError(
                            "taproot output key does not match UTXO")
                else:
                    output_private_key = raw_private_key
                    raw_private_key = None

                input_private_keys.append((output_private_key, is_taproot))
                private_keys_by_input[input_index] = (
                    output_private_key, is_taproot)
            finally:
                if raw_private_key is not None:
                    stash.blank_object(raw_private_key)
                stash.blank_object(node)

        if not eligible_input_indexes:
            raise ValueError("no eligible silent payment inputs")
        if not input_private_keys:
            raise ValueError(
                "no silent payment inputs controlled by Passport")
        return (input_private_keys, outpoints, private_keys_by_input,
                public_keys_by_input, eligible_input_indexes)
    except BaseException:
        for private_key, _ in input_private_keys:
            stash.blank_object(private_key)
        raise


def _verify_existing_bip375_proofs(
        psbt, public_keys_by_input, eligible_input_indexes):
    aggregate_public_key = _aggregate_public_keys(
        public_keys_by_input.values())

    for scan_key, share_value in psbt.sp_ecdh_shares.items():
        share = _read_proxy_value(psbt, share_value)
        proof = _read_proxy_value(psbt, psbt.sp_dleq_proofs[scan_key])
        if not verify_dleq_proof(
                aggregate_public_key, scan_key, share, proof):
            raise ValueError("invalid BIP375 global DLEQ proof")

    eligible_set = set(eligible_input_indexes)
    for input_index, psbt_input in enumerate(psbt.inputs):
        if not psbt_input.sp_ecdh_shares:
            continue
        if input_index not in eligible_set:
            raise ValueError(
                "BIP375 ECDH share supplied on ineligible input")
        public_key = public_keys_by_input[input_index]
        for scan_key, share_value in psbt_input.sp_ecdh_shares.items():
            share = _read_proxy_value(psbt_input, share_value)
            proof = _read_proxy_value(
                psbt_input, psbt_input.sp_dleq_proofs[scan_key])
            if not verify_dleq_proof(
                    public_key, scan_key, share, proof):
                raise ValueError("invalid BIP375 input DLEQ proof")


def create_output_scripts_from_psbt(psbt, addresses, sensitive_values,
                                    expected_hrp=None):
    """Derive BIP352 P2TR scripts for a validated, single-owner PSBT."""

    import stash

    recipients = []
    for address in addresses:
        _, _, scan_key, spend_key = decode_address(address, expected_hrp)
        recipients.append((scan_key, spend_key))

    input_private_keys, outpoints, _, _, _ = _collect_psbt_inputs(
        psbt, sensitive_values, require_all_owned=True)
    try:
        output_keys = create_outputs(
            input_private_keys, outpoints, recipients)
        return [b"\x51\x20" + output_key for output_key in output_keys]
    finally:
        for private_key, _ in input_private_keys:
            stash.blank_object(private_key)


def create_bip375_data_from_psbt(psbt, output_info, sensitive_values):
    """Create scripts and proof data for owned and collaborative inputs."""

    import stash

    (input_private_keys, outpoints, private_keys_by_input,
     public_keys_by_input, eligible_input_indexes) = _collect_psbt_inputs(
         psbt, sensitive_values)
    try:
        _verify_existing_bip375_proofs(
            psbt, public_keys_by_input, eligible_input_indexes)

        scan_keys = []
        seen_scan_keys = set()
        for _, info in output_info:
            scan_key = info[:33]
            if scan_key not in seen_scan_keys:
                seen_scan_keys.add(scan_key)
                scan_keys.append(scan_key)

        all_inputs_owned = (
            len(private_keys_by_input) == len(eligible_input_indexes))
        global_data = {}

        if all_inputs_owned:
            scripts = create_bip375_output_scripts(
                input_private_keys, outpoints, output_info)
            for scan_key in scan_keys:
                global_data[scan_key] = create_global_ecdh_share(
                    input_private_keys, scan_key)
            return scripts, global_data

        missing_shares = False
        for scan_key in scan_keys:
            if scan_key in psbt.sp_ecdh_shares:
                global_data[scan_key] = (
                    _read_proxy_value(psbt, psbt.sp_ecdh_shares[scan_key]),
                    _read_proxy_value(psbt, psbt.sp_dleq_proofs[scan_key]))
                continue

            for input_index, private_key in private_keys_by_input.items():
                psbt_input = psbt.inputs[input_index]
                if scan_key in psbt_input.sp_ecdh_shares:
                    continue
                share, proof = create_input_ecdh_share(
                    private_key, scan_key)
                psbt_input.sp_ecdh_shares[scan_key] = share
                psbt_input.sp_dleq_proofs[scan_key] = proof

            if not all(scan_key in psbt.inputs[index].sp_ecdh_shares
                       for index in eligible_input_indexes):
                missing_shares = True

        if missing_shares:
            return None, global_data

        input_shares = {
            input_index: {
                scan_key: _read_proxy_value(
                    psbt.inputs[input_index],
                    psbt.inputs[input_index].sp_ecdh_shares[scan_key])
                for scan_key in scan_keys
                if scan_key in psbt.inputs[input_index].sp_ecdh_shares}
            for input_index in eligible_input_indexes}
        global_shares = {
            scan_key: data[0] for scan_key, data in global_data.items()}
        scripts = create_bip375_output_scripts_from_shares(
            public_keys_by_input, outpoints, output_info,
            global_shares, input_shares)
        return scripts, global_data
    finally:
        for private_key, _ in input_private_keys:
            stash.blank_object(private_key)
