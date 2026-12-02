#!/usr/bin/env python3
"""End-to-end tests of the session routes: version, sources, create, play, reset, delete, expiry."""

import importlib.metadata
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient

from autoWordle import main
from autoWordle.modules import statics
from tests.api_support import (
    ACTIVE_GAMES_URL,
    APP_SOURCES_URL,
    DELETE_URL,
    RESET_URL,
    SESSION_STATS_URL,
    SUBMIT_URL,
    VERSION_URL,
    WORD_TO_GUESS_URL,
    build_solver_data,
    create_session,
    new_session,
    post_session,
)
from tests.support import (
    ALL_GREEN,
    DATA_FOLDER,
    DISTRIBUTION,
    GUESS,
    LANG,
    MINI_WORDS_FILE,
    OTHER_WORD_LENGTH,
    SESSION_TTL_SECONDS,
    UNKNOWN_LANG,
    WORD_LENGTH,
    write_app_root,
)

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator

    from autoWordle.webapp import app_state
    from tests.support import FakeClock

#: Not a word of the mini list, though five letters long.
NOT_A_WORD = "zzzzz"
#: Tries of a session that ends after its first guess.
ONE_TRY = 1
#: Tries a reset session gets, other than the default 6.
RESET_TRIES = 3
#: A second word list beside the mini one, with words of several lengths: 5 (a default
#: length, loaded at startup), 6 (allowed, not loaded) and 12 (past `max_word_length`).
MIXED_LANG = "mixed"
MIXED_WORDS = ("crane", "slate", "planet", "garden", "encyclopedia")
#: A six-letter word of the mixed list.
MIXED_SIX_LETTER_GUESS = "garden"


def _active_games(client: "TestClient") -> int:
    """Purge the expired sessions and count the others, as the setup screen does.

    Args:
        client (TestClient): The test client.

    Returns:
        int: Live sessions.
    """
    return client.get(ACTIVE_GAMES_URL).json()["active_games"]


def test_version_reports_the_installed_package_version(client: "TestClient") -> None:
    """`/version` answers the version pip installed, which the setup screen shows."""
    body = client.get(VERSION_URL).json()

    assert body == {
        "status": "SUCCESS",
        "error": "",
        "version": importlib.metadata.version(DISTRIBUTION),
    }


def test_app_sources_lists_the_mini_list_without_solver_data(client: "TestClient") -> None:
    """The sources name the word list by file name only, with its PLAY-only default length."""
    sources = client.get(APP_SOURCES_URL).json()["app_sources"]

    assert sources["langs"] == {
        LANG: {
            "path": MINI_WORDS_FILE.name,
            "word_lengths": [5],
            "pre_computed": {
                "5": {
                    "path": MINI_WORDS_FILE.name,
                    "length": 5,
                    "lang_launcher": "LangLauncher",
                    "has_exhaustive_data": False,
                }
            },
        }
    }


def test_create_answers_the_new_session_stats(client: "TestClient") -> None:
    """The new session's stats come with its UUID: no second call is needed to show it."""
    created = create_session(client, max_tries=RESET_TRIES)
    stats = post_session(client, SESSION_STATS_URL, created["session_uuid"])["session_stats"]

    assert created["session_stats"] == stats
    assert (stats["max_tries"], stats["current_tries"], stats["guesses"]) == (RESET_TRIES, 0, [])


def test_play_session_records_a_submitted_guess(client: "TestClient") -> None:
    """A PLAY guess returns its pattern and is counted and recorded in the session."""
    session_uuid = new_session(client)

    guess = post_session(client, SUBMIT_URL, session_uuid, word=GUESS)
    stats = post_session(client, SESSION_STATS_URL, session_uuid)["session_stats"]

    assert guess["status"] == "SUCCESS"
    assert len(guess["pattern"]) == 5
    assert guess["current_tries"] == 1
    assert (stats["current_tries"], stats["guesses"], stats["patterns"]) == (
        1,
        [GUESS],
        [guess["pattern"]],
    )


def test_submit_guess_reports_no_tries_remaining_distinctly(client: "TestClient") -> None:
    """Out of tries is its own error, not INVALID_WORD (they used to be indistinguishable)."""
    session_uuid = create_session(client, max_tries=ONE_TRY)["session_uuid"]
    _ = post_session(client, SUBMIT_URL, session_uuid, word=GUESS)

    second = post_session(client, SUBMIT_URL, session_uuid, word=GUESS)

    assert (second["status"], second["error"]) == ("ERROR", "NO_TRIES_REMAINING")


def test_submit_guess_refuses_a_word_outside_the_list_without_using_a_try(
    client: "TestClient",
) -> None:
    """An unknown word is INVALID_WORD, without echoing the word back, and costs no try."""
    session_uuid = new_session(client)

    body = post_session(client, SUBMIT_URL, session_uuid, word=NOT_A_WORD)
    stats = post_session(client, SESSION_STATS_URL, session_uuid)["session_stats"]

    assert (body["status"], body["error"]) == ("ERROR", "INVALID_WORD")
    assert stats["current_tries"] == 0


def test_solve_session_needs_solver_data(client: "TestClient") -> None:
    """Without the ranking, SOLVE is refused with the reason, not INTERNAL_ERROR."""
    body = create_session(client, statics.GameMode.GAME_MODE_SOLVE)

    assert body["status"] == "ERROR"
    assert body["session_uuid"] is None
    assert body["error"] == "SOLVER_DATA_MISSING"


@pytest.mark.parametrize(
    ("lang", "word_length"), [(UNKNOWN_LANG, WORD_LENGTH), (LANG, OTHER_WORD_LENGTH)]
)
def test_create_refuses_a_language_or_length_without_a_word_list(
    client: "TestClient", lang: str, word_length: int
) -> None:
    """An unknown language, or a length the language has no word of, has its own code."""
    body = create_session(client, lang=lang, word_length=word_length)

    assert (body["status"], body["error"]) == ("ERROR", "UNAVAILABLE_LANGUAGE_LENGTH")


def _mixed_root(tmp_path: "pathlib.Path") -> "pathlib.Path":
    """Lay out an app root holding the mini list and the mixed-length list.

    Args:
        tmp_path (pathlib.Path): Pytest's per-test temporary directory.

    Returns:
        pathlib.Path: The app root.
    """
    root = write_app_root(tmp_path)
    mixed_list = (root / DATA_FOLDER / MIXED_LANG).with_suffix(MINI_WORDS_FILE.suffix)
    _ = mixed_list.write_text("\n".join(MIXED_WORDS), encoding="utf-8")
    return root


@pytest.fixture(name="mixed_client")
def mixed_client_fixture(tmp_path: "pathlib.Path") -> "Iterator[TestClient]":
    """Start the app on an app root holding the mini list and the mixed-length list.

    Args:
        tmp_path (pathlib.Path): Pytest's per-test temporary directory.

    Yields:
        TestClient: A client of the started application.
    """
    with TestClient(main.create_app(_mixed_root(tmp_path), setup_logging=False)) as test_client:
        yield test_client


def test_a_stored_game_at_a_length_no_longer_allowed_is_not_loaded(
    tmp_path: "pathlib.Path",
) -> None:
    """After `max_word_length` is lowered, a stored 6-letter game is gone, not loaded anyway."""
    root = _mixed_root(tmp_path)
    with TestClient(main.create_app(root, setup_logging=False)) as client:
        session_uuid = create_session(client, lang=MIXED_LANG, word_length=6)["session_uuid"]
    _ = write_app_root(root, max_word_length=WORD_LENGTH)  # the config changed, the data kept

    with TestClient(main.create_app(root, setup_logging=False)) as client:
        stats = post_session(client, SESSION_STATS_URL, session_uuid)
        sources = client.get(APP_SOURCES_URL).json()["app_sources"]

    assert (stats["status"], stats["error"]) == ("ERROR", "SESSION_NOT_FOUND")
    assert list(sources["langs"][MIXED_LANG]["pre_computed"]) == ["5"]


def test_app_sources_offer_every_allowed_length_a_list_has(mixed_client: "TestClient") -> None:
    """`word_lengths` lists each length with words inside the allowed range, loaded or not."""
    sources = mixed_client.get(APP_SOURCES_URL).json()["app_sources"]

    assert sources["langs"][MIXED_LANG]["word_lengths"] == [5, 6]
    assert list(sources["langs"][MIXED_LANG]["pre_computed"]) == ["5"]


def test_a_play_game_loads_a_length_not_loaded_at_startup(mixed_client: "TestClient") -> None:
    """PLAY needs only the word list: a length it has words of is loaded on first use."""
    created = create_session(mixed_client, lang=MIXED_LANG, word_length=6)

    guess = post_session(
        mixed_client, SUBMIT_URL, created["session_uuid"], word=MIXED_SIX_LETTER_GUESS
    )
    sources = mixed_client.get(APP_SOURCES_URL).json()["app_sources"]

    assert guess["status"] == "SUCCESS"
    assert sources["langs"][MIXED_LANG]["pre_computed"]["6"]["has_exhaustive_data"] is False


def test_delete_game_session_forgets_the_session(client: "TestClient") -> None:
    """A deleted session is not found any more; deleting it again is still a success."""
    session_uuid = new_session(client)

    first = post_session(client, DELETE_URL, session_uuid)
    again = post_session(client, DELETE_URL, session_uuid)
    stats = post_session(client, SESSION_STATS_URL, session_uuid)

    assert (first["status"], again["status"]) == ("SUCCESS", "SUCCESS")
    assert stats["error"] == "SESSION_NOT_FOUND"


def test_reset_starts_a_fresh_game_and_returns_its_stats(client: "TestClient") -> None:
    """Reset clears the guesses, applies the new tries and answers the fresh stats directly."""
    session_uuid = new_session(client)
    _ = post_session(client, SUBMIT_URL, session_uuid, word=GUESS)

    body = post_session(
        client,
        RESET_URL,
        session_uuid,
        game_mode=statics.GameMode.GAME_MODE_PLAY,
        max_tries=RESET_TRIES,
    )

    stats = body["session_stats"]
    assert body["status"] == "SUCCESS"
    assert stats["session_uuid"] == session_uuid
    assert (stats["current_tries"], stats["max_tries"], stats["guesses"], stats["patterns"]) == (
        0,
        RESET_TRIES,
        [],
        [],
    )


def test_word_to_guess_reveals_the_answer_of_a_play_session(client: "TestClient") -> None:
    """The revealed word is the answer: submitting it is all green."""
    session_uuid = new_session(client)

    word = post_session(client, WORD_TO_GUESS_URL, session_uuid)["word"]
    guess = post_session(client, SUBMIT_URL, session_uuid, word=word)

    assert guess["pattern"] == ALL_GREEN


def test_word_to_guess_works_in_any_mode(client: "TestClient") -> None:
    """The owner-approved debug cheat is not limited to PLAY: an ASSISTED game reveals it too."""
    build_solver_data(client)
    session_uuid = new_session(client, statics.GameMode.GAME_MODE_ASSISTED)

    body = post_session(client, WORD_TO_GUESS_URL, session_uuid)

    assert body["status"] == "SUCCESS"
    assert body["word"] in MINI_WORDS_FILE.read_text(encoding="utf-8").split()


def test_active_games_counts_the_live_sessions(client: "TestClient") -> None:
    """Each created session counts, each deleted one stops counting."""
    first = new_session(client)
    _ = new_session(client)
    _ = post_session(client, DELETE_URL, first)

    assert _active_games(client) == 1


def test_session_lives_until_its_ttl_then_is_purged(
    client: "TestClient", clock: "FakeClock"
) -> None:
    """A session idle one second short of the TTL survives; idle for the full TTL, it's gone."""
    session_uuid = new_session(client)

    clock.advance(SESSION_TTL_SECONDS - 1)
    alive = _active_games(client)
    clock.advance(1)
    purged = _active_games(client)

    assert (alive, purged) == (1, 0)
    assert post_session(client, SESSION_STATS_URL, session_uuid)["error"] == "SESSION_NOT_FOUND"


def test_an_expired_session_is_not_found_before_it_is_purged(
    client: "TestClient", state: "app_state.AppState", clock: "FakeClock"
) -> None:
    """Idle for the TTL, a session can't be played even though nothing purged it yet."""
    session_uuid = new_session(client)
    clock.advance(SESSION_TTL_SECONDS - 1)
    alive = post_session(client, SESSION_STATS_URL, session_uuid)
    clock.advance(1)

    expired = post_session(client, SUBMIT_URL, session_uuid, word=GUESS)

    assert alive["status"] == "SUCCESS"
    assert expired["error"] == "SESSION_NOT_FOUND"
    assert state.sessions.count() == 1


def test_a_guess_keeps_the_session_alive(client: "TestClient", clock: "FakeClock") -> None:
    """Submitting a guess refreshes the activity time: the TTL restarts from it."""
    session_uuid = new_session(client)
    clock.advance(SESSION_TTL_SECONDS - 1)

    _ = post_session(client, SUBMIT_URL, session_uuid, word=GUESS)
    clock.advance(SESSION_TTL_SECONDS - 1)

    assert _active_games(client) == 1


def test_a_reset_keeps_the_session_alive(client: "TestClient", clock: "FakeClock") -> None:
    """Resetting refreshes the activity time too."""
    session_uuid = new_session(client)
    clock.advance(SESSION_TTL_SECONDS - 1)

    _ = post_session(client, RESET_URL, session_uuid)
    clock.advance(SESSION_TTL_SECONDS - 1)

    assert _active_games(client) == 1


def test_reading_a_session_does_not_keep_it_alive(client: "TestClient", clock: "FakeClock") -> None:
    """Polling the stats or the word is not activity: the session still expires on time."""
    session_uuid = new_session(client)
    clock.advance(SESSION_TTL_SECONDS - 1)

    _ = post_session(client, SESSION_STATS_URL, session_uuid)
    _ = post_session(client, WORD_TO_GUESS_URL, session_uuid)
    clock.advance(1)

    assert _active_games(client) == 0


def test_create_purges_expired_sessions_before_evicting_a_live_one(
    client: "TestClient", state: "app_state.AppState", clock: "FakeClock"
) -> None:
    """With the store full, an expired session makes the room, not the oldest live one."""
    stale_uuid = new_session(client)
    clock.advance(SESSION_TTL_SECONDS)
    live_uuids = [new_session(client) for _ in range(state.app_sources.config.max_sessions - 1)]

    newcomer = new_session(client)

    assert state.sessions.load(stale_uuid) is None
    assert all(state.sessions.load(uuid) is not None for uuid in [*live_uuids, newcomer])
