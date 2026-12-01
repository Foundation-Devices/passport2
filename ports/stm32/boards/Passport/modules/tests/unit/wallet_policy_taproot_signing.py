# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sign a Liana Taproot wallet policy's leaves, end to end.

The policy is Liana's multisig with a recovery key: an unspendable internal key, a
2-of-2 leaf, and a recovery leaf with Passport's own key at <2;3>. The PSBT spends its
first receive address, gives both leaves, and sends change to its first change address.
Passport signs both leaves, and each signature is checked with a BIP340 verifier written
out below, against the sighash embit computed.
"""

import uasyncio
from ubinascii import a2b_base64, unhexlify
from uio import BytesIO

import common
import history
import stash
from psbt import psbtObject
from taproot import tagged_hash
from tasks.double_check_psbt_change_task import double_check_psbt_change_task
from tasks.sign_psbt_task import sign_psbt_task
from wallet_policy import MiniscriptPolicy


class MemorySettings:
    def __init__(self):
        self.values = {}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


if common.settings is None:
    common.settings = MemorySettings()

DESCRIPTOR = (
    "tr(tpubD6NzVbkrYhZ4YdBUPkUhDYj6Sd1QK8vgiCf5RwHnAnSNK5ozemAZzPTYZbgQq4diod7oxFJJYGa8FNRHzRo7U"
    "RkixzQTuudh38xRRdSc4Hu/<0;1>/*,{multi_a(2,[71348c8a/48'/1'/0'/2']tpubDETqQA3MT5x9re3TS6pqNoj"
    "J1oKSJJnTZBkkBip2tayerCPF3JtvnuBzrTWRTXsTs3dWcYwKi8BNwu6WPXNqsQFvpXpLT82eQD6dKiZrZ95/<0;1>/*"
    ",[0ebce71a/48'/1'/0'/2']tpubDFctNo6HmnmRWwqT8RENV3dxMKBv9TsENuaLaHzdWJsMzkaEk1q9GcDMbaeN8XwB"
    "Rv3YT82igkaoWUsvtEMNWngJhVLT3HTDBgKJ6rjmpPx/<0;1>/*),and_v(v:pk([71348c8a/48'/1'/0'/2']tpubD"
    "ETqQA3MT5x9re3TS6pqNojJ1oKSJJnTZBkkBip2tayerCPF3JtvnuBzrTWRTXsTs3dWcYwKi8BNwu6WPXNqsQFvpXpLT"
    "82eQD6dKiZrZ95/<2;3>/*),older(52596))})#mhzs6vz7"
)
XFP = unhexlify('71348c8a')
CHAIN_CODE = unhexlify('6346be07ac18b92e369606863fc78e577e47d057671016300a2fe2dde98e5021')
PRIVATE_KEY = unhexlify('c787c32832b204bbd7f58d2cc40fbbd30f3a2bda23bdb6389961369b090778d6')
PSBT_BASE64 = (
    'cHNidP8BAH0CAAAAAUAStJTuSl0hOn+ezyQ/Y5U+10XLZ23DjkRX0xfEtx1jAAAAAAD9////AoA4AQAAAAAAFgAUMdUt'
    'VSK/Qi3zGOGTOijVdQbUum44SgAAAAAAACJRIDT0O3q7JqI6SrVbwKBrffEHVhPdMFZ7NtLcPZ8r9iycAAAAAAABASug'
    'hgEAAAAAACJRIDWnoAAv4P4QLNCKK0AXtR28fOpPXUKHjCW1MP9OLMe2QhXAMmcl1WCWqQht9qyqhl9ovfrvx3ZTbMiW'
    '2RhYMB4DF6ShbeVBkLU/6Uw5c7dirlGZ3dBg+S1Ev3fUgt77gyOgb0cgWqJDP0diEZqtxtkMYt/npv5XqNomu69nHdh2'
    '515OO/2sIDPy0AVvtVLXhfYbJaNEJiVp7iWxU4Et/waTytVUY2u3ulKcwEIVwDJnJdVglqkIbfasqoZfaL3678d2U2zI'
    'ltkYWDAeAxek2SYHRi7iqb5vmLuEfuU8Lgz9fJb+qBtWfEiO+UDiWF8oIPHIOtAhrFp/A9nxgxzfL0o2MCDT/yN/V3+/'
    '98hyAXcDrQN0zQCywCEWWqJDP0diEZqtxtkMYt/npv5XqNomu69nHdh2515OO/09AdkmB0Yu4qm+b5i7hH7lPC4M/XyW'
    '/qgbVnxIjvlA4lhfcTSMijAAAIABAACAAAAAgAIAAIAAAAAAAAAAACEWM/LQBW+1UteF9hslo0QmJWnuJbFTgS3/BpPK'
    '1VRja7c9AdkmB0Yu4qm+b5i7hH7lPC4M/XyW/qgbVnxIjvlA4lhfDrznGjAAAIABAACAAAAAgAIAAIAAAAAAAAAAACEW'
    '8cg60CGsWn8D2fGDHN8vSjYwINP/I39Xf7/3yHIBdwM9AaFt5UGQtT/pTDlzt2KuUZnd0GD5LUS/d9SC3vuDI6BvcTSM'
    'ijAAAIABAACAAAAAgAIAAIACAAAAAAAAAAEXIDJnJdVglqkIbfasqoZfaL3678d2U2zIltkYWDAeAxekARggl7g0M3Yo'
    'KJif+PCM6Qb3IgZGMnfshNDwWY06R594LKoAAQZzAcBGIB8+Hh2j+GPeucxIGbJpwxX6hUtaITXmkWWr55IlvTE1rCBP'
    'Eh36KOmhuAyoYp31hxkTj1NYHLIcFuGBDV38NpULx7pSnAHAJyDwqbwOE/aWRape+HQIItNrmMq3tjA7Y9AezrNxCrzV'
    '8a0DdM0AsgABBSD4L2td/XWmN/c1IrKqYpG+bANHhv84b0oRZI6COZtXhyEHHz4eHaP4Y965zEgZsmnDFfqFS1ohNeaR'
    'ZavnkiW9MTU9ASUPkqFv6fSupXk4bVzNCvlUS/gcGNPQY0CuyppvYnlIcTSMijAAAIABAACAAAAAgAIAAIABAAAAAAAA'
    'ACEHTxId+ijpobgMqGKd9YcZE49TWByyHBbhgQ1d/DaVC8c9ASUPkqFv6fSupXk4bVzNCvlUS/gcGNPQY0CuyppvYnlI'
    'DrznGjAAAIABAACAAAAAgAIAAIABAAAAAAAAACEH8Km8DhP2lkWqXvh0CCLTa5jKt7YwO2PQHs6zcQq81fE9AVfCgIpj'
    'NH/Aw2AjtD1BsQCuB8X+XGdfujN3OvXnYfRqcTSMijAAAIABAACAAAAAgAIAAIADAAAAAAAAAAEGcwHARiAfPh4do/hj'
    '3rnMSBmyacMV+oVLWiE15pFlq+eSJb0xNawgTxId+ijpobgMqGKd9YcZE49TWByyHBbhgQ1d/DaVC8e6UpwBwCcg8Km8'
    'DhP2lkWqXvh0CCLTa5jKt7YwO2PQHs6zcQq81fGtA3TNALIA'
)
# Passport's key in each leaf: x-only key, leaf hash, and the leaf's BIP342 sighash,
# computed by embit.
TARGETS = (
    (unhexlify('5aa2433f4762119aadc6d90c62dfe7a6fe57a8da26bbaf671dd876e75e4e3bfd'),
     unhexlify('d92607462ee2a9be6f98bb847ee53c2e0cfd7c96fea81b567c488ef940e2585f'),
     unhexlify('ed1bb5867618dc873f7b9a19a1340080237daf44a47c8189e344a52d8372c76c')),
    (unhexlify('f1c83ad021ac5a7f03d9f1831cdf2f4a363020d3ff237f577fbff7c872017703'),
     unhexlify('a16de54190b53fe94c3973b762ae5199ddd060f92d44bf77d482defb8323a06f'),
     unhexlify('015489ba6cf03ec254990d31a47941b55feac27eab80bc31b1e701e35daa6554')),
)

FIELD = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEFFFFFC2F
ORDER = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
GENERATOR = (0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798,
             0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8)


def curve_add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    if p1[0] == p2[0] and p1[1] != p2[1]:
        return None
    if p1 == p2:
        lam = (3 * p1[0] * p1[0] * pow(2 * p1[1], FIELD - 2, FIELD)) % FIELD
    else:
        lam = ((p2[1] - p1[1]) * pow(p2[0] - p1[0], FIELD - 2, FIELD)) % FIELD
    x3 = (lam * lam - p1[0] - p2[0]) % FIELD
    return (x3, (lam * (p1[0] - x3) - p1[1]) % FIELD)


def curve_mul(point, n):
    result = None
    for _ in range(256):
        if n & 1:
            result = curve_add(result, point)
        point = curve_add(point, point)
        n >>= 1
    return result


def bip340_verify(pubkey, msg, sig):
    """Transcribed from the BIP340 reference pseudocode."""
    x = int.from_bytes(pubkey, 'big')
    y_sq = (pow(x, 3, FIELD) + 7) % FIELD
    y = pow(y_sq, (FIELD + 1) // 4, FIELD)
    if x >= FIELD or pow(y, 2, FIELD) != y_sq:
        return False
    point = (x, y if y % 2 == 0 else FIELD - y)
    r = int.from_bytes(sig[0:32], 'big')
    s = int.from_bytes(sig[32:64], 'big')
    if r >= FIELD or s >= ORDER:
        return False
    e = int.from_bytes(tagged_hash('BIP0340/challenge', sig[0:32] + pubkey + msg), 'big') % ORDER
    computed = curve_add(curve_mul(GENERATOR, s), curve_mul(point, ORDER - e))
    return computed is not None and computed[1] % 2 == 0 and computed[0] == r


class AccountSecrets:
    """The owned account's private key, so the test can sign."""

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def derive_path(self, path, register=True):
        from trezorcrypto import bip32
        from utils import str_to_keypath

        numeric_path = str_to_keypath(0, path)[1:]
        assert tuple(numeric_path[:4]) == (0x80000030, 0x80000001, 0x80000000, 0x80000002)
        node = bip32.HDNode(depth=4, fingerprint=0, child_num=0x80000002,
                            chain_code=CHAIN_CODE, private_key=PRIVATE_KEY,
                            curve_name='secp256k1')
        for index in numeric_path[4:]:
            node.derive(index)
        return node


class NoValueCache:
    @staticmethod
    def record_amounts(entries):
        pass


async def run_test():
    policy = MiniscriptPolicy.from_multipath_descriptor('Liana Taproot', 'TBTC', DESCRIPTOR, (1,))
    common.settings.set('chain', 'TBTC')
    common.settings.set('xfp', int.from_bytes(XFP, 'little'))
    common.settings.set('wallet_policies', [policy.serialize()])
    history.verify_amount = lambda *args: None

    results = []

    async def done(error_msg, error_code):
        results.append((error_msg, error_code))

    original_values = stash.SensitiveValues
    original_cache = history.OutptValueCache
    stash.SensitiveValues = AccountSecrets
    history.OutptValueCache = NoValueCache
    try:
        parsed = psbtObject.read_psbt(BytesIO(a2b_base64(PSBT_BASE64)))
        await parsed.validate()
        parsed.consider_inputs()
        parsed.consider_keys()
        parsed.consider_outputs()
        assert parsed.active_policy.policy_id == policy.policy_id
        # The policy's own change address, with its tree, is change.
        assert not parsed.outputs[0].is_change
        assert parsed.outputs[1].is_change and parsed.outputs[1].policy_branch == 1
        checks = []

        async def checked(error_msg, error_code):
            checks.append((error_msg, error_code))

        await double_check_psbt_change_task(checked, parsed)
        assert checks == [(None, None)], checks
        plan = parsed.inputs[0].policy_spend_plan
        assert [(xonly, leaf) for _, xonly, leaf in plan.targets] == [
            (xonly, leaf) for xonly, leaf, _ in TARGETS]
        await sign_psbt_task(done, parsed)
    finally:
        stash.SensitiveValues = original_values
        history.OutptValueCache = original_cache
    assert results == [(None, None)], results

    signatures = parsed.inputs[0].added_tap_script_sigs
    assert set(signatures) == set(xonly + leaf for xonly, leaf, _ in TARGETS)
    for xonly, leaf, digest in TARGETS:
        signature = signatures[xonly + leaf]
        # SIGHASH_DEFAULT adds no sighash byte.
        assert len(signature) == 64
        assert bip340_verify(xonly, digest, signature)
    assert parsed.inputs[0].tap_key_sig is None

    # Written out for the coordinator to finalize: the PSBT isn't complete.
    out = BytesIO()
    parsed.serialize(out)
    raw = out.getvalue()
    for xonly, leaf, _ in TARGETS:
        assert b'\x41\x14' + xonly + leaf in raw
    assert not parsed.is_complete()


def read_compact_size(raw, pos):
    first = raw[pos]
    if first < 0xfd:
        return first, pos + 1
    size = {0xfd: 2, 0xfe: 4, 0xff: 8}[first]
    return int.from_bytes(raw[pos + 1:pos + 1 + size], 'little'), pos + 1 + size


def without_leaf_scripts(raw):
    # The same PSBT without its PSBT_IN_TAP_LEAF_SCRIPT entries: no leaf is given.
    out = bytearray(raw[:5])
    pos = 5
    while pos < len(raw):
        start = pos
        key_len, pos = read_compact_size(raw, pos)
        if not key_len:
            # The end of a map.
            out.append(0)
            continue
        key_type = raw[pos]
        value_len, pos = read_compact_size(raw, pos + key_len)
        pos += value_len
        if key_type != 0x15:
            out.extend(raw[start:pos])
    return bytes(out)


async def run_no_leaf_given_test():
    # The input is still the policy's, so it isn't refused. No path given needs
    # Passport's key, so it's left for the other signers.
    policy = MiniscriptPolicy.from_multipath_descriptor('Liana Taproot', 'TBTC', DESCRIPTOR, (1,))
    common.settings.set('wallet_policies', [policy.serialize()])
    original_values = stash.SensitiveValues
    original_cache = history.OutptValueCache
    stash.SensitiveValues = AccountSecrets
    history.OutptValueCache = NoValueCache
    try:
        raw = without_leaf_scripts(a2b_base64(PSBT_BASE64))
        assert len(raw) < len(a2b_base64(PSBT_BASE64))
        parsed = psbtObject.read_psbt(BytesIO(raw))
        await parsed.validate()
        parsed.consider_inputs()
    finally:
        stash.SensitiveValues = original_values
        history.OutptValueCache = original_cache
    assert parsed.active_policy.policy_id == policy.policy_id
    assert parsed.inputs[0].policy_spend_plan is None
    assert parsed.inputs[0].required_key is None
    assert not parsed.is_complete()


async def run_all():
    await run_test()
    await run_no_leaf_given_test()


uasyncio.run(run_all())
