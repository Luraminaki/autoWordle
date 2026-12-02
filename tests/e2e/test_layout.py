"""Phone widths in Chromium: no screen is wider than the viewport, the widest board included."""

from typing import TYPE_CHECKING

import pytest
from playwright.sync_api import expect

from autoWordle.modules import statics
from tests.e2e.game_page import (
    LONG_LANG,
    LONG_WORD_LENGTH,
    SETUP_START,
    SOLVE_SCREEN,
    choose,
    start_game,
)

if TYPE_CHECKING:
    from playwright.sync_api import Page

pytestmark = pytest.mark.e2e

#: Phone viewport widths: the narrowest still sold, and a common one.
PHONE_WIDTHS = (320, 375)
#: Viewport height: any phone's, it doesn't matter for the width.
PHONE_HEIGHT = 700


def _fits(page: "Page") -> bool:
    """Tell whether the page lays out within the viewport's width (no sideways scrolling).

    Args:
        page (Page): The page.

    Returns:
        bool: Whether the document is no wider than the viewport.
    """
    return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


@pytest.fixture(name="phone_page", params=PHONE_WIDTHS, ids=lambda width: f"{width}px")
def phone_page_fixture(app_page: "Page", request: pytest.FixtureRequest) -> "Page":
    """Show the app at a phone's width.

    Args:
        app_page (Page): The page, on the setup screen.
        request (pytest.FixtureRequest): Gives the width.

    Returns:
        Page: The page, resized.
    """
    app_page.set_viewport_size({"width": request.param, "height": PHONE_HEIGHT})
    return app_page


def test_the_setup_screen_fits_a_phone(phone_page: "Page") -> None:
    """Header and setup form wrap within the screen."""
    assert _fits(phone_page)


def test_an_eight_letter_game_fits_a_phone(phone_page: "Page") -> None:
    """The board's tiles shrink to fit eight letters, toolbar and keyboard included."""
    _ = start_game(phone_page, lang=LONG_LANG, word_length=LONG_WORD_LENGTH)
    assert _fits(phone_page)


def test_the_solve_screen_fits_a_phone(phone_page: "Page") -> None:
    """The letter boxes, pattern tiles and session ID fit within the screen."""
    choose(phone_page, mode=statics.GameMode.GAME_MODE_SOLVE)
    phone_page.locator(SETUP_START).click()
    expect(phone_page.locator(SOLVE_SCREEN)).to_be_visible()
    assert _fits(phone_page)
