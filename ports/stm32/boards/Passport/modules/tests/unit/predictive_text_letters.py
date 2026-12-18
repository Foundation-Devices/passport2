# SPDX-FileCopyrightText: 2026 Foundation Devices, Inc. <hello@foundation.xyz>
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Word entry takes letters as well as keypad numbers. Aa1 cycles the input modes as in other text
# fields, a letter mode suggests the words that start with the letters typed, and the mode stays for
# the next word. The first Aa1 of a boot shows a hint. Only a word picked from the list is taken.

import common
import lvgl as lv
from display import Display
from keys import KEY_0, KEY_1, KEY_2, KEY_7, KEY_8, KEY_aA1
from utils import InputMode
import pages.predictive_text_input_page as predictive_page
from pages.predictive_text_input_page import PredictiveTextInputPage, RANDOM_WORD_STRING
from predictive_utils import get_words_matching_prefix, word_to_keypad_numbers


class UI:
    def set_left_micron(self, micron):
        pass

    def set_right_micron(self, micron):
        pass


class Keypad:
    def set_active_page(self, page):
        pass


BACKSPACE = lv.KEY.BACKSPACE
ART = (KEY_2, KEY_7, KEY_7, KEY_7, KEY_8)


def test_predictive_text_letters():
    Display()
    original_ui, original_keypad = common.ui, common.keypad
    common.ui, common.keypad = UI(), Keypad()
    predictive_page.hint_shown = False
    parent = lv.obj(lv.scr_act())
    parent.set_size(230, 220)
    parent.set_flex_flow(lv.FLEX_FLOW.COLUMN)
    group = lv.group_create()
    pages = []

    def open_page(**kwargs):
        page = PredictiveTextInputPage(total_words=3, **kwargs)
        page.mount(parent)
        page.attach(group)
        pages.append(page)
        return page

    def close(page):
        page.detach()
        page.unmount()
        pages.remove(page)

    def press(*keys):
        for key in keys:
            group.send_data(key)

    try:
        page = open_page()

        # Numbers by default, as before: every word on the keys pressed.
        press(KEY_2, KEY_7, KEY_8)
        assert page.input.input_mode == InputMode.NUMERIC
        assert page.input.get_text() == '278'
        assert page.predictions == get_words_matching_prefix('278', max=10)
        assert 'artist' in page.predictions and 'crush' in page.predictions, page.predictions
        number_word = page.predictions[0]
        page.right_action(False)
        assert page.selected_words == [number_word]
        assert page.prefixes == [str(word_to_keypad_numbers(number_word))]
        assert page.input.input_mode == InputMode.NUMERIC

        # Aa1 goes to lowercase, as elsewhere, and the hint shows.
        press(KEY_aA1)
        assert page.input.input_mode == InputMode.LOWER_ALPHA
        assert page.title_view.text == predictive_page.LETTERS_HINT

        # Letters give only the words that start with them.
        press(*ART)
        assert page.input.get_text() == 'art'
        lower = page.predictions
        assert 'artist' in lower and 'crush' not in lower, lower
        assert all(word.startswith('art') for word in lower), lower

        # Seed words have no spaces or symbols.
        press(KEY_0, KEY_1)
        assert page.input.get_text() == 'art'

        # Uppercase suggests the same words.
        press(KEY_aA1, BACKSPACE, BACKSPACE, BACKSPACE, *ART)
        assert page.input.input_mode == InputMode.UPPER_ALPHA
        assert page.input.get_text() == 'ART'
        assert page.predictions == lower

        # The typed letters are never the word: the focused suggestion is.
        page.right_action(False)
        assert page.selected_words == [number_word, lower[0]]
        assert page.prefixes[1] == lower[0]
        assert page.word_idx == 2

        # The mode stays for the next word, and the hint went with the last one.
        assert page.input.input_mode == InputMode.UPPER_ALPHA
        assert page.title_view.text == page.get_title()

        # The last word of a seed still offers to generate it, in any mode.
        assert page.predictions == [RANDOM_WORD_STRING]

        # Letters no word starts with can't be taken.
        press(KEY_2, KEY_2, KEY_7, KEY_7)
        assert page.input.get_text() == 'BQ'
        assert page.predictions == []
        page.right_action(False)
        assert page.word_idx == 2 and len(page.selected_words) == 2 and not page.done

        # Once per boot: Aa1 leaves the title alone now.
        press(KEY_aA1)
        assert page.input.input_mode == InputMode.NUMERIC
        assert page.title_view.text == page.get_title()

        # Back at the first word, the mode goes back to the flow with the result.
        press(KEY_aA1)
        page.left_action(False)
        page.left_action(False)
        page.left_action(False)
        words, prefixes, generate, mode = page.result
        assert words is None and not generate
        assert mode == InputMode.LOWER_ALPHA
        close(page)

        # The next page the flow opens starts in that mode, without the hint.
        page = open_page(initial_words=[number_word, lower[0]], initial_prefixes=prefixes, start_index=1,
                         initial_mode=mode)
        assert page.input.input_mode == InputMode.LOWER_ALPHA
        assert page.input.get_text() == lower[0]
        assert page.predictions[0] == lower[0]
        press(KEY_aA1)
        assert page.input.input_mode == InputMode.UPPER_ALPHA
        assert page.title_view.text == page.get_title()
    finally:
        for page in pages[:]:
            close(page)
        parent.delete()
        group._del()
        common.ui, common.keypad = original_ui, original_keypad


test_predictive_text_letters()
return_value.write(b'OK')
