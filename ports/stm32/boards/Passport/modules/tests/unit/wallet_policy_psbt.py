# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

"""MicroPython integration smoke test for registered P2WSH policy matching."""

import gc
import uasyncio
from ubinascii import a2b_base64, unhexlify
from uio import BytesIO

import common
import history
import stash
from exceptions import FatalPSBTIssue, FraudulentChangeOutput
from psbt import psbtObject
from registration_mac import RegistrationKey
from tasks.sign_psbt_task import sign_psbt_task
from tasks.validate_psbt_task import validate_psbt_task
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


class WatchOnlyNode:
    """The fixture's keys are xpubs. Signing derives an account node once and each
    input's key from a clone of it, so step down without the private key here."""

    def __init__(self, node):
        self.node = node

    def clone(self):
        return WatchOnlyNode(self.node.clone())

    def derive(self, index):
        self.node.derive(index, True)

    def public_key(self):
        return self.node.public_key()


def blank_watch_only(item, blank=stash.blank_object):
    blank(item.node if isinstance(item, WatchOnlyNode) else item)


class FixturePublicValues:
    """Stand in for the keystore using the fixture's owned account xpub."""

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def derive_path(self, path, register=True):
        import chains
        from public_constants import AF_CLASSIC
        from utils import str_to_keypath

        policy = MiniscriptPolicy.deserialize(common.settings.get('wallet_policies')[0])
        key = policy.keys[policy.owned_key_indexes[0]]
        numeric_path = str_to_keypath(0, path)[1:]
        assert tuple(numeric_path[:len(key.path)]) == key.path
        node = chains.current_chain().deserialize_node(key.xpub, AF_CLASSIC)
        for index in numeric_path[len(key.path):]:
            node.derive(index, True)
        return WatchOnlyNode(node)


OWNED_KEY = (
    "[4ba43603/84'/0'/0']"
    'xpub6CFtfy4QXsEUW5CtgE7mZe1Lvs15Yw7ctjdyaDRy89JdhtyM1wFf8uY2BdyJ3JmAFfrHdw77hEit1ebVXxB2dytGAvq9mmQJ2c83G1q8P7A'
)
FOREIGN_KEY = (
    "[8dfc9b34/84'/0'/0']"
    'xpub6DCej1mg88MtuioUhGkKje5aJMMFbUswXEcrqt46xGCtwy48Q6D5YaFrhWykLp4ZeqM6XpeXxWuudr7EZkmMT4abxjZRMEhFRBw4SRmjTzY'
)
PSBT_BASE64 = (
    'cHNidP8BAH0CAAAAARERERERERERERERERERERERERERERERERERERERERERAAAAAAD+////AkCcAAAAAAAAFgAU+VKOB0Yx'
    'CX/JIFOUnH4pv76pmxt45gAAAAAAACIAIBQNx0qU+iLrkj8cwktB0/JDXPxgHaxHJwQE4AX2biNHAAAAAAABASughgEAAAAA'
    'ACIAIL1vQENUdKouleK1JZzGQSakjVf6Edv+C09oOEzkGPG7AQVLIQIE4W+zgtYA9gyHBVoH0QTwDeJv4cIajiUN0zWuRHEp'
    'RqxzZCEDSfcwW2+LRqxR53wkQyso0V56ZmcmEN1Bu9w0JUgxjnmtWrJoIgYCBOFvs4LWAPYMhwVaB9EE8A3ib+HCGo4lDdM1'
    'rkRxKUYYS6Q2A1QAAIAAAACAAAAAgAAAAAAFAAAAIgYDSfcwW2+LRqxR53wkQyso0V56ZmcmEN1Bu9w0JUgxjnkYjfybNFQA'
    'AIAAAACAAAAAgAAAAAAFAAAAAAABAUshApWOxM8od+Dx3R9ioG/Vi/Iebvd7cMCz/x1xixzhgZj6rHNkIQPVlFife7kL+nve'
    'D8adbK1Lq/DMwLoDlx/GFT0kj8ql/q1asmgiAgKVjsTPKHfg8d0fYqBv1YvyHm73e3DAs/8dcYsc4YGY+hhLpDYDVAAAgAAA'
    'AIAAAACAAQAAAAYAAAAiAgPVlFife7kL+nveD8adbK1Lq/DMwLoDlx/GFT0kj8ql/hiN/Js0VAAAgAAAAIAAAACAAQAAAAYA'
    'AAAA'
)


def spend_plan(psbt):
    # The plan the signer makes for the first input.
    _, txin = next(psbt.input_iter())
    inp = psbt.inputs[0]
    return inp.checked_plan(psbt, 0, inp.get_utxo(txin.prevout.n).scriptPubKey)


async def run_test():
    policy = MiniscriptPolicy(
        'Recovery', 'BTC',
        'wsh(or_d(pk(@0/**),and_v(v:pk(@1/**),older(10))))',
        (OWNED_KEY, FOREIGN_KEY), (0,))
    common.settings.set('chain', 'BTC')
    common.settings.set('xfp', 53912651)
    common.settings.set('wallet_policies', [registered(policy)])

    parsed = psbtObject.read_psbt(BytesIO(a2b_base64(PSBT_BASE64)))
    await parsed.validate()
    history.verify_amount = lambda *args: None
    parsed.consider_inputs()
    parsed.consider_keys()
    parsed.consider_outputs()

    assert parsed.active_policy.policy_id == policy.policy_id
    plan = spend_plan(parsed)
    assert plan.policy_id == policy.policy_id
    assert plan.branch == 0 and plan.address_index == 5
    assert parsed.inputs[0].required_key == {plan.expected_pubkey}
    assert parsed.outputs[1].is_change
    assert parsed.outputs[1].policy_branch == 1
    assert parsed.outputs[1].policy_address_index == 6

    # Liana includes complete output derivations but may omit the change
    # output's witness script.  The registered policy must reconstruct and
    # verify it rather than rejecting an otherwise complete PSBT.
    omitted_output_script = psbtObject.read_psbt(BytesIO(a2b_base64(PSBT_BASE64)))
    await omitted_output_script.validate()
    omitted_output_script.consider_inputs()
    omitted_output_script.outputs[1].witness_script = None
    omitted_output_script.consider_outputs()
    assert omitted_output_script.outputs[1].is_change
    assert omitted_output_script.outputs[1].policy_branch == 1
    assert omitted_output_script.outputs[1].policy_address_index == 6

    # An altered input derivation must fail policy matching before signing. Inputs
    # are parsed from the PSBT on each pass, so alter it there: our key's path ends
    # .../0/5 and now claims .../0/7.
    tampered = a2b_base64(PSBT_BASE64)
    ours = unhexlify('4ba43603540000800000008000000080000000000500000000')[:-1]
    at = tampered.find(ours)
    assert at > 0 and tampered.find(ours, at + 1) < 0
    tampered = bytearray(tampered)
    tampered[at + len(ours) - 4] = 7
    tampered_input = psbtObject.read_psbt(BytesIO(bytes(tampered)))
    await tampered_input.validate()
    try:
        tampered_input.consider_inputs()
        assert False, 'Tampered policy input was accepted'
    except FatalPSBTIssue:
        pass

    # Input matching can succeed while independently altered change metadata
    # must still be rejected as fraudulent change.
    tampered_change = psbtObject.read_psbt(BytesIO(a2b_base64(PSBT_BASE64)))
    await tampered_change.validate()
    tampered_change.consider_inputs()
    tampered_change.outputs[1].parse_subpaths(53912651)
    for path in tampered_change.outputs[1].subpaths.values():
        if path[0] == 53912651:
            path[-1] = 8
    try:
        tampered_change.consider_outputs()
        assert False, 'Tampered policy change was accepted'
    except FraudulentChangeOutput:
        pass

    # Resource failures must reach the out-of-memory handler rather than be
    # reported as fraudulent change. Actual matching errors still fail closed.
    from policy_errors import WalletPolicyError
    original_match = MiniscriptPolicy.match_derivations
    for failure in (MemoryError, WalletPolicyError, ValueError, TypeError, KeyError):
        resource_failure = psbtObject.read_psbt(BytesIO(a2b_base64(PSBT_BASE64)))
        await resource_failure.validate()
        resource_failure.consider_inputs()

        def fail_match(*args):
            raise failure('policy matching failed')

        MiniscriptPolicy.match_derivations = fail_match
        try:
            try:
                resource_failure.consider_outputs()
                assert False, 'Policy matching failure was accepted'
            except MemoryError:
                assert failure is MemoryError
            except FraudulentChangeOutput:
                assert failure is not MemoryError
        finally:
            MiniscriptPolicy.match_derivations = original_match


def with_signature(raw, pubkey):
    # The PSBT with a signature by this key at the start of its first input's map. Its
    # bytes don't matter: Passport doesn't check the signatures it is given.
    pos = 5
    while raw[pos]:
        for _ in range(2):
            # A field's key, then its value. No length here takes over three bytes.
            size, pos = raw[pos], pos + 1
            if size == 0xfd:
                size, pos = raw[pos] | raw[pos + 1] << 8, pos + 2
            pos += size
    pos += 1
    signature = b'\x30\x44\x02\x20' + b'\x11' * 32 + b'\x02\x20' + b'\x22' * 32 + b'\x01'
    return raw[:pos] + b'\x22\x02' + pubkey + bytes([len(signature)]) + signature + raw[pos:]


async def run_already_signed_test():
    # Passport signed the PSBT above already and it is opened again: the review is the
    # policy's again, with its change and spending paths, and nothing is left to sign.
    raw = a2b_base64(PSBT_BASE64)
    first = psbtObject.read_psbt(BytesIO(raw))
    await first.validate()
    first.consider_inputs()
    first.find_signed_wallet()
    first.consider_outputs()
    assert not first.wallet_already_signed
    plan = spend_plan(first)

    again = psbtObject.read_psbt(BytesIO(with_signature(raw, plan.expected_pubkey)))
    await again.validate()
    again.consider_inputs()
    assert again.active_policy is None
    again.find_signed_wallet()
    again.consider_keys()
    again.consider_outputs()
    assert again.active_policy.policy_id == first.active_policy.policy_id
    assert again.inputs[0].policy_leaves == ()
    assert again.inputs[0].required_key is None
    assert again.outputs[1].is_change
    assert [label for label, _ in again.warnings] == \
        ['Already Signed'] + [label for label, _ in first.warnings], again.warnings


# The PSBT above with one more input, paying the policy's own BIP84 account key at
# 0/9: a single-sig input Passport signs. First before the policy input, then after.
SINGLE_SIG_FIRST_PSBT_BASE64 = (
    'cHNidP8BAKYCAAAAAgwO1lgCo15abm/HOBX5GaOknTW2a0iOmRlp2Gz5QrdIAAAAAAD+////ERERERERERERERERERERERER'
    'EREREREREREREREREREAAAAAAP7///8CQJwAAAAAAAAWABT5Uo4HRjEJf8kgU5Scfim/vqmbG3jmAAAAAAAAIgAgFA3HSpT6'
    'IuuSPxzCS0HT8kNc/GAdrEcnBATgBfZuI0cAAAAAAAEBH1DDAAAAAAAAFgAUDXWCAWIGWf7w7SzVJl7PzIQ9qnAiBgKObsVp'
    'yPkMIV6elI07Tu3T7QmY2u6h0j7k6taUQplHIhhLpDYDVAAAgAAAAIAAAACAAAAAAAkAAAAAAQEroIYBAAAAAAAiACC9b0BD'
    'VHSqLpXitSWcxkEmpI1X+hHb/gtPaDhM5BjxuwEFSyECBOFvs4LWAPYMhwVaB9EE8A3ib+HCGo4lDdM1rkRxKUasc2QhA0n3'
    'MFtvi0asUed8JEMrKNFeemZnJhDdQbvcNCVIMY55rVqyaCIGAgThb7OC1gD2DIcFWgfRBPAN4m/hwhqOJQ3TNa5EcSlGGEuk'
    'NgNUAACAAAAAgAAAAIAAAAAABQAAACIGA0n3MFtvi0asUed8JEMrKNFeemZnJhDdQbvcNCVIMY55GI38mzRUAACAAAAAgAAA'
    'AIAAAAAABQAAAAAAAQFLIQKVjsTPKHfg8d0fYqBv1YvyHm73e3DAs/8dcYsc4YGY+qxzZCED1ZRYn3u5C/p73g/GnWytS6vw'
    'zMC6A5cfxhU9JI/Kpf6tWrJoIgIClY7Ezyh34PHdH2Kgb9WL8h5u93twwLP/HXGLHOGBmPoYS6Q2A1QAAIAAAACAAAAAgAEA'
    'AAAGAAAAIgID1ZRYn3u5C/p73g/GnWytS6vwzMC6A5cfxhU9JI/Kpf4YjfybNFQAAIAAAACAAAAAgAEAAAAGAAAAAA=='
)
SINGLE_SIG_LAST_PSBT_BASE64 = (
    'cHNidP8BAKYCAAAAAhERERERERERERERERERERERERERERERERERERERERERAAAAAAD+////DA7WWAKjXlpub8c4FfkZo6Sd'
    'NbZrSI6ZGWnYbPlCt0gAAAAAAP7///8CQJwAAAAAAAAWABT5Uo4HRjEJf8kgU5Scfim/vqmbG3jmAAAAAAAAIgAgFA3HSpT6'
    'IuuSPxzCS0HT8kNc/GAdrEcnBATgBfZuI0cAAAAAAAEBK6CGAQAAAAAAIgAgvW9AQ1R0qi6V4rUlnMZBJqSNV/oR2/4LT2g4'
    'TOQY8bsBBUshAgThb7OC1gD2DIcFWgfRBPAN4m/hwhqOJQ3TNa5EcSlGrHNkIQNJ9zBbb4tGrFHnfCRDKyjRXnpmZyYQ3UG7'
    '3DQlSDGOea1asmgiBgIE4W+zgtYA9gyHBVoH0QTwDeJv4cIajiUN0zWuRHEpRhhLpDYDVAAAgAAAAIAAAACAAAAAAAUAAAAi'
    'BgNJ9zBbb4tGrFHnfCRDKyjRXnpmZyYQ3UG73DQlSDGOeRiN/Js0VAAAgAAAAIAAAACAAAAAAAUAAAAAAQEfUMMAAAAAAAAW'
    'ABQNdYIBYgZZ/vDtLNUmXs/MhD2qcCIGAo5uxWnI+QwhXp6UjTtO7dPtCZja7qHSPuTq1pRCmUciGEukNgNUAACAAAAAgAAA'
    'AIAAAAAACQAAAAAAAQFLIQKVjsTPKHfg8d0fYqBv1YvyHm73e3DAs/8dcYsc4YGY+qxzZCED1ZRYn3u5C/p73g/GnWytS6vw'
    'zMC6A5cfxhU9JI/Kpf6tWrJoIgIClY7Ezyh34PHdH2Kgb9WL8h5u93twwLP/HXGLHOGBmPoYS6Q2A1QAAIAAAACAAAAAgAEA'
    'AAAGAAAAIgID1ZRYn3u5C/p73g/GnWytS6vwzMC6A5cfxhU9JI/Kpf4YjfybNFQAAIAAAACAAAAAgAEAAAAGAAAAAA=='
)


async def run_single_sig_beside_policy_test():
    # A policy's review shows only the policy's inputs, so another input of ours is
    # refused, wherever it is (SFT-8813).
    policy = MiniscriptPolicy(
        'Recovery', 'BTC',
        'wsh(or_d(pk(@0/**),and_v(v:pk(@1/**),older(10))))',
        (OWNED_KEY, FOREIGN_KEY), (0,))
    common.settings.set('chain', 'BTC')
    common.settings.set('xfp', 53912651)
    common.settings.set('wallet_policies', [registered(policy)])
    history.verify_amount = lambda *args: None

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


LIANA_DESCRIPTOR = (
    "wsh(or_i(and_v(v:thresh(2,pkh([9f141cf0/48'/1'/0'/2']tpubDFnReAwXvYd6RA46X55HuFpmvZsLanD"
    "rwHAUsdYEGEpNGTRnCdbDRXJGLTwDeqKURCPZUDgdkuuu9dYkuBNQHmSNBUu7V2CdLKwpJjx2JuC/<2;3>/*),a:pkh([daba2d5"
    "f/48'/1'/0'/2']tpubDDwKEc4i4k8rBgVLGxytHrP13VVYucUGmL2cadux7AfMwMnRHKcw1YZKt9SMB4fWut7ZAiZqPefzm3BBC"
    "NXLZMxDrWJ4Q6VA1AFB6b8GzbT/<2;3>/*),a:pkh([141cfdf4/48'/1'/0'/2']tpubDEnYysximqdZkZnW5W9gYc7N3sxizKy"
    "qfdJfZ2qRfwNvSv6E11yDgyLTAnWQqDmVJ7oQ3h3ui59RQm1qmGxMm4jinq5wvSzyueKgrLJj5Cy/<0;1>/*)),older(52596))"
    ",and_v(v:pk([9f141cf0/48'/1'/0'/2']tpubDFnReAwXvYd6RA46X55HuFpmvZsLanDrwHAUsdYEGEpNGTRnCdbDRXJGLTwDe"
    "qKURCPZUDgdkuuu9dYkuBNQHmSNBUu7V2CdLKwpJjx2JuC/<0;1>/*),pk([daba2d5f/48'/1'/0'/2']tpubDDwKEc4i4k8rBg"
    "VLGxytHrP13VVYucUGmL2cadux7AfMwMnRHKcw1YZKt9SMB4fWut7ZAiZqPefzm3BBCNXLZMxDrWJ4Q6VA1AFB6b8GzbT/<0;1>/"
    "*))))#u768v50p"
)

LIANA_PSBT_BASE64 = (
    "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"
    "AAAAAQAAAAA="
)


async def run_liana_multipath_change_test():
    policy = MiniscriptPolicy.from_multipath_descriptor(
        'Liana Multisig', 'TBTC', LIANA_DESCRIPTOR, (0,))
    my_xfp = int.from_bytes(unhexlify('9f141cf0'), 'little')
    common.settings.set('chain', 'TBTC')
    common.settings.set('xfp', my_xfp)
    common.settings.set('wallet_policies', [registered(policy)])

    parsed = psbtObject.read_psbt(BytesIO(a2b_base64(LIANA_PSBT_BASE64)))
    await parsed.validate()
    parsed.consider_inputs()
    parsed.consider_keys()
    parsed.consider_outputs()

    assert parsed.active_policy.policy_id == policy.policy_id
    assert parsed.calculate_fee() == 3220
    assert not parsed.outputs[0].is_change
    assert parsed.outputs[1].is_change
    assert parsed.outputs[1].policy_branch == 1
    assert parsed.outputs[1].policy_address_index == 1
    assert not any(title == 'Suspicious Change Outputs'
                   for title, _ in parsed.warnings)


# Liana's recovery template, as Liana writes it: or_d with Passport's key at
# <0;1> in the primary path and at <2;3> in the recovery path. The keys come from
# fixed testnet seeds; only the owned account's private key is kept here.
LIANA_RECOVERY_DESCRIPTOR = (
    "wsh(or_d(multi(2,[71348c8a/48'/1'/0'/2']tpubDETqQA3MT5x9re3TS6pqNojJ1oKSJJnTZBkkBip2tayerCPF3Jtv"
    "nuBzrTWRTXsTs3dWcYwKi8BNwu6WPXNqsQFvpXpLT82eQD6dKiZrZ95/<0;1>/*,[0ebce71a/48'/1'/0'/2']tpubDFctN"
    "o6HmnmRWwqT8RENV3dxMKBv9TsENuaLaHzdWJsMzkaEk1q9GcDMbaeN8XwBRv3YT82igkaoWUsvtEMNWngJhVLT3HTDBgKJ6"
    "rjmpPx/<0;1>/*,[08adc525/48'/1'/0'/2']tpubDEBbc4DHf8iYsD7sDEbhPE6pnde322fTTYcNUMrFz49cRSk9QA8WiC"
    "dzZSBVW5pqMHrSR4yxhXm6E5xCBqyqo93T3Z67JkbeL3bPxsebx8r/<0;1>/*),and_v(v:thresh(1,pkh([71348c8a/48"
    "'/1'/0'/2']tpubDETqQA3MT5x9re3TS6pqNojJ1oKSJJnTZBkkBip2tayerCPF3JtvnuBzrTWRTXsTs3dWcYwKi8BNwu6WP"
    "XNqsQFvpXpLT82eQD6dKiZrZ95/<2;3>/*),a:pkh([0ebce71a/48'/1'/0'/2']tpubDFctNo6HmnmRWwqT8RENV3dxMKB"
    "v9TsENuaLaHzdWJsMzkaEk1q9GcDMbaeN8XwBRv3YT82igkaoWUsvtEMNWngJhVLT3HTDBgKJ6rjmpPx/<2;3>/*),a:pkh("
    "[08adc525/48'/1'/0'/2']tpubDEBbc4DHf8iYsD7sDEbhPE6pnde322fTTYcNUMrFz49cRSk9QA8WiCdzZSBVW5pqMHrSR"
    "4yxhXm6E5xCBqyqo93T3Z67JkbeL3bPxsebx8r/<2;3>/*)),older(52596))))#jfemkwrw"
)
LIANA_RECOVERY_XFP = unhexlify('71348c8a')
LIANA_RECOVERY_CHAIN_CODE = unhexlify(
    '6346be07ac18b92e369606863fc78e577e47d057671016300a2fe2dde98e5021')
LIANA_RECOVERY_PRIVATE_KEY = unhexlify(
    'c787c32832b204bbd7f58d2cc40fbbd30f3a2bda23bdb6389961369b090778d6')
LIANA_RECOVERY_OWNED = (
    unhexlify('035aa2433f4762119aadc6d90c62dfe7a6fe57a8da26bbaf671dd876e75e4e3bfd'),
    unhexlify('02f1c83ad021ac5a7f03d9f1831cdf2f4a363020d3ff237f577fbff7c872017703'),
)
# Each owned key's signature, from an independent signer (embit, RFC 6979).
LIANA_RECOVERY_SIGNATURES = {
    LIANA_RECOVERY_OWNED[0]: unhexlify(
        '3044022029cd165ca6c2d2b0a9d1c85b9b5436bafdb5150e31aaf4bf3600cbf5874d2776'
        '02203a8a61693ea8ec831d4832a6b675ddbdd042e01851b538350df6e395802b124501'),
    LIANA_RECOVERY_OWNED[1]: unhexlify(
        '304402200811493c1e338ce130c02b7a914ab84328f65551cb0632138f8b5bbe0a282483'
        '02200af4f005c3a537ee72160f91a9c877111278951a37a2d1067629626806c9ad4001'),
}
LIANA_RECOVERY_PSBT_BASE64 = (
    'cHNidP8BAFICAAAAAeYbXrl7IwY7K/hpNDb0aMfH9q1FkoaRF2SM16TBmp67AAAAAAD9////AZBfAQAAAAAAFgAUMdUtVSK/'
    'Qi3zGOGTOijVdQbUum4AAAAAAAEBK6CGAQAAAAAAIgAgf9Crpih46ZhsKXZhmdrORtGc9llBKTnrG9x1zUv1+t4BBcRSIQNa'
    'okM/R2IRmq3G2Qxi3+em/leo2ia7r2cd2HbnXk47/SEDM/LQBW+1UteF9hslo0QmJWnuJbFTgS3/BpPK1VRja7chA98R+AP3'
    'PDDS5txocMgmLDp0Y03T4z0f8QN/4DxePoqMU65zZHapFKtcFrpYl0j8o26YaOBMlrf6/9BdiKxrdqkUy0trvIvOLWU8BnmT'
    'zqAZK1wQG5CIrGyTa3apFKTuXvZKa3jPCiHevXQWqKxKCezfiKxsk1GIA3TNALJoIgYDWqJDP0diEZqtxtkMYt/npv5XqNom'
    'u69nHdh2515OO/0ccTSMijAAAIABAACAAAAAgAIAAIAAAAAAAAAAACIGAvHIOtAhrFp/A9nxgxzfL0o2MCDT/yN/V3+/98hy'
    'AXcDHHE0jIowAACAAQAAgAAAAIACAACAAgAAAAAAAAAiBgMz8tAFb7VS14X2GyWjRCYlae4lsVOBLf8Gk8rVVGNrtxwOvOca'
    'MAAAgAEAAIAAAACAAgAAgAAAAAAAAAAAIgYCjQkvY2Dm781kEdA9EE7DSl+oTZ62sGl/ZSDg+bNusfscDrznGjAAAIABAACA'
    'AAAAgAIAAIACAAAAAAAAACIGA98R+AP3PDDS5txocMgmLDp0Y03T4z0f8QN/4DxePoqMHAitxSUwAACAAQAAgAAAAIACAACA'
    'AAAAAAAAAAAiBgNeA6HoWT49RLqYQOzAKFMi1jSrw8NQR/OPSY3xqL1yGhwIrcUlMAAAgAEAAIAAAACAAgAAgAIAAAAAAAAA'
    'AAA='
)


class LianaRecoverySecrets:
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
                            chain_code=LIANA_RECOVERY_CHAIN_CODE,
                            private_key=LIANA_RECOVERY_PRIVATE_KEY,
                            curve_name='secp256k1')
        for index in numeric_path[4:]:
            node.derive(index)
        return node


class NoValueCache:
    @staticmethod
    def record_amounts(entries):
        pass


async def run_liana_recovery_signing_test():
    # Registering takes Passport's key once per spending path, and signing makes the
    # signature for each of its derivations in the input.
    policy = MiniscriptPolicy.from_multipath_descriptor(
        'Liana Recovery', 'TBTC', LIANA_RECOVERY_DESCRIPTOR, (0,))
    common.settings.set('chain', 'TBTC')
    common.settings.set('xfp', int.from_bytes(LIANA_RECOVERY_XFP, 'little'))
    common.settings.set('wallet_policies', [registered(policy)])
    history.verify_amount = lambda *args: None

    results = []

    async def done(error_msg, error_code):
        results.append((error_msg, error_code))

    original_cache = history.OutptValueCache
    stash.SensitiveValues = LianaRecoverySecrets
    history.OutptValueCache = NoValueCache
    try:
        parsed = psbtObject.read_psbt(BytesIO(a2b_base64(LIANA_RECOVERY_PSBT_BASE64)))
        await parsed.validate()
        parsed.consider_inputs()
        parsed.consider_keys()
        parsed.consider_outputs()
        assert parsed.active_policy.policy_id == policy.policy_id
        assert parsed.inputs[0].required_key == set(LIANA_RECOVERY_OWNED)
        await sign_psbt_task(done, parsed)
    finally:
        stash.SensitiveValues = FixturePublicValues
        history.OutptValueCache = original_cache
    assert results == [(None, None)], results

    assert parsed.inputs[0].added_sigs == LIANA_RECOVERY_SIGNATURES


async def run_other_policies_test():
    # Checking a PSBT loads every registered policy, but the review and signing must not
    # hold more than the one it spends from: with six registered, Passport ran out of
    # memory drawing the review, and restarted.
    script = LIANA_RECOVERY_DESCRIPTOR.split('#')[0]
    records = [registered(MiniscriptPolicy.from_multipath_descriptor(
        'Liana Recovery', 'TBTC', LIANA_RECOVERY_DESCRIPTOR, (0,)))]
    for index in range(1, 6):
        records.append(registered(MiniscriptPolicy.from_multipath_descriptor(
            'Other #%d' % index, 'TBTC', script.replace('older(52596)', 'older(%d)' % index), (0,), False)))
    common.settings.set('chain', 'TBTC')
    common.settings.set('xfp', int.from_bytes(LIANA_RECOVERY_XFP, 'little'))
    history.verify_amount = lambda *args: None

    results = []

    async def validated(psbt, error_msg, error_code):
        results.append((error_msg, error_code))

    async def signed(error_msg, error_code):
        results.append((error_msg, error_code))

    original_cache = history.OutptValueCache
    stash.SensitiveValues = LianaRecoverySecrets
    history.OutptValueCache = NoValueCache
    try:
        # The first round also loads the modules it uses, so it isn't compared.
        held = []
        for count in (1, 1, len(records)):
            common.settings.set('wallet_policies', records[:count])
            parsed = psbtObject.read_psbt(BytesIO(a2b_base64(LIANA_RECOVERY_PSBT_BASE64)))
            await parsed.validate()
            gc.collect()
            free = gc.mem_free()
            await validate_psbt_task(validated, 0, parsed)
            gc.collect()
            held.append(free - gc.mem_free())
            assert parsed.active_policy.name == 'Liana Recovery'
        assert held[2] - held[1] < 1000, held

        await sign_psbt_task(signed, parsed)
    finally:
        stash.SensitiveValues = FixturePublicValues
        history.OutptValueCache = original_cache
    assert results == [(None, None)] * 4, results
    assert parsed.inputs[0].added_sigs == LIANA_RECOVERY_SIGNATURES


async def run_all():
    await run_test()
    await run_already_signed_test()
    await run_single_sig_beside_policy_test()
    await run_liana_multipath_change_test()
    await run_liana_recovery_signing_test()
    await run_other_policies_test()


original_sensitive_values = stash.SensitiveValues
original_blank_object = stash.blank_object
stash.SensitiveValues = FixturePublicValues
stash.blank_object = blank_watch_only
try:
    uasyncio.run(run_all())
finally:
    stash.SensitiveValues = original_sensitive_values
    stash.blank_object = original_blank_object
