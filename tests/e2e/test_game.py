"""Play the real app in Chromium: setup screen, a win, a loss, a resume and the feedback colors.

Each game's answer is read from the server (`/get_word_to_guess`), so the tests play known
words whatever the server drew.
"""

from typing import TYPE_CHECKING

import pytest
from playwright.sync_api import expect

from autoWordle.app import paths
from autoWordle.modules import statics
from tests.e2e.game_page import (
    BANNER,
    DEFAULT_MAX_TRIES,
    GAME_SCREEN,
    PAIR_LANG,
    PAIR_WORDS,
    SESSION_ID,
    SETUP_LANG,
    SETUP_LENGTH,
    SETUP_SCREEN,
    SETUP_START,
    TOAST,
    TRIES_BADGE,
    VERSION_BADGE,
    answer_of,
    key,
    play,
    row_tiles,
    start_game,
    status_class,
    type_word,
    wrong_words,
)
from tests.support import LANG, WORD_LENGTH

if TYPE_CHECKING:
    from playwright.sync_api import Page

pytestmark = pytest.mark.e2e

#: A game short enough to lose in two guesses.
SHORT_GAME_TRIES = 2
#: Each pair word's feedback against the other, one status digit per letter. "eerie" vs
#: "lever": its first "e" misplaced, the second exact, the third a miss ("lever" has two).
#: "lever" vs "eerie": its "e" exact, its second "e" misplaced ("eerie" has three).
PAIR_FEEDBACK = {"eerie": "23211", "lever": "13122"}
#: A five-letter string the mini list doesn't have.
NOT_A_WORD = "zzzzz"


def test_the_setup_screen_offers_the_word_list(app_page: "Page") -> None:
    """The setup screen shows the version and the mini list's length, ready to start."""
    expect(app_page.locator(SETUP_SCREEN)).to_be_visible()
    expect(app_page.locator(VERSION_BADGE)).to_have_text(f"v{paths.get_app_version()}")
    _ = app_page.locator(SETUP_LANG).select_option(LANG)
    expect(app_page.locator(SETUP_LENGTH)).to_have_value(str(WORD_LENGTH))
    expect(app_page.locator(SETUP_START)).to_be_enabled()


def test_guessing_the_answer_wins(app_page: "Page") -> None:
    """The answer turns its row green and shows the winning banner."""
    answer = answer_of(app_page, start_game(app_page))
    play(app_page, answer, tries_after=1)
    expect(app_page.locator(BANNER)).to_have_text(f"You won! The word was {answer.upper()}.")
    for tile in row_tiles(app_page, 0).all():
        expect(tile).to_have_class(status_class(str(statics.StatusLetter.EXACT.value)))


def test_running_out_of_tries_reveals_the_answer(app_page: "Page") -> None:
    """Missing on every try ends the game with the hidden word shown."""
    answer = answer_of(app_page, start_game(app_page, max_tries=SHORT_GAME_TRIES))
    for tries, word in enumerate(wrong_words(answer)[:SHORT_GAME_TRIES], start=1):
        play(app_page, word, tries_after=tries, max_tries=SHORT_GAME_TRIES)
    expect(app_page.locator(BANNER)).to_have_text(f"Out of tries. The word was {answer.upper()}.")


def test_a_word_outside_the_list_is_refused(app_page: "Page") -> None:
    """A guess the list lacks is refused with a toast, and uses no try."""
    _ = start_game(app_page)
    type_word(app_page, NOT_A_WORD)
    expect(app_page.locator(TOAST)).to_have_text("Not in the word list")
    expect(app_page.locator(TRIES_BADGE)).to_have_text(f"0/{DEFAULT_MAX_TRIES}")


def test_a_reload_resumes_the_game(app_page: "Page") -> None:
    """After a reload, the same session comes back with its guesses on the board."""
    session_uuid = start_game(app_page)
    guess = wrong_words(answer_of(app_page, session_uuid))[0]
    play(app_page, guess, tries_after=1)
    _ = app_page.reload()
    expect(app_page.locator(GAME_SCREEN)).to_be_visible()
    expect(app_page.locator(SESSION_ID)).to_have_text(session_uuid)
    expect(app_page.locator(TRIES_BADGE)).to_have_text(f"1/{DEFAULT_MAX_TRIES}")
    expect(row_tiles(app_page, 0)).to_have_text(list(guess))


def test_a_repeated_letter_is_colored_per_copy(app_page: "Page") -> None:
    """Only as many copies of a letter as the answer holds are colored; its key shows the best."""
    answer = answer_of(app_page, start_game(app_page, lang=PAIR_LANG))
    guess = next(word for word in PAIR_WORDS if word != answer)
    play(app_page, guess, tries_after=1)
    for tile, digit in zip(row_tiles(app_page, 0).all(), PAIR_FEEDBACK[guess], strict=True):
        expect(tile).to_have_class(status_class(digit))
    expect(key(app_page, "e")).to_have_class(status_class(str(statics.StatusLetter.EXACT.value)))
    expect(key(app_page, "r")).to_have_class(
        status_class(str(statics.StatusLetter.MISPLACED.value))
    )
