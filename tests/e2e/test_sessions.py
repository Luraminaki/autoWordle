"""Sessions on the page: gone or played elsewhere mid-game, resumed, stored, and the end banner."""

import json
from typing import TYPE_CHECKING

import pytest
from playwright.sync_api import expect

from autoWordle.app import paths
from tests.api_support import SESSION_STATS_URL, WORD_TO_GUESS_URL
from tests.e2e.game_page import (
    BANNER,
    DEFAULT_MAX_TRIES,
    GAME_SCREEN,
    RESET,
    RESUME_FIELD,
    SESSION_ID,
    SETUP_SCREEN,
    TOAST,
    TRIES_BADGE,
    VERSION_BADGE,
    Collector,
    answer_of,
    api_route,
    delete_session,
    play,
    row_tiles,
    start_game,
    store_session,
    stored_session,
    type_word,
    wrong_words,
)

if TYPE_CHECKING:
    from playwright.sync_api import Page, Request, Route

pytestmark = pytest.mark.e2e

#: A game short enough to lose in one guess.
ONE_TRY = 1
#: A game lost in two guesses, so that a reset one can take a guess without ending.
TWO_TRIES = 2
#: The rate limiter's refusal, as `/get_word_to_guess` might answer it.
TOO_MANY_REQUESTS = {"detail": "Too many requests - please slow down and try again shortly."}
#: HTTP status of that refusal.
TOO_MANY_REQUESTS_STATUS = 429


def test_a_session_deleted_elsewhere_sends_the_player_back_to_setup(app_page: "Page") -> None:
    """A guess on a session the server no longer has says so and leaves for setup, forgotten."""
    session_uuid = start_game(app_page)
    guess = wrong_words(answer_of(app_page, session_uuid))[0]
    delete_session(app_page, session_uuid)

    type_word(app_page, guess)

    expect(app_page.locator(SETUP_SCREEN)).to_be_visible()
    expect(app_page.locator(TOAST)).to_have_text(
        "This game no longer exists (it expired or was deleted). Start a new game."
    )
    assert stored_session(app_page) is None


def test_a_guess_from_another_tab_is_picked_up(app_page: "Page") -> None:
    """Two tabs on one session: the second tab's guess counts, and brings the first tab's in."""
    session_uuid = start_game(app_page)
    first, second = wrong_words(answer_of(app_page, session_uuid))[:2]
    other_tab = app_page.context.new_page()
    _ = other_tab.goto(app_page.url)
    expect(other_tab.locator(SESSION_ID)).to_have_text(session_uuid)

    play(app_page, first, tries_after=1)
    type_word(other_tab, second)

    expect(other_tab.locator(TRIES_BADGE)).to_have_text(f"2/{DEFAULT_MAX_TRIES}")
    expect(row_tiles(other_tab, 0)).to_have_text(list(first))
    expect(row_tiles(other_tab, 1)).to_have_text(list(second))


def test_a_reloaded_game_shows_the_header_badges(app_page: "Page") -> None:
    """Opening straight into a game fills the header too, not only the setup screen."""
    _ = start_game(app_page)
    _ = app_page.reload()
    expect(app_page.locator(GAME_SCREEN)).to_be_visible()
    expect(app_page.locator(VERSION_BADGE)).to_have_text(f"v{paths.get_app_version()}")


def test_a_late_answer_does_not_end_the_game_after_a_reset(app_page: "Page") -> None:
    """The loss banner of a resumed game, answered after a Reset, stays off the fresh game."""
    session_uuid = start_game(app_page, max_tries=TWO_TRIES)
    for tries, word in enumerate(
        wrong_words(answer_of(app_page, session_uuid))[:TWO_TRIES], start=1
    ):
        play(app_page, word, tries_after=tries, max_tries=TWO_TRIES)
    held: Collector[Route] = Collector()
    _ = app_page.route(api_route(WORD_TO_GUESS_URL), held)

    _ = app_page.reload()
    expect(app_page.locator(GAME_SCREEN)).to_be_visible()
    app_page.locator(RESET).click()
    expect(app_page.locator(TRIES_BADGE)).to_have_text(f"0/{TWO_TRIES}")
    assert len(held.items) == 1  # sent when the resumed game showed its loss, before the click
    held.items[0].continue_()
    # A guess on the fresh game: its answer comes after the late one, so the page has
    # handled the late one by the time this guess shows.
    play(
        app_page,
        wrong_words(answer_of(app_page, session_uuid))[0],
        tries_after=1,
        max_tries=TWO_TRIES,
    )

    expect(app_page.locator(BANNER)).to_be_hidden()


def test_a_loss_whose_answer_cannot_be_fetched_says_why(app_page: "Page") -> None:
    """A refused `/get_word_to_guess` still ends the game, with the reason instead of the word."""
    session_uuid = start_game(app_page, max_tries=ONE_TRY)
    guess = wrong_words(answer_of(app_page, session_uuid))[0]
    _ = app_page.route(
        api_route(WORD_TO_GUESS_URL),
        lambda route: route.fulfill(status=TOO_MANY_REQUESTS_STATUS, json=TOO_MANY_REQUESTS),
    )

    play(app_page, guess, tries_after=1, max_tries=ONE_TRY)

    expect(app_page.locator(BANNER)).to_have_text(
        f"Out of tries - the answer couldn't be fetched: {TOO_MANY_REQUESTS['detail']}"
    )


def test_a_corrupt_stored_session_is_dropped(app_page: "Page") -> None:
    """An entry without a session ID opens the setup screen and is removed, with no error."""
    store_session(app_page, json.dumps({"lang": "mini"}))
    _ = app_page.reload()

    expect(app_page.locator(SETUP_SCREEN)).to_be_visible()
    expect(app_page.locator(TOAST)).to_be_hidden()
    assert stored_session(app_page) is None


def test_an_older_stored_session_resumes_and_keeps_only_its_id(app_page: "Page") -> None:
    """The previous format (the ID beside unread fields) resumes, rewritten as the bare ID."""
    session_uuid = start_game(app_page)
    store_session(
        app_page, json.dumps({"session_uuid": session_uuid, "lang": "mini", "max_tries": 6})
    )
    _ = app_page.reload()

    expect(app_page.locator(SESSION_ID)).to_have_text(session_uuid)
    assert stored_session(app_page) == session_uuid


def test_resuming_from_the_field_asks_for_the_session_once(app_page: "Page") -> None:
    """Enter pressed twice in the Resume field sends one request, reused to show the game."""
    session_uuid = start_game(app_page)
    store_session(app_page, "")
    _ = app_page.reload()
    expect(app_page.locator(SETUP_SCREEN)).to_be_visible()
    asked: Collector[Request] = Collector()
    app_page.on("request", asked)

    app_page.locator(RESUME_FIELD).focus()
    app_page.keyboard.type(session_uuid)
    app_page.keyboard.press("Enter")
    app_page.keyboard.press("Enter")

    expect(app_page.locator(SESSION_ID)).to_have_text(session_uuid)
    assert [request.url.endswith(SESSION_STATS_URL) for request in asked.items].count(True) == 1


def test_a_new_game_shows_without_asking_for_its_stats(app_page: "Page") -> None:
    """Creating a game answers its stats: the game screen needs no second request."""
    asked: Collector[Request] = Collector()
    app_page.on("request", asked)

    _ = start_game(app_page)

    assert [request.url.endswith(SESSION_STATS_URL) for request in asked.items].count(True) == 0
