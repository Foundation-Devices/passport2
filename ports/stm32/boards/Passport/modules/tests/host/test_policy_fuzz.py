# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Seeded fuzzing of the wallet policy parsers. Templates and descriptors come from a
# coordinator, so any input has to end in a policy or a WalletPolicyError: never
# another exception, which on the device would be a crash rather than a refusal.

import builtins
import os
import random
import sys
import types

import pytest

MODULES = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
if MODULES not in sys.path:
    sys.path.insert(0, MODULES)

if not hasattr(builtins, 'const'):
    builtins.const = lambda value: value
sys.modules.setdefault('public_constants', types.SimpleNamespace(
    AF_P2SH=8, AF_P2WSH=14, AF_P2WSH_P2SH=26))

from descriptor import append_checksum  # noqa: E402
from policy_errors import WalletPolicyError  # noqa: E402
from wallet_policy import (MiniscriptPolicy, descriptor_to_policy_template,  # noqa: E402
                           format_policy_descriptor)
from test_wallet_policy import KEY_INFO, XPUB  # noqa: E402

KEYS = (KEY_INFO,) + tuple(KEY_INFO.replace(XPUB[-1], str(n)) for n in range(1, 4))

TEMPLATES = (
    'wsh(or_d(multi(2,@0/<0;1>/*,@1/<0;1>/*,@2/<0;1>/*),and_v(v:thresh(1,pkh(@0/<2;3>/*),'
    'a:pkh(@1/<2;3>/*),a:pkh(@2/<2;3>/*)),older(52596))))',
    'wsh(andor(pk(@0/<0;1>/*),older(144),pk(@0/<2;3>/*)))',
    'tr(@0/<0;1>/*,and_v(v:pk(@1/<0;1>/*),older(52596)))',
    'tr(@0/<0;1>/*,{multi_a(2,@1/<0;1>/*,@2/<0;1>/*),and_v(v:pk(@1/<2;3>/*),older(52596))})',
    'tr(@0/<0;1>/*,{{pk(@1/<0;1>/*),pk(@2/<0;1>/*)},{and_v(v:pk(@3/<0;1>/*),older(10)),'
    'and_v(v:multi_a(1,@1/<2;3>/*,@2/<2;3>/*),after(840000))}})',
)
ALPHABET = '(){},:@/<;>*0123456789abcdefghijklmnopqrstuvwxyz_\''


def mutate(text, rng):
    for _ in range(rng.randint(1, 4)):
        position = rng.randrange(len(text) + 1)
        choice = rng.randrange(5)
        if choice == 0 and text:
            text = text[:position] + text[position + 1:]
        elif choice == 1:
            text = text[:position] + rng.choice(ALPHABET) + text[position:]
        elif choice == 2 and text:
            # Repeat a slice: nesting and lists grow.
            end = min(len(text), position + rng.randint(1, 24))
            text = text[:end] + text[position:end] + text[end:]
        elif choice == 3 and len(text) > 1:
            other = rng.randrange(len(text))
            chars = list(text)
            low, high = sorted((position % len(text), other))
            chars[low], chars[high] = chars[high], chars[low]
            text = ''.join(chars)
        else:
            text = text[:position]
    return text


@pytest.mark.parametrize('seed', range(8))
def test_mutated_templates_are_policies_or_refused(seed):
    rng = random.Random(seed)
    for _ in range(250):
        template = mutate(rng.choice(TEMPLATES), rng)
        for owned in (0, 1):
            try:
                MiniscriptPolicy('Fuzz', 'TBTC', template, KEYS[:4], (owned,))
            except WalletPolicyError:
                pass


@pytest.mark.parametrize('seed', range(4))
def test_mutated_descriptors_convert_or_are_refused(seed):
    from wallet_policy import KeyInfo
    rng = random.Random(1000 + seed)
    keys = tuple(KeyInfo.parse(key) for key in KEYS)
    for _ in range(150):
        descriptor = format_policy_descriptor(rng.choice(TEMPLATES), keys)
        descriptor = mutate(descriptor, rng)
        if rng.randrange(2):
            descriptor = append_checksum(descriptor)
        try:
            template, converted = descriptor_to_policy_template(descriptor, require_checksum=False)
            MiniscriptPolicy('Fuzz', 'TBTC', template, converted, (0,))
        except WalletPolicyError:
            pass


def test_deep_and_wide_inputs_are_refused_without_recursion_errors():
    for text in ('tr(@0/<0;1>/*,' + '{' * 300 + 'pk(@1/<0;1>/*)' + '}' * 300 + ')',
                 'wsh(' + 'and_v(v:' * 200 + 'pk(@0/<0;1>/*)' + ')' * 200 + ')',
                 'tr(@0/<0;1>/*,' + ','.join(['pk(@1/<0;1>/*)'] * 200) + ')'):
        with pytest.raises(WalletPolicyError):
            MiniscriptPolicy('Fuzz', 'TBTC', text, KEYS[:2], (1,))
