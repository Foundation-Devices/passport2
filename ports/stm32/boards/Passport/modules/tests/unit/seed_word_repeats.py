# SPDX-FileCopyrightText: © 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Importing a seed by its words warns when the words repeat too much to have come
# from random entropy. Entropy made of a repeating byte pattern spreads its
# repeats over several words, each used only twice, so counting a single word is
# not enough.

from trezorcrypto import bip39
from utils import insufficient_randomness


def words(entropy):
    return bip39.from_data(entropy).split()


# One word used three times.
assert insufficient_randomness(['abandon'] * 11 + ['about'])
assert insufficient_randomness(['zoo'] * 23 + ['vote'])

# BIP39 test vectors for 7f7f...7f and 8080...80. They are public, so funds sent to them get taken.
assert insufficient_randomness(
    'legal winner thank year wave sausage worth useful legal winner thank yellow'.split())
assert insufficient_randomness(
    'letter advice cage absurd amount doctor acoustic avoid letter advice cage above'.split())

# Every 12-word seed from one repeated byte, and 24-word seeds from a repeated byte pair.
for value in range(256):
    assert insufficient_randomness(words(bytes([value]) * 16)), value
    assert insufficient_randomness(words(bytes([value, 255 - value]) * 16)), value

# The random BIP39 test vectors pass.
for mnemonic in (
        'jelly better achieve collect unaware mountain thought cargo oxygen act hood bridge',
        'afford alter spike radar gate glance object seek swamp infant panel yellow',
        'turtle front uncle idea crush write shrug there lottery flower risk shell',
        'board flee heavy tunnel powder denial science ski answer betray cargo cat',
        'dignity pass list indicate nasty swamp pool script soccer toe leaf photo multiply '
        'desk host tomato cradle drill spread actor shine dismiss champion exotic',
        'clutch control vehicle tonight unusual clog visa ice plunge glimpse recipe series '
        'open hour vintage deposit universe tip job dress radar refuse motion taste',
        'exile ask congress lamp submit jacket era scheme attend cousin alcohol catch course '
        'end lucky hurt sentence oven short ball bird grab wing top',
        'beyond stage sleep clip because twist token leaf atom beauty genius food business '
        'side grid unable middle armed observe pair crouch tonight away coconut'):
    assert not insufficient_randomness(mnemonic.split()), mnemonic

# A random seed can repeat a word or two, so the thresholds sit above that:
# 2 repeats pass in 12 words, 5 in 24.
random_12 = 'jelly better achieve collect unaware mountain thought cargo oxygen act hood bridge'.split()
random_24 = ('dignity pass list indicate nasty swamp pool script soccer toe leaf photo multiply '
             'desk host tomato cradle drill spread actor shine dismiss champion exotic').split()

assert not insufficient_randomness(random_12[:10] + random_12[:2])
assert insufficient_randomness(random_12[:9] + random_12[:3])
assert not insufficient_randomness(random_24[:19] + random_24[:5])
assert insufficient_randomness(random_24[:18] + random_24[:6])

return_value.write(b'OK')
