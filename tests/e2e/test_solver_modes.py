"""Assisted and Solve in Chromium: hints that keep up with the guesses, Solve's Enter.

The hints panel follows every guess, through a lost call or a reload, and Enter on one of
Solve's pattern tiles submits the guess.
"""

from typing import TYPE_CHECKING

import pytest
from playwright.sync_api import expect

from autoWordle.modules import statics
from tests.api_support import GUESS_STATS_URL, INITIAL_HINTS_URL
from tests.e2e.game_page import (
    DEFAULT_MAX_TRIES,
    GAME_SCREEN,
    HINTS_PANEL,
    HINTS_ROW,
    PAIR_LANG,
    PAIR_WORDS,
    PATTERN_TILE,
    SETUP_START,
    SOLVE_HISTORY_ROWS,
    SOLVE_LETTER,
    SOLVE_SCREEN,
    TRIES_BADGE,
    Collector,
    answer_of,
    api_route,
    choose,
    play,
    start_game,
    status_class,
    wrong_words,
)

if TYPE_CHECKING:
    from playwright.sync_api import Page, Route

pytestmark = pytest.mark.e2e

#: The hints panel's first row once a guess leaves the answer alone ("pair" has two words:
#: guessing one leaves the other).
ONE_CANDIDATE_LEFT = "Candidates remaining1"
#: The same row before any guess on the mini list (its 20 words).
WHOLE_MINI_LIST = "Candidates remaining20"
#: A Solve guess whose all-miss pattern (the tiles' starting state) some mini words match
#: ("input" has none of its letters).
SOLVE_GUESS = "zebra"


def _start_assisted_pair_game(page: "Page") -> str:
    """Start an Assisted game on the pair list and play the word that isn't the answer.

    Args:
        page (Page): The page, on the setup screen.

    Returns:
        str: The session's UUID.
    """
    session_uuid = start_game(page, lang=PAIR_LANG, mode=statics.GameMode.GAME_MODE_ASSISTED)
    answer = answer_of(page, session_uuid)
    play(page, next(word for word in PAIR_WORDS if word != answer), tries_after=1)
    return session_uuid


def test_assisted_hints_show_from_the_start(app_page: "Page") -> None:
    """A new Assisted game shows the opening hints: the whole list is still possible."""
    _ = start_game(app_page, mode=statics.GameMode.GAME_MODE_ASSISTED)
    expect(app_page.locator(HINTS_PANEL).locator(HINTS_ROW).first).to_have_text(WHOLE_MINI_LIST)


def test_a_guess_typed_while_the_opening_hints_load_is_kept(app_page: "Page") -> None:
    """The board is live before the hints arrive: their arrival doesn't wipe the typed row."""
    held: Collector[Route] = Collector()
    _ = app_page.route(api_route(INITIAL_HINTS_URL), held)
    session_uuid = start_game(app_page, mode=statics.GameMode.GAME_MODE_ASSISTED)
    guess = wrong_words(answer_of(app_page, session_uuid))[0]
    app_page.keyboard.type(guess)
    assert len(held.items) == 1  # asked for when the game showed, before the typing
    held.items[0].continue_()
    expect(app_page.locator(HINTS_PANEL).locator(HINTS_ROW).first).to_have_text(WHOLE_MINI_LIST)

    app_page.keyboard.press("Enter")

    expect(app_page.locator(TRIES_BADGE)).to_have_text(f"1/{DEFAULT_MAX_TRIES}")


def test_a_reloaded_assisted_game_shows_its_current_hints(app_page: "Page") -> None:
    """After a reload the hints panel shows the hints of the position, not an empty box."""
    _ = _start_assisted_pair_game(app_page)
    _ = app_page.reload()
    expect(app_page.locator(GAME_SCREEN)).to_be_visible()
    expect(app_page.locator(HINTS_PANEL).locator(HINTS_ROW).first).to_have_text(ONE_CANDIDATE_LEFT)


def test_a_failed_hints_call_is_retried(app_page: "Page") -> None:
    """One lost `/get_guess_stats` call is sent again: the hints still narrow."""
    failures: list[Route] = []

    def fail_once(route: "Route") -> None:
        """Abort the first statistics call (the network), let the others through.

        Args:
            route (Route): The intercepted call.
        """
        if failures:
            route.continue_()
            return
        failures.append(route)
        route.abort()

    _ = app_page.route(api_route(GUESS_STATS_URL), fail_once)
    _ = _start_assisted_pair_game(app_page)

    expect(app_page.locator(HINTS_PANEL).locator(HINTS_ROW).first).to_have_text(ONE_CANDIDATE_LEFT)


def test_hints_lost_before_a_reload_catch_up_after_it(app_page: "Page") -> None:
    """A guess whose statistics never reached the server is applied when the game comes back."""
    _ = app_page.route(api_route(GUESS_STATS_URL), lambda route: route.abort())
    _ = _start_assisted_pair_game(app_page)
    app_page.unroute(api_route(GUESS_STATS_URL))

    _ = app_page.reload()

    expect(app_page.locator(HINTS_PANEL).locator(HINTS_ROW).first).to_have_text(ONE_CANDIDATE_LEFT)


def test_enter_on_a_pattern_tile_submits_the_guess(app_page: "Page") -> None:
    """Enter on a focused pattern tile sends the guess, without cycling the tile."""
    choose(app_page, mode=statics.GameMode.GAME_MODE_SOLVE)
    app_page.locator(SETUP_START).click()
    expect(app_page.locator(SOLVE_SCREEN)).to_be_visible()
    for box, letter in zip(app_page.locator(SOLVE_LETTER).all(), SOLVE_GUESS, strict=True):
        box.fill(letter)
    tile = app_page.locator(PATTERN_TILE).first
    tile.focus()

    app_page.keyboard.press("Enter")

    expect(app_page.locator(SOLVE_HISTORY_ROWS)).to_have_count(1)
    expect(tile).to_have_class(status_class(str(statics.StatusLetter.MISS.value)))
