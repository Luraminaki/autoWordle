"""The setup screen in Chromium: lengths offered, Max tries, building solver data, a failed load."""

from typing import TYPE_CHECKING

import pytest
from playwright.sync_api import expect

from autoWordle.modules import statics
from tests.api_support import ACTIVE_GAMES_URL, APP_SOURCES_URL, PROGRESS_URL, VERSION_URL
from tests.e2e.game_page import (
    BUILD_BUTTON,
    BUILD_STATUS,
    LONG_LANG,
    LONG_WORD_LENGTH,
    PAIR_LANG,
    RESUME_PANEL,
    SETUP_ERROR,
    SETUP_LANG,
    SETUP_LENGTH,
    SETUP_NOTICE,
    SETUP_RETRY,
    SETUP_SCREEN,
    SETUP_START,
    SETUP_TRIES,
    SPARE_LANG,
    SPARE_WORD_LENGTH,
    Collector,
    api_route,
    choose,
    start_game,
)
from tests.support import LANG

if TYPE_CHECKING:
    from playwright.sync_api import Page, Route

pytestmark = pytest.mark.e2e

#: The rate limiter's refusal of the page's first sources request.
TOO_MANY_REQUESTS = {"detail": "Too many requests - please slow down and try again shortly."}
#: HTTP status of that refusal.
TOO_MANY_REQUESTS_STATUS = 429
#: The routes the setup screen calls when it opens.
SETUP_URLS = (VERSION_URL, ACTIVE_GAMES_URL, APP_SOURCES_URL)
#: A finished build, as the progress stream reports it.
DONE_EVENT = 'data: {"status": "done"}\n\n'


def test_a_length_outside_the_defaults_is_offered_and_playable(app_page: "Page") -> None:
    """The long list's 8 letters (not a default length, not loaded yet) can be played at once."""
    _ = app_page.locator(SETUP_LANG).select_option(LONG_LANG)
    expect(app_page.locator(f"{SETUP_LENGTH} option")).to_have_text([str(LONG_WORD_LENGTH)])

    _ = start_game(app_page, lang=LONG_LANG, word_length=LONG_WORD_LENGTH)


def test_building_solver_data_confirms_it_and_unlocks_start(app_page: "Page") -> None:
    """Solve on a list without solver data offers the build, then says it's done."""
    choose(app_page, LONG_LANG, statics.GameMode.GAME_MODE_SOLVE, LONG_WORD_LENGTH)
    expect(app_page.locator(SETUP_START)).to_be_disabled()

    app_page.locator(BUILD_BUTTON).click()

    expect(app_page.locator(SETUP_NOTICE)).to_have_text(
        f"Solver data built for {LONG_LANG} at {LONG_WORD_LENGTH} letters - you can start."
    )
    expect(app_page.locator(SETUP_START)).to_be_enabled()


def test_a_build_left_for_another_choice_is_no_longer_followed(app_page: "Page") -> None:
    """Switching the language stops showing the build: its end doesn't switch the choice back."""
    held: Collector[Route] = Collector()
    _ = app_page.route(api_route(PROGRESS_URL), held)
    choose(app_page, SPARE_LANG, statics.GameMode.GAME_MODE_ASSISTED, SPARE_WORD_LENGTH)
    app_page.locator(BUILD_BUTTON).click()
    expect(app_page.locator(BUILD_STATUS)).not_to_be_empty()

    _ = app_page.locator(SETUP_LANG).select_option(PAIR_LANG)
    expect(app_page.locator(BUILD_STATUS)).to_be_empty()
    held.items[0].fulfill(status=200, content_type="text/event-stream", body=DONE_EVENT)

    expect(app_page.locator(SETUP_LANG)).to_have_value(PAIR_LANG)
    expect(app_page.locator(SETUP_NOTICE)).to_be_hidden()


@pytest.mark.parametrize("tries", ["0", "51", "2.5"])
def test_max_tries_out_of_range_is_refused_with_its_range(app_page: "Page", tries: str) -> None:
    """A Max tries the API would refuse is caught first, naming the field and its range."""
    choose(app_page)
    app_page.locator(SETUP_TRIES).fill(tries)
    app_page.locator(SETUP_START).click()

    expect(app_page.locator(SETUP_ERROR)).to_have_text(
        "Max tries must be a whole number between 1 and 50"
    )
    expect(app_page.locator(SETUP_SCREEN)).to_be_visible()


def test_a_refused_first_load_keeps_start_locked_until_a_retry(app_page: "Page") -> None:
    """Sources refused (429): the reason, Start disabled, and Try again loads them."""
    _ = app_page.route(
        api_route(APP_SOURCES_URL),
        lambda route: route.fulfill(status=TOO_MANY_REQUESTS_STATUS, json=TOO_MANY_REQUESTS),
    )
    _ = app_page.reload()
    expect(app_page.locator(SETUP_ERROR)).to_have_text(
        f"Could not load the languages: {TOO_MANY_REQUESTS['detail']}"
    )
    expect(app_page.locator(SETUP_START)).to_be_disabled()

    app_page.unroute(api_route(APP_SOURCES_URL))
    app_page.locator(SETUP_RETRY).click()

    expect(app_page.locator(f"{SETUP_LANG} option[value='{LANG}']")).to_have_count(1)
    expect(app_page.locator(SETUP_START)).to_be_enabled()
    expect(app_page.locator(SETUP_ERROR)).to_be_hidden()


def test_the_resume_panel_has_the_heading_the_help_names(app_page: "Page") -> None:
    """The help sends players to "Resume a session": the setup screen has that heading."""
    expect(app_page.locator(RESUME_PANEL).get_by_role("heading")).to_have_text("Resume a session")


def test_the_setup_screen_asks_for_everything_at_once(app_page: "Page") -> None:
    """Version, active games and sources are requested together, not one after the other."""
    held: Collector[Route] = Collector()
    for url in SETUP_URLS:
        _ = app_page.route(api_route(url), held)

    _ = app_page.reload()

    # Every route is held unanswered: each request here was sent without waiting for another.
    expect(app_page.locator(SETUP_START)).to_be_disabled()
    while len(held.items) < len(SETUP_URLS):
        _ = app_page.wait_for_event("request")
    assert sorted(route.request.url.rsplit("/", 1)[-1] for route in held.items) == [
        "get_active_games",
        "get_app_sources",
        "version",
    ]
    for route in held.items:
        route.continue_()
    expect(app_page.locator(SETUP_START)).to_be_enabled()
