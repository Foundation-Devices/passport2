# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later

import ast
from pathlib import Path

import pytest


MODULES = Path(__file__).resolve().parents[2]


def load_recolor():
    # utils.py imports device modules, so only recolor() is loaded.
    tree = ast.parse((MODULES / 'utils.py').read_text())
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'recolor')
    namespace = {}
    exec(compile(ast.Module(body=[function], type_ignores=[]), 'utils.py', 'exec'), namespace)
    return namespace['recolor']


recolor = load_recolor()


def decode(line):
    """One line of LVGL colour markup as (character, colour) pairs, the colour None
    outside commands, read the way lv_draw_label() reads it."""
    pairs, colour, i = [], None, 0
    while i < len(line):
        if line.startswith('##', i):
            pairs.append(('#', colour))
            i += 2
        elif line[i] == '#' and colour is None:
            end = line.index(' ', i)
            colour, i = line[i + 1:end], end + 1
        elif line[i] == '#':
            colour, i = None, i + 1
        else:
            pairs.append((line[i], colour))
            i += 1
    return pairs


@pytest.mark.parametrize('text', ['Vault ##2', '##1', 'abc##', 'a####b', 'Register Vault ##2?',
                                  'two  spaces', 'first line\nsecond ##line'])
def test_recolor_draws_every_character_in_the_colour_hashes_included(text):
    lines = recolor(0x00bdcd, text).split('\n')
    plain = text.replace('##', '#').split('\n')
    assert len(lines) == len(plain)
    for line, expected in zip(lines, plain):
        pairs = decode(line)
        assert ''.join(char for char, _ in pairs) == expected
        assert all(colour == '00bdcd' for char, colour in pairs if char != ' ')


def test_recolor_gives_each_word_its_own_command():
    assert recolor(0x00bdcd, 'Vault ##2') == '#00bdcd Vault# #00bdcd ##2#'
    assert recolor(0xff0000, 'a  b\nc') == '#ff0000 a#  #ff0000 b#\n#ff0000 c#'
    assert recolor(0xbd, 'x') == '#0000bd x#'
