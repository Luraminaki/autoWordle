"""What the end-to-end tests do on the page: start a game, play a word, read the board.

The selectors are the element ids of `frontend/index.html` and the classes the frontend
modules set: a renamed one fails the tests that use it.
"""

import re
from typing import TYPE_CHECKING

from playwright.sync_api import expect

from autoWordle.modules import statics
from autoWordle.webapp import api_schemas
from tests.api_support import WORD_TO_GUESS_URL
from tests.support import LANG, MINI_WORDS_FILE, WORD_LENGTH

if TYPE_CHECKING:
    from playwright.sync_api import Locator, Page

#: The setup screen and its controls.
SETUP_SCREEN = "#screen-setup"
SETUP_LANG = "#setup-lang"
SETUP_LENGTH = "#setup-length"
SETUP_MODE = "#setup-mode"
SETUP_TRIES = "#setup-tries"
SETUP_START = "#setup-start"
#: The installed version, shown in the header.
VERSION_BADGE = "#meta-version"
#: The Play/Assisted game screen and what the tests read on it.
GAME_SCREEN = "#screen-game"
TRIES_BADGE = "#game-badge-tries"
SESSION_ID = "#game-session-id"
BANNER = "#game-banner"
BOARD_ROWS = "#board .board-row"
TILE = ".tile"
KEY = "#keyboard .key"
TOAST = "#toast"
#: Prefix of the class a tile or key gets for its feedback, followed by the status digit.
STATUS_CLASS_PREFIX = "status-"
#: Tries a game allows when the setup screen's default is kept.
DEFAULT_MAX_TRIES = 6
#: A second word list of two words only, beside the mini list: whichever one the server
#: draws, the other is the guess, so its feedback is known in advance. Each repeats a
#: letter the other has, to check that a repeated letter is colored per copy.
PAIR_LANG = "pair"
PAIR_WORDS = ("eerie", "lever")
#: True once every CSS animation of the page (tile flips, the winning row's pop) has ended. The
#: flips keep their last frame (`forwards`), so they stay listed, finished, after they end.
_NO_ANIMATION_RUNNING = "() => document.getAnimations().every((a) => a.playState === 'finished')"


def open_app(page: "Page", url: str) -> None:
    """Load the app and wait for its setup screen to list the mini word list.

    Args:
        page (Page): The browser page.
        url (str): The server's base URL.
    """
    _ = page.goto(url)
    expect(page.locator(f"{SETUP_LANG} option[value='{LANG}']")).to_have_count(1)


def start_game(page: "Page", max_tries: int = DEFAULT_MAX_TRIES, lang: str = LANG) -> str:
    """Start a Play game from the setup screen.

    Args:
        page (Page): The page, on the setup screen.
        max_tries (int): Tries the game allows.
        lang (str): Word list to play on.

    Returns:
        str: The new session's UUID, as the game screen shows it.
    """
    _ = page.locator(SETUP_LANG).select_option(lang)
    _ = page.locator(SETUP_LENGTH).select_option(str(WORD_LENGTH))
    _ = page.locator(SETUP_MODE).select_option(statics.GameMode.GAME_MODE_PLAY.value)
    page.locator(SETUP_TRIES).fill(str(max_tries))
    page.locator(SETUP_START).click()
    expect(page.locator(GAME_SCREEN)).to_be_visible()
    expect(page.locator(TRIES_BADGE)).to_have_text(f"0/{max_tries}")
    return page.locator(SESSION_ID).inner_text()


def answer_of(page: "Page", session_uuid: str) -> str:
    """Ask the server for a session's hidden word: the tests play against a known answer.

    Args:
        page (Page): The page, whose request context shares the server.
        session_uuid (str): The session.

    Returns:
        str: The hidden word.
    """
    url = page.url.rstrip("/") + WORD_TO_GUESS_URL
    body = api_schemas.WordToGuessRequest(session_uuid=session_uuid).model_dump()
    response = page.request.post(url, data=body)
    return api_schemas.WordToGuessResponse.model_validate(response.json()).word


def wrong_words(answer: str) -> list[str]:
    """List the mini words that aren't the answer: guesses sure to miss.

    Args:
        answer (str): The hidden word.

    Returns:
        list[str]: The other words.
    """
    return [word for word in MINI_WORDS_FILE.read_text(encoding="utf-8").split() if word != answer]


def type_word(page: "Page", word: str) -> None:
    """Type a word on the physical keyboard and press Enter.

    Args:
        page (Page): The page, on the game screen.
        word (str): The guess.
    """
    page.keyboard.type(word)
    page.keyboard.press("Enter")


def play(page: "Page", word: str, tries_after: int, max_tries: int = DEFAULT_MAX_TRIES) -> None:
    """Play a guess and wait until its row is revealed and every animation has ended.

    Args:
        page (Page): The page, on the game screen.
        word (str): The guess.
        tries_after (int): Tries used once it counts.
        max_tries (int): Tries the game allows.
    """
    type_word(page, word)
    # The tries badge moves once the board has revealed the whole row.
    expect(page.locator(TRIES_BADGE)).to_have_text(f"{tries_after}/{max_tries}")
    settle(page)


def settle(page: "Page") -> None:
    """Wait until no CSS animation runs, instead of sleeping for their duration.

    Args:
        page (Page): The page.
    """
    _ = page.wait_for_function(_NO_ANIMATION_RUNNING)


def row_tiles(page: "Page", row: int) -> "Locator":
    """Locate the tiles of one board row.

    Args:
        page (Page): The page, on the game screen.
        row (int): Row index, from the top.

    Returns:
        Locator: Its tiles.
    """
    return page.locator(BOARD_ROWS).nth(row).locator(TILE)


def status_class(digit: str) -> "re.Pattern[str]":
    """Match the class list of an element showing one feedback status.

    Args:
        digit (str): The status digit (`statics.StatusLetter` value).

    Returns:
        re.Pattern[str]: A pattern for `expect(...).to_have_class`.
    """
    return re.compile(rf"(^|\s){STATUS_CLASS_PREFIX}{digit}(\s|$)")


def key(page: "Page", letter: str) -> "Locator":
    """Locate the on-screen key of a letter.

    Args:
        page (Page): The page, on the game screen.
        letter (str): The letter.

    Returns:
        Locator: Its key.
    """
    return page.locator(KEY).filter(has_text=re.compile(rf"^{re.escape(letter)}$"))
