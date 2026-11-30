# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

import hashlib
import os
import sys

import pytest


MODULES = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
if MODULES not in sys.path:
    sys.path.insert(0, MODULES)

from miniscript import (Parser, _count_non_push_ops, analyze,  # noqa: E402
                        compile_miniscript, satisfiable, validate)
from policy_errors import (PolicyParseError, PolicyResourceError,  # noqa: E402
                           PolicyTypeError, UnsupportedPolicyError)


KEYS = tuple(bytes.fromhex(key) for key in (
    '031b84c5567b126440995d3ed5aaba0565d71e1834604819ff9c17f5e9d5dd078f',
    '024d4b6cd1361032ca9bd2aeb9d900aa4d45d9ead80ac9423374c451a7254d0766',
    '02531fe6068134503d2723133227c867ac8fa6c83c537e9a44c3c5bdbdcb1fe337',
    '03462779ad4aad39514614751a71085f2f10e1c7a593e4e030efb5b8721ce55b0b',
))


def resolve(index, branch, address_index):
    assert branch in (0, 1)
    assert address_index == 0
    return KEYS[index]


GOLDEN_SCRIPTS = (
    (
        'multi(2,@0/**,@1/**,@2/**,@3/**)',
        '5221031b84c5567b126440995d3ed5aaba0565d71e1834604819ff9c17f5e9d5dd078f'
        '21024d4b6cd1361032ca9bd2aeb9d900aa4d45d9ead80ac9423374c451a7254d0766'
        '2102531fe6068134503d2723133227c867ac8fa6c83c537e9a44c3c5bdbdcb1fe337'
        '2103462779ad4aad39514614751a71085f2f10e1c7a593e4e030efb5b8721ce55b0b54ae',
    ),
    (
        'or_d(pk(@0/**),and_v(v:multi(2,@1/**,@2/**,@3/**),older(65535)))',
        '21031b84c5567b126440995d3ed5aaba0565d71e1834604819ff9c17f5e9d5dd078fac736452'
        '21024d4b6cd1361032ca9bd2aeb9d900aa4d45d9ead80ac9423374c451a7254d0766'
        '2102531fe6068134503d2723133227c867ac8fa6c83c537e9a44c3c5bdbdcb1fe337'
        '2103462779ad4aad39514614751a71085f2f10e1c7a593e4e030efb5b8721ce55b0b53af'
        '03ffff00b268',
    ),
    (
        'thresh(2,pk(@0/**),s:pk(@1/**),sln:older(12960))',
        '21031b84c5567b126440995d3ed5aaba0565d71e1834604819ff9c17f5e9d5dd078fac'
        '7c21024d4b6cd1361032ca9bd2aeb9d900aa4d45d9ead80ac9423374c451a7254d0766ac93'
        '7c63006702a032b29268935287',
    ),
)


@pytest.mark.parametrize('expression, expected', GOLDEN_SCRIPTS)
def test_compile_matches_independent_golden_vectors(expression, expected):
    node = Parser(expression).parse()
    info = validate(node)
    assert info.basic == 'B'
    assert info.s
    assert compile_miniscript(node, resolve, 0, 0).hex() == expected


def test_explicit_receive_change_branches_are_passed_to_resolver():
    calls = []

    def tracking_resolver(index, branch, address_index):
        calls.append((index, branch, address_index))
        return KEYS[index]

    node = Parser('multi(2,@0/<4;9>/*,@1/<5;8>/*)').parse()
    compile_miniscript(node, tracking_resolver, 1, 7)
    assert calls == [(0, 9, 7), (1, 8, 7)]


@pytest.mark.parametrize('expression', (
    '',
    'pk(@0/**)garbage',
    'pk(@0/0/*)',
    'pk(@0/<0;0>/*)',
    'pk(@00/**)',
    'unknown(@0/**)',
    'older(0)',
    'older(2147483648)',
    'multi(0,@0/**)',
    'multi(2,@0/**)',
))
def test_malformed_or_invalid_policies_fail(expression):
    with pytest.raises((PolicyParseError, PolicyTypeError, PolicyResourceError)):
        node = Parser(expression).parse()
        validate(node)


# Well-typed and signed, but no witness satisfies them.
UNSATISFIABLE = (
    'and_v(v:0,pk(@0/**))',
    'and_v(v:pk(@0/**),0)',
    'andor(0,pk(@0/**),0)',
    'and_n(pk(@0/**),0)',
    'thresh(2,0,s:pk(@0/**))',
    'or_i(and_v(v:pk(@0/**),0),and_v(v:pk(@1/**),0))',
)


@pytest.mark.parametrize('expression', UNSATISFIABLE)
def test_unsatisfiable_policies_are_found(expression):
    node = Parser(expression).parse()
    validate(node)
    assert not satisfiable(node)


@pytest.mark.parametrize('expression', tuple(item[0] for item in GOLDEN_SCRIPTS) + (
    # One way to spend is enough, even beside a branch that can't be satisfied.
    'or_d(pk(@0/**),and_v(v:pk(@1/**),0))',
    'andor(pk(@0/**),0,pk(@1/**))',
    'thresh(1,0,s:pk(@0/**))',
    'or_i(0,pk(@0/**))',
))
def test_satisfiable_policies_are_found(expression):
    node = Parser(expression).parse()
    validate(node)
    assert satisfiable(node)


def test_wrappers_split_across_colons_can_be_refused():
    for expression in ('t:v:pk(@0/**)', 'and_v(v:pk(@0/**),s:l:n:older(10))'):
        with pytest.raises(PolicyParseError, match='single colon'):
            Parser(expression, single_colon=True).parse()
        # Policies registered before the check still parse.
        Parser(expression).parse()
    for expression in ('tv:pk(@0/**)', 'and_v(v:pk(@0/**),sln:older(10))'):
        Parser(expression, single_colon=True).parse()
    split = compile_miniscript(Parser('t:v:pk(@0/**)').parse(), resolve, 0, 0)
    assert split == compile_miniscript(Parser('tv:pk(@0/**)').parse(), resolve, 0, 0)


def test_hashlocks_are_valid_syntax_but_not_in_phase_a_profile():
    node = Parser('and_v(v:pk(@0/**),sha256(' + '11' * 32 + '))').parse()
    with pytest.raises(UnsupportedPolicyError, match='Hashlock'):
        validate(node)


def test_overlapping_derivation_branches_are_rejected():
    node = Parser('multi(1,@0/<0;1>/*,@0/<1;2>/*)').parse()
    with pytest.raises(PolicyTypeError, match='overlap'):
        validate(node)


def test_disjoint_derivation_branches_for_same_xpub_are_allowed():
    node = Parser('multi(1,@0/<0;1>/*,@0/<2;3>/*)').parse()
    assert analyze(node).basic == 'B'
    validate(node)


def test_duplicate_key_expression_is_rejected():
    node = Parser('multi(1,@0/**,@0/**)').parse()
    with pytest.raises(PolicyTypeError, match='repeated'):
        validate(node)


def test_parser_depth_and_size_are_bounded():
    with pytest.raises(PolicyResourceError):
        Parser('v:' * 18 + 'pk(@0/**)').parse()
    with pytest.raises(PolicyResourceError):
        Parser('pk(@0/**)' + 'x' * 513).parse()


def test_key_resolver_must_return_compressed_p2wsh_key():
    node = Parser('pk(@0/**)').parse()
    with pytest.raises(PolicyTypeError, match='invalid public key'):
        compile_miniscript(node, lambda *_: bytes(32), 0, 0)


def test_opcode_counter_ignores_pushed_bytes():
    script = bytes([33]) + KEYS[0] + bytes([0xac, 2, 0xac, 0xac, 0x69])
    assert _count_non_push_ops(script) == 2


@pytest.mark.parametrize('wrappers, key_count, verify, allowed', (
    (49, 1, False, True),
    (50, 1, False, False),
    (49, 4, False, True),  # 196 static wrapper ops + CHECKMULTISIG + 4 = 201.
    (49, 5, False, False),
    (49, 4, True, True),
    (49, 5, True, False),
))
def test_multisig_opcode_budget_boundary(wrappers, key_count, verify, allowed):
    keys = ','.join('@0/<{};{}>/*'.format(2 * i, 2 * i + 1)
                    for i in range(key_count))
    expression = 'j' * wrappers + ('tv' if verify else '') + ':multi(1,{})'.format(keys)
    node = Parser(expression).parse()
    if allowed:
        script = compile_miniscript(node, lambda *_: KEYS[0], 0, 0)
        assert _count_non_push_ops(script) + key_count <= 201
    else:
        with pytest.raises(PolicyResourceError, match='201 opcodes'):
            compile_miniscript(node, lambda *_: KEYS[0], 0, 0)


def test_opcode_budget_counts_only_one_if_branch_multisig_charge():
    # All 197 static operations count, but at most four keys are charged.
    expression = ('or_i(' + 'j' * 48 + ':multi(1,@0/**),'
                  'multi(1,@1/**,@1/<2;3>/*,@1/<4;5>/*,@1/<6;7>/*))')
    script = compile_miniscript(Parser(expression).parse(), lambda *_: KEYS[0], 0, 0)
    assert _count_non_push_ops(script) == 197


def test_opcode_budget_includes_dissatisfied_multisig_checks(monkeypatch):
    import miniscript
    # or_b executes both multisigs, even though only one needs to succeed.
    expression = 'or_b(multi(1,@0/**),a:multi(1,@1/**,@2/**,@3/**))'
    monkeypatch.setattr(miniscript, 'MAX_P2WSH_OPS', 8)
    with pytest.raises(PolicyResourceError, match='8 opcodes'):
        compile_miniscript(Parser(expression).parse(), resolve, 0, 0)
    monkeypatch.setattr(miniscript, 'MAX_P2WSH_OPS', 9)
    assert compile_miniscript(Parser(expression).parse(), resolve, 0, 0)


# Independently cross-checked against Bitcoin Core's Miniscript implementation
# and embit.  Hashes keep the additional wrapper/fragment vectors compact.
CROSS_IMPLEMENTATION_VECTORS = (
    ('pkh(@0/**)', 25, '6f1b349d7fed5240ad719948529e8b06abf038438f9b523820489375af513a3f'),
    ('and_v(v:pk(@0/**),pk(@1/**))', 70,
     'b0eaafe0b01383e92f7b3c9643d4da835943440b897bcb44fbbbd4b0b957b69a'),
    ('or_i(pk(@0/**),pk(@1/**))', 73,
     '24b1fdb679c11186fc70cd17d82bd5e8fae3148dce7614379c793f0f5a5badd9'),
    ('andor(pk(@0/**),pk(@1/**),pk(@2/**))', 108,
     '103d50da989a23cb5282db73c209ea067338c4bd7fe7e5a6d1e821d5bfaa161d'),
    ('and_b(pk(@0/**),a:pk(@1/**))', 73,
     '09f13aaaf994c1d804f2b54d046533f4d41b4f74bf1c460c8d0f21662785b7e1'),
    ('or_b(pk(@0/**),a:pk(@1/**))', 73,
     '8b8918ece3065e4c19b2a12f1d259d49db8dfdfd6c5a06eb5b7a640fc3da5283'),
    ('t:or_c(pk(@0/**),v:pk(@1/**))', 73,
     '5605ce9b362bd078da557895e086f51a703dca71e6ef2b5d5ef950d613e3e31e'),
    ('thresh(2,pk(@0/**),s:pk(@1/**),a:pk(@2/**))', 112,
     '373f8dbe10414589afcd76526cd8b754035d6ee038b38d5d5691545801b0b45e'),
    ('j:and_v(v:pk(@0/**),older(2016))', 43,
     '13f2f90e699ab9798a7833197c266b15c8eacf333ea73aa14937d9651ab62140'),
    ('c:and_v(v:older(16),pk_k(@0/**))', 38,
     '4fb1e1b5ea866245f6ffd23721d8d39540fc942b86a416c2e65c3b1dc9902570'),
    ('c:or_i(pk_k(@0/**),pk_k(@1/**))', 72,
     '061a8d8a21ac89746425b8ec00fd6bac5f79641ac12155288e32a7a1fa17c797'),
)


@pytest.mark.parametrize('expression, expected_length, expected_hash',
                         CROSS_IMPLEMENTATION_VECTORS)
def test_compile_matches_cross_implementation_vectors(
        expression, expected_length, expected_hash):
    script = compile_miniscript(Parser(expression).parse(), resolve, 0, 0)
    assert len(script) == expected_length
    assert hashlib.sha256(script).hexdigest() == expected_hash


TAPSCRIPT_KEYS = tuple(key[1:] for key in KEYS)


def resolve_xonly(index, branch, address_index):
    assert branch in (0, 1)
    assert address_index == 0
    return TAPSCRIPT_KEYS[index]


# Tapscript leaves, cross-checked against embit's Miniscript compiler with the same
# x-only keys.
TAPSCRIPT_VECTORS = (
    ('multi_a(2,@0/**,@1/**,@2/**)', 104,
     '394430bbaa617ab4482180f9bba79e0c27083147f0f5bcb4065b72bca0eaf6e7'),
    ('and_v(v:pk(@0/**),older(144))', 38,
     'eeb97e181ced6d821e8a0fc8fe8c05ba03417dd415e5fbaffd556b40fc36f1dd'),
    ('or_d(pk(@0/**),and_v(v:multi_a(2,@1/**,@2/**,@3/**),older(65535)))', 146,
     'f4aa3467ce700d8dfc810121019a796186ac12f404856d907c074efd75cbef68'),
    ('and_v(v:multi_a(2,@0/**,@1/**,@2/**),older(52596))', 109,
     'a98ab8a971308b29df7db77201b2a71b1776ebc2bc05678d009404aac34ae228'),
    ('thresh(2,pk(@0/**),s:pk(@1/**),sln:older(12960))', 83,
     '75af02ffb35d30737695a674b240fdf195b2fdcbfdd48fcfe897a55bc5f8816b'),
    ('and_v(v:thresh(1,pk(@0/**),s:pk(@1/**),s:pk(@2/**)),older(4032))', 112,
     '0a35173d86ce4770b58b7e0e21bd5cf3e6502514c22ce8aba25238528b7d1507'),
)


@pytest.mark.parametrize('expression, expected_length, expected_hash', TAPSCRIPT_VECTORS)
def test_tapscript_compile_matches_embit(expression, expected_length, expected_hash):
    node = Parser(expression).parse()
    assert validate(node, 'tr').basic == 'B'
    script = compile_miniscript(node, resolve_xonly, 0, 0, context='tr')
    assert len(script) == expected_length
    assert hashlib.sha256(script).hexdigest() == expected_hash


@pytest.mark.parametrize('expression, context', [
    ('multi(1,@0/**)', 'tr'),
    ('pkh(@0/**)', 'tr'),
    ('multi_a(1,@0/**)', 'wsh'),
])
def test_fragments_stay_in_their_context(expression, context):
    with pytest.raises(PolicyTypeError):
        validate(Parser(expression).parse(), context)


def test_tapscript_needs_x_only_keys():
    with pytest.raises(PolicyTypeError, match='invalid public key'):
        compile_miniscript(Parser('pk(@0/**)').parse(), resolve, 0, 0, context='tr')


def test_d_wrapper_is_unit_only_in_tapscript():
    # Tapscript makes a minimal IF argument consensus.
    node = Parser('d:v:older(144)').parse()
    assert analyze(node, 'tr').u
    assert not analyze(node, 'wsh').u


def test_tapscript_has_no_opcode_limit(monkeypatch):
    import miniscript
    monkeypatch.setattr(miniscript, 'MAX_P2WSH_OPS', 1)
    assert compile_miniscript(Parser('multi_a(2,@0/**,@1/**,@2/**)').parse(),
                              resolve_xonly, 0, 0, context='tr')
