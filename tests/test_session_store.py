#!/usr/bin/env python3
"""Tests for `autoWordle.app.session_store`."""

import logging
import sqlite3
import threading
import time
from typing import TYPE_CHECKING

import pytest

from autoWordle.app import models, schemas, session_store
from autoWordle.modules import computing, helpers, statics, word_codec, wordle
from autoWordle.webapp import app_state
from tests.support import (
    LANG,
    MAX_SESSIONS,
    MAX_TRIES,
    SESSION_TTL_SECONDS,
    WORD_LENGTH,
    build_solver_data,
    decode,
    mini_launcher,
    run_in_threads,
)

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator


#: Concurrent creators racing for the store's slots.
THREAD_COUNT = 20
#: A session UUID that was never stored.
UNKNOWN_UUID = "does-not-exist"
#: How much longer than the others the evicted session has been idle.
IDLE_LEAD_SECONDS = 60


def _new_session(
    app_sources: schemas.AppSources, game_mode: statics.GameMode = statics.GameMode.GAME_MODE_PLAY
) -> models.GameSession:
    """Create a fresh, unsaved session on the mini list.

    Args:
        app_sources (schemas.AppSources): The test app root's sources.
        game_mode (statics.GameMode): Session mode.

    Returns:
        models.GameSession: The session.
    """
    return models.create_game_session(
        LANG, WORD_LENGTH, mini_launcher(app_sources), game_mode, max_tries=MAX_TRIES
    )


@pytest.fixture(name="store")
def store_fixture(
    tmp_path: "pathlib.Path", app_sources: schemas.AppSources
) -> "Iterator[session_store.SessionStore]":
    """Open a session store in `tmp_path`.

    Args:
        tmp_path (pathlib.Path): Pytest's per-test temporary directory.
        app_sources (schemas.AppSources): The sources sessions are rehydrated against.

    Yields:
        session_store.SessionStore: The store, closed after the test.
    """
    opened = session_store.SessionStore(tmp_path / app_state.SESSIONS_DB_FILE, app_sources)
    yield opened
    opened.close()


def test_insert_and_load_round_trip(
    store: session_store.SessionStore, app_sources: schemas.AppSources
) -> None:
    """A stored PLAY session loads back identical, solver state included."""
    session = _new_session(app_sources)
    _ = models.submit_guess(session, decode(min(mini_launcher(app_sources).words)))

    _ = store.insert(session, MAX_SESSIONS)
    loaded = store.load(session.meta.session_uuid)

    assert loaded is not None
    assert loaded.meta == session.meta
    assert loaded.game.word == session.game.word
    assert loaded.game.pool_words == session.game.pool_words
    assert loaded.game.information == session.game.information
    assert loaded.game.letter_extractor == session.game.letter_extractor


def test_round_trip_preserves_populated_letter_extractor(
    test_app_root: "pathlib.Path",
    store: session_store.SessionStore,
    app_sources: schemas.AppSources,
) -> None:
    """The int-keyed letter knowledge of a SOLVE session survives the JSON round trip."""
    build_solver_data(app_sources, test_app_root)
    session = _new_session(app_sources, statics.GameMode.GAME_MODE_SOLVE)
    guess = next(
        word for word in sorted(mini_launcher(app_sources).words) if word != session.game.word
    )
    pattern = statics.pattern_to_emoji(
        computing.compute_pattern(guess=guess, word=session.game.word)
    )
    _ = models.get_guess_stats(session, decode(guess), pattern)
    assert session.game.letter_extractor.incl or session.game.letter_extractor.excl

    _ = store.insert(session, MAX_SESSIONS)
    loaded = store.load(session.meta.session_uuid)

    assert loaded is not None
    assert loaded.game.letter_extractor == session.game.letter_extractor


def test_load_missing_session_returns_none(store: session_store.SessionStore) -> None:
    """An unknown UUID loads as `None`."""
    assert store.load(UNKNOWN_UUID) is None


def test_load_unavailable_language_returns_none(
    tmp_path: "pathlib.Path", store: session_store.SessionStore, app_sources: schemas.AppSources
) -> None:
    """A session whose language is no longer configured loads as `None`."""
    session = _new_session(app_sources)
    _ = store.insert(session, MAX_SESSIONS)
    empty_sources = schemas.AppSources(config=app_sources.config, langs={}, game_modes={})
    store_without_lang = session_store.SessionStore(
        tmp_path / app_state.SESSIONS_DB_FILE, empty_sources
    )

    assert store_without_lang.load(session.meta.session_uuid) is None
    store_without_lang.close()


def test_delete_removes_session(
    store: session_store.SessionStore, app_sources: schemas.AppSources
) -> None:
    """`delete` removes the row."""
    session = _new_session(app_sources)
    _ = store.insert(session, MAX_SESSIONS)

    store.delete(session.meta.session_uuid)

    assert store.count() == 0
    assert store.load(session.meta.session_uuid) is None


def test_delete_expired(store: session_store.SessionStore, app_sources: schemas.AppSources) -> None:
    """A session idle for longer than the TTL is purged."""
    session = _new_session(app_sources)
    session.meta.last_active_timestamp = int(time.time()) - SESSION_TTL_SECONDS
    _ = store.insert(session, MAX_SESSIONS)

    assert store.delete_expired(ttl_seconds=SESSION_TTL_SECONDS) == 1
    assert store.count() == 0


def test_insert_under_capacity_evicts_nothing(
    store: session_store.SessionStore, app_sources: schemas.AppSources
) -> None:
    """With room left, a new session is stored and nothing is evicted."""
    session = _new_session(app_sources)

    assert store.insert(session, MAX_SESSIONS) == 0
    assert store.count() == 1


def test_insert_when_full_evicts_the_least_recently_active(
    store: session_store.SessionStore, app_sources: schemas.AppSources
) -> None:
    """A full store makes room by evicting the session idle the longest, not by refusing."""
    sessions = [_new_session(app_sources) for _ in range(MAX_SESSIONS)]
    idlest = sessions[2]
    idlest.meta.last_active_timestamp -= IDLE_LEAD_SECONDS
    for session in sessions:
        _ = store.insert(session, MAX_SESSIONS)

    newcomer = _new_session(app_sources)
    evicted = store.insert(newcomer, MAX_SESSIONS)

    assert evicted == 1
    assert store.count() == MAX_SESSIONS
    assert store.load(idlest.meta.session_uuid) is None
    assert store.load(newcomer.meta.session_uuid) is not None


def test_insert_never_exceeds_capacity_under_concurrency(
    store: session_store.SessionStore, app_sources: schemas.AppSources
) -> None:
    """Concurrent inserts all succeed, each evicting just enough: the count stays at the cap."""
    barrier = threading.Barrier(THREAD_COUNT)

    def create() -> None:
        """Build a session, wait for every other thread, then insert it."""
        session = _new_session(app_sources)
        _ = barrier.wait()
        _ = store.insert(session, MAX_SESSIONS)

    run_in_threads(create, THREAD_COUNT)

    assert store.count() == MAX_SESSIONS


def test_save_overwrites_existing_session(
    store: session_store.SessionStore, app_sources: schemas.AppSources
) -> None:
    """Saving a loaded, mutated session persists the change."""
    session = _new_session(app_sources)
    _ = store.insert(session, MAX_SESSIONS)
    session.meta.current_tries = 3
    session.meta.guesses = ["crane", "slate"]

    assert store.save(session) is True

    loaded = store.load(session.meta.session_uuid)
    assert loaded is not None
    assert loaded.meta.current_tries == 3
    assert loaded.meta.guesses == ["crane", "slate"]


def test_save_refuses_a_lost_update(
    store: session_store.SessionStore, app_sources: schemas.AppSources
) -> None:
    """Of two requests that loaded the same version, only the first save lands."""
    session = _new_session(app_sources)
    _ = store.insert(session, MAX_SESSIONS)
    first = store.load(session.meta.session_uuid)
    second = store.load(session.meta.session_uuid)
    assert first is not None
    assert second is not None
    first.meta.guesses = ["crane"]
    second.meta.guesses = ["slate"]

    assert store.save(first) is True
    assert store.save(second) is False

    loaded = store.load(session.meta.session_uuid)
    assert loaded is not None
    assert loaded.meta.guesses == ["crane"]


def test_save_can_be_repeated_on_the_same_object(
    store: session_store.SessionStore, app_sources: schemas.AppSources
) -> None:
    """A successful save advances the object's version, so its next save isn't a conflict."""
    session = _new_session(app_sources)
    _ = store.insert(session, MAX_SESSIONS)

    assert store.save(session) is True
    assert store.save(session) is True


def test_save_does_not_resurrect_a_deleted_session(
    store: session_store.SessionStore, app_sources: schemas.AppSources
) -> None:
    """A session deleted (or evicted) while a request held it is not written back."""
    session = _new_session(app_sources)
    _ = store.insert(session, MAX_SESSIONS)
    store.delete(session.meta.session_uuid)

    assert store.save(session) is False
    assert store.count() == 0


def test_opening_a_pre_version_database_adds_the_column(
    tmp_path: "pathlib.Path", app_sources: schemas.AppSources
) -> None:
    """A sessions table created before the lost-update guard is migrated on open."""
    db_path = tmp_path / app_state.SESSIONS_DB_FILE
    with sqlite3.connect(db_path) as legacy:
        _ = legacy.execute("CREATE TABLE sessions (session_uuid TEXT PRIMARY KEY)")
    legacy.close()

    store = session_store.SessionStore(db_path, app_sources)

    columns = {row[1] for row in store.db.execute("PRAGMA table_info(sessions)")}
    assert "version" in columns
    store.close()


def test_load_picks_up_solver_data_built_by_another_worker(
    store: session_store.SessionStore, app_sources: schemas.AppSources
) -> None:
    """Loading refreshes a PLAY-only launcher once its ranking appears on disk."""
    session = _new_session(app_sources)
    _ = store.insert(session, MAX_SESSIONS)
    # Another worker's build: the ranking CSV appears next to the word list.
    built = helpers.LangLauncher(
        app_sources.langs[LANG].path, compute_best_opening=True, word_length=WORD_LENGTH
    )
    assert word_codec.get_data_paths(built.words_file, WORD_LENGTH)[1].exists()

    loaded = store.load(session.meta.session_uuid)

    assert loaded is not None
    assert loaded.game.language_launcher.words_information


def test_load_restores_the_game_without_drawing_a_new_one(
    store: session_store.SessionStore,
    app_sources: schemas.AppSources,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Loading rebuilds the stored game directly: no `reset` (a word-list copy), no INFO log."""
    session = _new_session(app_sources)
    _ = store.insert(session, MAX_SESSIONS)

    def fail_reset(_game: wordle.Wordle) -> None:
        """Stand in for `Wordle.reset`, which loading must not call.

        Args:
            _game (wordle.Wordle): Ignored.
        """
        pytest.fail("load must not reset the game")

    monkeypatch.setattr(wordle.Wordle, "reset", fail_reset)
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=wordle.logger.name):
        loaded = store.load(session.meta.session_uuid)

    assert loaded is not None
    assert loaded.game.word == session.game.word
    assert [
        record
        for record in caplog.records
        if record.name == wordle.logger.name and record.levelno >= logging.INFO
    ] == []


def test_failed_insert_does_not_evict(
    store: session_store.SessionStore, app_sources: schemas.AppSources
) -> None:
    """Eviction and insertion are one transaction: a refused insert evicts nobody."""
    sessions = [_new_session(app_sources) for _ in range(MAX_SESSIONS)]
    for session in sessions:
        _ = store.insert(session, MAX_SESSIONS)

    with pytest.raises(sqlite3.IntegrityError):
        _ = store.insert(sessions[-1], MAX_SESSIONS)  # same UUID: the INSERT fails

    assert store.count() == MAX_SESSIONS
    assert store.load(sessions[0].meta.session_uuid) is not None
