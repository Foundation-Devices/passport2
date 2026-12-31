# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sign Liana Taproot wallet policies end to end: leaves, and the key path.

The policy is Liana's multisig with a recovery key: an unspendable internal key, a
2-of-2 leaf, and a recovery leaf with Passport's own key at <2;3>. The PSBT spends its
first receive address, gives both leaves, and sends change to its first change address.
Passport signs both leaves, and each signature is checked with a BIP340 verifier written
out below, against the sighash embit computed.

With MANY_INPUTS, from test_wallet_policy_simulator.py, it's the same input many times.
"""

import gc
import uasyncio
from ubinascii import a2b_base64, unhexlify
from uio import BytesIO
from ustruct import pack

import common
import history
import stash
from errors import Error
from exceptions import FatalPSBTIssue
from psbt import psbtObject
from registration_mac import RegistrationKey
from serializations import CTxIn, CTxInWitness, CTxOut, deser_compact_size, ser_string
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


class Seed:
    # The Secure Element's secret, which keys each registration's MAC.
    def fetch(self):
        return bytearray(range(1, 73))


common.pa = Seed()


def registered(policy):
    # The record an import saves.
    with RegistrationKey() as key:
        return key.sign(policy)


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


# PSBT_BASE64 with a BIP86 input of Passport's beside the policy's, first and last. It
# pays Passport's key at 0/7 of the account, with no script tree.
SINGLE_SIG_FIRST_PSBT_BASE64 = (
    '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'
)
SINGLE_SIG_LAST_PSBT_BASE64 = (
    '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'
)


# Liana's single-key inheritance with Passport as the owner: its key is the internal
# key, so Passport signs the key path. The output key and the BIP341 sighash are
# embit's.
KEY_PATH_DESCRIPTOR = (
    "tr([71348c8a/48'/1'/0'/2']tpubDETqQA3MT5x9re3TS6pqNojJ1oKSJJnTZBkkBip2tayerCPF3JtvnuBzrTWRTX"
    "sTs3dWcYwKi8BNwu6WPXNqsQFvpXpLT82eQD6dKiZrZ95/<0;1>/*,and_v(v:pk([0ebce71a/48'/1'/0'/2']tpub"
    "DFctNo6HmnmRWwqT8RENV3dxMKBv9TsENuaLaHzdWJsMzkaEk1q9GcDMbaeN8XwBRv3YT82igkaoWUsvtEMNWngJhVLT"
    "3HTDBgKJ6rjmpPx/<0;1>/*),older(52596)))#nxju0yp5"
)
KEY_PATH_PSBT_BASE64 = (
    'cHNidP8BAH0CAAAAARN1kJkEPAmnRgogYct82/qWnRSe8qWyD39LPfB9zjAfAAAAAAD9////AoA4AQAAAAAAFgAUMdUt'
    'VSK/Qi3zGOGTOijVdQbUum44SgAAAAAAACJRIHMKPr0Za/3XeqepeXXA6tNmMnP1YORuXofEBlKKxy/oAAAAAAABASug'
    'hgEAAAAAACJRILjNO2bd8Sz/Bm6+Nrovk7peeehGjUCPUorCBmTVNuT4IhXBWqJDP0diEZqtxtkMYt/npv5XqNomu69n'
    'Hdh2515OO/0oIDPy0AVvtVLXhfYbJaNEJiVp7iWxU4Et/waTytVUY2u3rQN0zQCywCEWWqJDP0diEZqtxtkMYt/npv5X'
    'qNomu69nHdh2515OO/0dAHE0jIowAACAAQAAgAAAAIACAACAAAAAAAAAAAAhFjPy0AVvtVLXhfYbJaNEJiVp7iWxU4Et'
    '/waTytVUY2u3PQEJgEcxspRyKKRAOVRnwlJoPxKR16MTniyYr6TOXQlEFA685xowAACAAQAAgAAAAIACAACAAAAAAAAA'
    'AAABFyBaokM/R2IRmq3G2Qxi3+em/leo2ia7r2cd2HbnXk47/QEYIAmARzGylHIopEA5VGfCUmg/EpHXoxOeLJivpM5d'
    'CUQUAAEGKgDAJyBPEh36KOmhuAyoYp31hxkTj1NYHLIcFuGBDV38NpULx60DdM0AsgABBSAfPh4do/hj3rnMSBmyacMV'
    '+oVLWiE15pFlq+eSJb0xNSEHHz4eHaP4Y965zEgZsmnDFfqFS1ohNeaRZavnkiW9MTUdAHE0jIowAACAAQAAgAAAAIAC'
    'AACAAQAAAAAAAAAhB08SHfoo6aG4DKhinfWHGROPU1gcshwW4YENXfw2lQvHPQE8RrPkLWLagtM9HuJAzOXEf/zIsgc3'
    'Cln9Hwfcqe6ZYg685xowAACAAQAAgAAAAIACAACAAQAAAAAAAAABBioAwCcgTxId+ijpobgMqGKd9YcZE49TWByyHBbh'
    'gQ1d/DaVC8etA3TNALIA'
)
OUTPUT_KEY = unhexlify('b8cd3b66ddf12cff066ebe36ba2f93ba5e79e8468d408f528ac20664d536e4f8')
KEY_PATH_DIGEST = unhexlify('b7cc2d71329e72602442d73b574d773b1156e7c091fc862576188fb610af12cd')

# The same policy, two inputs: receive index 0 arrives with its key path signature,
# made by embit, and receive index 1 is Passport's to sign. Each input's output key
# and BIP341 sighash are embit's.
FINALIZE_PSBT_BASE64 = (
    'cHNidP8BAHsCAAAAAhGZYX0QxaxyKILtfMOF26/WS6Z35cGf/0Ii37t6EbW8AAAAAAD9////+aA0BURbmMp1bXc+ZVpp'
    'daC9PBwGngKtFAaNTXcvY4MBAAAAAP3///8BKJQCAAAAAAAWABQx1S1VIr9CLfMY4ZM6KNV1BtS6bgAAAAAAAQEroIYB'
    'AAAAAAAiUSC4zTtm3fEs/wZuvja6L5O6XnnoRo1Aj1KKwgZk1Tbk+CIVwVqiQz9HYhGarcbZDGLf56b+V6jaJruvZx3Y'
    'dudeTjv9KCAz8tAFb7VS14X2GyWjRCYlae4lsVOBLf8Gk8rVVGNrt60DdM0AssAhFlqiQz9HYhGarcbZDGLf56b+V6ja'
    'JruvZx3YdudeTjv9HQBxNIyKMAAAgAEAAIAAAACAAgAAgAAAAAAAAAAAIRYz8tAFb7VS14X2GyWjRCYlae4lsVOBLf8G'
    'k8rVVGNrtz0BCYBHMbKUciikQDlUZ8JSaD8SkdejE54smK+kzl0JRBQOvOcaMAAAgAEAAIAAAACAAgAAgAAAAAAAAAAA'
    'ARcgWqJDP0diEZqtxtkMYt/npv5XqNomu69nHdh2515OO/0BGCAJgEcxspRyKKRAOVRnwlJoPxKR16MTniyYr6TOXQlE'
    'FAETQPlkXFsnLlV9W9pZoezaoj6S4NSyuUj4gJzoWhEzN037+pdYQxPj+TCzbBgaUED3wxSo/tFyrZH58YOcPgTBiw8A'
    'AQErcBEBAAAAAAAiUSDtuuOinHrB2pqU18BVU+5t/D0K79rq5xeZqN9sy/zrZCIVwEPerSG02NCegVnd9ykpBOTlaSa+'
    'McsUqk1s9b9AHehlKCCnFGyZSuBpWD7sVe0/FaV8IjVb0UTbBMLtbgcztOS5za0DdM0AssAhFkPerSG02NCegVnd9ykp'
    'BOTlaSa+McsUqk1s9b9AHehlHQBxNIyKMAAAgAEAAIAAAACAAgAAgAAAAAABAAAAIRanFGyZSuBpWD7sVe0/FaV8IjVb'
    '0UTbBMLtbgcztOS5zT0Ba2ObqZbU5zsc5ZUmzzpDqOX73tRx5fnoYyHJU9J8co0OvOcaMAAAgAEAAIAAAACAAgAAgAAA'
    'AAABAAAAARcgQ96tIbTY0J6BWd33KSkE5OVpJr4xyxSqTWz1v0Ad6GUBGCBrY5upltTnOxzllSbPOkOo5fve1HHl+ehj'
    'IclT0nxyjQAA'
)
FINALIZE_INPUTS = (
    (OUTPUT_KEY,
     unhexlify('bad4bfa36e8f70f5b0f55625228050277a548e0f602434bc0b1b45d8ce045c2e')),
    (unhexlify('edbae3a29c7ac1da9a94d7c05553ee6dfc3d0aefdaeae71799a8df6ccbfceb64'),
     unhexlify('84e513aaae5259e0434f5614cb50e52eaebd6207f7953c2829f5cfe60c71e965')),
)
PRESIGNED = unhexlify('f9645c5b272e557d5bda59a1ecdaa23e92e0d4b2b948f8809ce85a1133374dfb'
                      'fa97584313e3f930b36c181a5040f7c314a8fed172ad91f9f1839c3e04c18b0f')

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
    common.settings.set('wallet_policies', [registered(policy)])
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
        # Both leaves, in the policy's order.
        assert parsed.inputs[0].policy_leaves == (0, 1)
        assert parsed.inputs[0].required_key == set(xonly for xonly, _, _ in TARGETS)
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


async def run_key_path_test():
    policy = MiniscriptPolicy.from_multipath_descriptor('Liana Taproot', 'TBTC', KEY_PATH_DESCRIPTOR, (0,))
    common.settings.set('wallet_policies', [registered(policy)])
    results = []

    async def done(error_msg, error_code):
        results.append((error_msg, error_code))

    original_values = stash.SensitiveValues
    original_cache = history.OutptValueCache
    stash.SensitiveValues = AccountSecrets
    history.OutptValueCache = NoValueCache
    try:
        parsed = psbtObject.read_psbt(BytesIO(a2b_base64(KEY_PATH_PSBT_BASE64)))
        await parsed.validate()
        parsed.consider_inputs()
        parsed.consider_keys()
        parsed.consider_outputs()
        assert parsed.outputs[1].is_change
        # Only the key path: Passport isn't in the heir's leaf.
        assert parsed.inputs[0].policy_leaves == (None,)
        await sign_psbt_task(done, parsed)
    finally:
        stash.SensitiveValues = original_values
        history.OutptValueCache = original_cache
    assert results == [(None, None)], results

    signature = parsed.inputs[0].tap_key_sig
    assert len(signature) == 64
    # Tweaked with the policy's merkle root: valid for the output key itself.
    assert bip340_verify(OUTPUT_KEY, KEY_PATH_DIGEST, signature)
    assert parsed.inputs[0].added_tap_script_sigs == {}
    # A key path signature completes the input, so the transaction can be finalized.
    assert parsed.is_complete()


async def run_finalize_test():
    # The final transaction keeps the signature an input arrived with, read from
    # flash, beside the one Passport adds.
    policy = MiniscriptPolicy.from_multipath_descriptor('Liana Taproot', 'TBTC', KEY_PATH_DESCRIPTOR, (0,))
    common.settings.set('wallet_policies', [registered(policy)])
    results = []

    async def done(error_msg, error_code):
        results.append((error_msg, error_code))

    original_values = stash.SensitiveValues
    original_cache = history.OutptValueCache
    stash.SensitiveValues = AccountSecrets
    history.OutptValueCache = NoValueCache
    try:
        parsed = psbtObject.read_psbt(BytesIO(a2b_base64(FINALIZE_PSBT_BASE64)))
        await parsed.validate()
        parsed.consider_inputs()
        parsed.consider_keys()
        parsed.consider_outputs()
        assert parsed.presigned_inputs == {0}
        assert parsed.inputs[0].policy_leaves is None
        assert parsed.inputs[1].policy_leaves == (None,)
        await sign_psbt_task(done, parsed)
        assert results == [(None, None)], results
        assert parsed.is_complete()
        out = BytesIO()
        parsed.finalize(out)
    finally:
        stash.SensitiveValues = original_values
        history.OutptValueCache = original_cache

    fd = BytesIO(out.getvalue())
    # Version, then the witness marker and flag.
    assert fd.read(6)[4:] == b'\x00\x01'
    for _ in range(deser_compact_size(fd)):
        CTxIn().deserialize(fd)
    for _ in range(deser_compact_size(fd)):
        CTxOut().deserialize(fd)
    signatures = []
    for _ in FINALIZE_INPUTS:
        witness = CTxInWitness()
        witness.deserialize(fd)
        assert len(witness.scriptWitness.stack) == 1, witness
        signatures.append(witness.scriptWitness.stack[0])
    # Only the lock time is left.
    assert len(fd.read()) == 4
    assert signatures[0] == PRESIGNED
    for (output_key, digest), signature in zip(FINALIZE_INPUTS, signatures):
        assert len(signature) == 64
        assert bip340_verify(output_key, digest, signature)


def read_compact_size(raw, pos):
    first = raw[pos]
    if first < 0xfd:
        return first, pos + 1
    size = {0xfd: 2, 0xfe: 4, 0xff: 8}[first]
    return int.from_bytes(raw[pos + 1:pos + 1 + size], 'little'), pos + 1 + size


def edit_entries(raw, key_type, edit):
    # The same PSBT with each entry of this key type given the value edit() returns
    # for it, or dropped where that is None. New values are shorter than 0xfd bytes.
    out = bytearray(raw[:5])
    pos = 5
    while pos < len(raw):
        start = pos
        key_len, pos = read_compact_size(raw, pos)
        if not key_len:
            # The end of a map.
            out.append(0)
            continue
        key_end = pos + key_len
        value_len, pos = read_compact_size(raw, key_end)
        value = raw[pos:pos + value_len]
        pos += value_len
        if raw[key_end - key_len] != key_type:
            out.extend(raw[start:pos])
            continue
        value = edit(value)
        if value is not None:
            out.extend(raw[start:key_end])
            out.append(len(value))
            out.extend(value)
    return bytes(out)


def without_leaf_scripts(raw):
    # The same PSBT without its PSBT_IN_TAP_LEAF_SCRIPT entries: no leaf is given.
    return edit_entries(raw, 0x15, lambda value: None)


async def run_tap_key_sig_length_test():
    # BIP371 key path signatures are 64 bytes, or 65 with a sighash type. The
    # signature the first input arrives with is refused at any other length.
    policy = MiniscriptPolicy.from_multipath_descriptor('Liana Taproot', 'TBTC', KEY_PATH_DESCRIPTOR, (0,))
    common.settings.set('wallet_policies', [registered(policy)])
    raw = a2b_base64(FINALIZE_PSBT_BASE64)
    original_values = stash.SensitiveValues
    original_cache = history.OutptValueCache
    stash.SensitiveValues = AccountSecrets
    history.OutptValueCache = NoValueCache
    try:
        for length in (63, 65, 66):
            changed = edit_entries(raw, 0x13, lambda value: (value + b'\x01\x01')[:length])
            assert len(changed) == len(raw) + length - 64
            parsed = psbtObject.read_psbt(BytesIO(changed))
            try:
                await parsed.validate()
            except FatalPSBTIssue as error:
                assert length != 65 and str(error).startswith('Input #0: '), (length, error)
            else:
                assert length == 65, length
                assert parsed.inputs[0].fully_signed
    finally:
        stash.SensitiveValues = original_values
        history.OutptValueCache = original_cache


async def run_no_leaf_given_test():
    # The input is still the policy's, so it isn't refused. No path given needs
    # Passport's key, so it's left for the other signers.
    policy = MiniscriptPolicy.from_multipath_descriptor('Liana Taproot', 'TBTC', DESCRIPTOR, (1,))
    common.settings.set('wallet_policies', [registered(policy)])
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
    assert parsed.inputs[0].policy_leaves is None
    assert parsed.inputs[0].required_key is None
    assert not parsed.is_complete()


async def run_single_sig_beside_policy_test():
    # A policy's review shows only the policy's inputs, so another input of ours is
    # refused, wherever it is (SFT-8813).
    policy = MiniscriptPolicy.from_multipath_descriptor('Liana Taproot', 'TBTC', DESCRIPTOR, (1,))
    common.settings.set('wallet_policies', [registered(policy)])
    original_values = stash.SensitiveValues
    original_cache = history.OutptValueCache
    stash.SensitiveValues = AccountSecrets
    history.OutptValueCache = NoValueCache
    try:
        for encoded, single_sig in ((SINGLE_SIG_FIRST_PSBT_BASE64, 0), (SINGLE_SIG_LAST_PSBT_BASE64, 1)):
            mixed = psbtObject.read_psbt(BytesIO(a2b_base64(encoded)))
            await mixed.validate()
            try:
                mixed.consider_inputs()
                assert False, 'A single-sig input was signed beside a policy'
            except FatalPSBTIssue as exc:
                message = exc.args[0]
            assert message == 'Cannot mix registered wallet policy and single-sig inputs', message
            assert mixed.active_policy.policy_id == policy.policy_id
            assert mixed.inputs[single_sig].required_key
            assert mixed.inputs[single_sig].policy_leaves is None
            assert mixed.inputs[1 - single_sig].policy_leaves == (0, 1)
    finally:
        stash.SensitiveValues = original_values
        history.OutptValueCache = original_cache


def with_inputs(raw, count):
    # The same PSBT with its only input given count times, each from its own transaction.
    assert raw[5:7] == b'\x01\x00'
    size, start = read_compact_size(raw, 7)
    txn = raw[start:start + size]
    assert txn[4] == 1
    txins = b''.join(pack('<I', index) + txn[9:46] for index in range(count))
    start += size + 1
    pos = start
    while raw[pos]:
        for _ in range(2):
            size, pos = read_compact_size(raw, pos)
            pos += size
    pos += 1
    return (raw[:7] + ser_string(txn[:4] + bytes([count]) + txins + txn[46:]) + b'\x00' +
            raw[start:pos] * count + raw[pos:])


async def run_many_inputs_test():
    # What checking an input of the policy leaves in the heap has to be next to nothing.
    # Its spend plan takes 1 KB here in small objects, which break up Passport's heap
    # until the screen can't be drawn.
    policy = MiniscriptPolicy.from_multipath_descriptor('Liana Taproot', 'TBTC', DESCRIPTOR, (1,))
    common.settings.set('chain', 'TBTC')
    common.settings.set('xfp', int.from_bytes(XFP, 'little'))
    common.settings.set('wallet_policies', [registered(policy)])
    history.verify_amount = lambda *args: None

    results = []

    async def done(error_msg, error_code):
        results.append((error_msg, error_code))

    original_values = stash.SensitiveValues
    original_cache = history.OutptValueCache
    stash.SensitiveValues = AccountSecrets
    history.OutptValueCache = NoValueCache
    try:
        held = []
        for count in (5, 40):
            parsed = psbtObject.read_psbt(BytesIO(with_inputs(a2b_base64(PSBT_BASE64), count)))
            await parsed.validate()
            gc.collect()
            free = gc.mem_free()
            parsed.consider_inputs()
            gc.collect()
            held.append(free - gc.mem_free())
        assert held[1] - held[0] < 35 * 200, held

        parsed.consider_keys()
        parsed.consider_outputs()
        await sign_psbt_task(done, parsed)
        assert results == [(None, None)], results
        for inp in parsed.inputs:
            assert set(inp.added_tap_script_sigs) == set(xonly + leaf for xonly, leaf, _ in TARGETS)

        # The signer signs only where the review showed.
        changed = psbtObject.read_psbt(BytesIO(with_inputs(a2b_base64(PSBT_BASE64), 2)))
        await changed.validate()
        changed.consider_inputs()
        changed.inputs[1].policy_leaves = (1,)
        await sign_psbt_task(done, changed)
        assert results[1:] == [('Input #1 changed after it was checked', Error.PSBT_FATAL_ERROR)], results
    finally:
        stash.SensitiveValues = original_values
        history.OutptValueCache = original_cache


async def run_all():
    await run_test()
    await run_key_path_test()
    await run_finalize_test()
    await run_tap_key_sig_length_test()
    await run_no_leaf_given_test()
    await run_single_sig_beside_policy_test()


uasyncio.run(run_many_inputs_test() if MANY_INPUTS else run_all())
