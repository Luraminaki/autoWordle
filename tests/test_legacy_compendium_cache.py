#!/usr/bin/env python3
"""Tests for `autoWordle.legacy.compendium_cache.CacheDB`.

Includes the regression test for the pragma bug where `journal_mode`,
`synchronous` and `locking_mode` were "restored" to invalid values SQLite
silently ignored, leaving the connection in unsafe, exclusive mode for good.
"""

import sqlite3
from typing import TYPE_CHECKING

import pytest

from autoWordle.legacy import compendium_cache
from tests.support import run_in_threads

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator

#: A packed pattern the test caches have a table for.
PATTERN = 111
#: Another packed pattern with a table.
OTHER_PATTERN = 222
#: A packed pattern without a table (never occurred in the source pool).
NO_TABLE_PATTERN = 999
#: A packed guess word.
GUESS_A = 1
#: Another packed guess word.
GUESS_B = 2
#: A packed guess recorded under no pattern.
UNKNOWN_GUESS = 42
#: `PRAGMA synchronous` value OFF (a bulk build: speed over durability).
SYNCHRONOUS_OFF = 0
#: `PRAGMA synchronous` value NORMAL (a connection serving reads).
SYNCHRONOUS_NORMAL = 1
#: Connections racing to open the same cache.
THREAD_COUNT = 20


@pytest.fixture(name="db_path")
def db_path_fixture(tmp_path: "pathlib.Path") -> "pathlib.Path":
    """Choose where the test cache lives.

    Args:
        tmp_path (pathlib.Path): Pytest's per-test temporary directory.

    Returns:
        pathlib.Path: The cache file (not created yet).
    """
    return tmp_path / "cache.sqlite"


@pytest.fixture(name="cache")
def cache_fixture(db_path: "pathlib.Path") -> "Iterator[compendium_cache.CacheDB]":
    """Open a build-mode cache with tables for `PATTERN` and `OTHER_PATTERN`.

    Args:
        db_path (pathlib.Path): Where it lives.

    Yields:
        compendium_cache.CacheDB: The cache, closed after the test.
    """
    cache = compendium_cache.CacheDB(db_path, patterns=[PATTERN, OTHER_PATTERN], build_mode=True)
    yield cache
    cache.close()


def _build_one_pair(db_path: "pathlib.Path") -> None:
    """Build and close a cache holding `GUESS_A -> 10` under `PATTERN`.

    Args:
        db_path (pathlib.Path): Where the cache goes.
    """
    cache = compendium_cache.CacheDB(db_path, patterns=[PATTERN], build_mode=True)
    assert cache.add_entries(PATTERN, guess=[GUESS_A], word=[10])
    cache.close()


def test_get_words_for_guess_filters_by_guess(cache: compendium_cache.CacheDB) -> None:
    """Two guesses share a pattern: each gets only its own targets back."""
    assert cache.add_entries(PATTERN, guess=[GUESS_A, GUESS_A, GUESS_B], word=[10, 20, 30])

    assert sorted(cache.get_words_for_guess(PATTERN, GUESS_A)) == [10, 20]
    assert cache.get_words_for_guess(PATTERN, GUESS_B) == [30]


def test_get_words_for_guess_missing_pattern_or_guess_returns_empty(
    cache: compendium_cache.CacheDB,
) -> None:
    """A pattern without a table, or a guess without rows, finds nothing (no error)."""
    assert cache.add_entries(PATTERN, guess=[GUESS_A], word=[10])

    assert cache.get_words_for_guess(NO_TABLE_PATTERN, GUESS_A) == []
    assert cache.get_words_for_guess(PATTERN, UNKNOWN_GUESS) == []


def test_get_words_for_guess_raises_a_database_failure(cache: compendium_cache.CacheDB) -> None:
    """A failing lookup raises instead of answering "no match" (an empty narrowing)."""
    assert cache.add_entries(PATTERN, guess=[GUESS_A], word=[10])
    cache.close()

    with pytest.raises(sqlite3.ProgrammingError):
        _ = cache.get_words_for_guess(PATTERN, GUESS_A)


def test_add_entries_rejects_mismatched_lengths(cache: compendium_cache.CacheDB) -> None:
    """Misaligned or empty guess/word lists are refused."""
    assert cache.add_entries(PATTERN, guess=[GUESS_A, GUESS_B], word=[10]) is False
    assert cache.add_entries(PATTERN, guess=[], word=[]) is False


def test_add_entries_batch_writes_every_pattern(cache: compendium_cache.CacheDB) -> None:
    """One batch fills several patterns' tables."""
    assert cache.add_entries_batch(
        {PATTERN: ([GUESS_A, GUESS_A], [10, 20]), OTHER_PATTERN: ([GUESS_B], [40])}
    )

    assert sorted(cache.get_words_for_guess(PATTERN, GUESS_A)) == [10, 20]
    assert cache.get_words_for_guess(OTHER_PATTERN, GUESS_B) == [40]


def test_add_entries_batch_skips_mismatched_pattern_but_writes_others(
    cache: compendium_cache.CacheDB,
) -> None:
    """A misaligned entry is skipped without failing the rest of the batch."""
    assert cache.add_entries_batch(
        {PATTERN: ([GUESS_A, GUESS_B], [10]), OTHER_PATTERN: ([GUESS_B], [40])}
    )

    assert cache.get_words_for_guess(PATTERN, GUESS_A) == []
    assert cache.get_words_for_guess(OTHER_PATTERN, GUESS_B) == [40]


def test_reopening_existing_cache_preserves_data(db_path: "pathlib.Path") -> None:
    """A built cache reopened without patterns still serves its rows."""
    _build_one_pair(db_path)

    reopened = compendium_cache.CacheDB(db_path)

    assert reopened.get_words_for_guess(PATTERN, GUESS_A) == [10]
    reopened.close()


def test_build_mode_pragmas_are_valid_and_stick(cache: compendium_cache.CacheDB) -> None:
    """After a write, a build connection still reports real journal/sync values (OFF/OFF)."""
    assert cache.add_entries(PATTERN, guess=[GUESS_A], word=[10])

    journal_mode = cache.db.execute("PRAGMA journal_mode").fetchone()[0]
    synchronous = cache.db.execute("PRAGMA synchronous").fetchone()[0]

    assert (journal_mode.lower(), synchronous) == ("off", SYNCHRONOUS_OFF)


def test_read_mode_uses_wal_and_normal_synchronous(db_path: "pathlib.Path") -> None:
    """A read connection uses WAL and NORMAL sync, and serves the rows."""
    _build_one_pair(db_path)

    read_cache = compendium_cache.CacheDB(db_path, build_mode=False)

    journal_mode = read_cache.db.execute("PRAGMA journal_mode").fetchone()[0]
    synchronous = read_cache.db.execute("PRAGMA synchronous").fetchone()[0]
    assert (journal_mode.lower(), synchronous) == ("wal", SYNCHRONOUS_NORMAL)
    assert read_cache.get_words_for_guess(PATTERN, GUESS_A) == [10]
    read_cache.close()


def test_concurrent_open_of_already_open_cache_does_not_raise(db_path: "pathlib.Path") -> None:
    """Many connections opening an open cache wait for the lock instead of failing.

    `busy_timeout` used to be set after `journal_mode`, so a second connection
    could hit "database is locked" at once (seen on an on-demand rebuild racing
    the live launcher's connection).
    """
    _build_one_pair(db_path)
    first = compendium_cache.CacheDB(db_path, build_mode=False)
    errors: list[sqlite3.Error] = []

    def open_second() -> None:
        """Open and close another connection, recording a "database is locked" failure."""
        try:
            compendium_cache.CacheDB(db_path, build_mode=False).close()
        except sqlite3.Error as err:  # the failure under test, collected for the assertion
            errors.append(err)

    run_in_threads(open_second, THREAD_COUNT)
    first.close()

    assert errors == []
