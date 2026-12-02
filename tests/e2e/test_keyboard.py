"""Typing on the game screen, in Chromium.

Enter never clicks a focused button, the help modal keeps its keys, and an Enter pressed
while a guess flips is not lost.
"""

import re
from typing import TYPE_CHECKING

import pytest
from playwright.sync_api import expect

from tests.api_support import RESET_URL
from tests.e2e.game_page import (
    BANNER,
    DEFAULT_MAX_TRIES,
    HELP_CLOSE,
    HELP_OVERLAY,
    HELP_TOGGLE,
    LAYOUT_TOGGLE,
    RESET,
    TRIES_BADGE,
    Collector,
    answer_of,
    play,
    row_tiles,
    settle,
    start_game,
    type_word,
    wrong_words,
)

if TYPE_CHECKING:
    from playwright.sync_api import Page, Request

pytestmark = pytest.mark.e2e

#: Class list of a tile whose flip has started.
REVEALING = re.compile(r"(^|\s)reveal(\s|$)")


def test_enter_after_clicking_reset_submits_without_resetting_again(app_page: "Page") -> None:
    """The Reset button keeps the focus after its click: Enter must submit the guess only."""
    session_uuid = start_game(app_page)
    requests: Collector[Request] = Collector()
    app_page.on("request", requests)
    app_page.locator(RESET).click()
    expect(app_page.locator(TRIES_BADGE)).to_have_text(f"0/{DEFAULT_MAX_TRIES}")
    expect(app_page.locator(RESET)).to_be_enabled()
    # Disabled during its request, the button may have lost the focus: give it back.
    app_page.locator(RESET).focus()

    guess = wrong_words(answer_of(app_page, session_uuid))[0]
    play(app_page, guess, tries_after=1)

    # The Enter sent the guess (its row flipped) and no second reset (the click's only).
    expect(row_tiles(app_page, 0)).to_have_text(list(guess))
    assert [request.url.endswith(RESET_URL) for request in requests.items].count(True) == 1


def test_enter_after_switching_the_layout_keeps_the_layout(app_page: "Page") -> None:
    """Enter with the layout toggle focused submits instead of switching the layout back."""
    session_uuid = start_game(app_page)
    toggle = app_page.locator(LAYOUT_TOGGLE)
    toggle.click()
    switched = toggle.inner_text()

    play(app_page, wrong_words(answer_of(app_page, session_uuid))[0], tries_after=1)

    expect(toggle).to_have_text(switched)


def test_letters_typed_in_the_help_stay_off_the_board(app_page: "Page") -> None:
    """The help modal swallows typing; once closed, Enter on the focused "?" doesn't reopen it."""
    session_uuid = start_game(app_page)
    app_page.locator(HELP_TOGGLE).click()
    app_page.keyboard.type("abc")
    app_page.keyboard.press("Escape")
    expect(app_page.locator(HELP_OVERLAY)).to_be_hidden()
    expect(app_page.locator(HELP_TOGGLE)).to_be_focused()

    play(app_page, wrong_words(answer_of(app_page, session_uuid))[0], tries_after=1)

    expect(app_page.locator(HELP_OVERLAY)).to_be_hidden()


def test_tab_stays_inside_the_help(app_page: "Page") -> None:
    """Tab and Shift+Tab cycle inside the open modal instead of reaching the page behind."""
    app_page.locator(HELP_TOGGLE).click()
    for press in ("Tab", "Shift+Tab", "Tab"):
        app_page.keyboard.press(press)
        expect(app_page.locator(HELP_CLOSE)).to_be_focused()


@pytest.mark.parametrize("during_flip", [False, True], ids=["before-the-answer", "during-the-flip"])
def test_a_guess_typed_right_after_another_is_sent(app_page: "Page", during_flip: bool) -> None:
    """Letters and Enter typed while a guess is checked or flips go to the next row and are sent."""
    first, second = wrong_words(answer_of(app_page, start_game(app_page)))[:2]
    type_word(app_page, first)
    if during_flip:
        # The server answered once the row starts turning.
        expect(row_tiles(app_page, 0).first).to_have_class(REVEALING)
    type_word(app_page, second)

    expect(app_page.locator(TRIES_BADGE)).to_have_text(f"2/{DEFAULT_MAX_TRIES}")
    settle(app_page)
    expect(row_tiles(app_page, 1)).to_have_text(list(second))


def test_letters_typed_during_the_winning_flip_are_cleared(app_page: "Page") -> None:
    """Typing ahead while the answer flips leaves no stray letters under the win banner."""
    answer = answer_of(app_page, start_game(app_page))
    type_word(app_page, answer)
    expect(row_tiles(app_page, 0).first).to_have_class(REVEALING)
    app_page.keyboard.type(answer[:2])

    expect(app_page.locator(BANNER)).to_be_visible()
    settle(app_page)
    expect(row_tiles(app_page, 1)).to_have_text([""] * len(answer))
