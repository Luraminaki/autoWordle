#!/usr/bin/env python3
"""Tests for `autoWordle.modules.sqlite_utils` and the stores relying on its transactions."""

from typing import TYPE_CHECKING

import pytest

from autoWordle.app import precompute_store
from autoWordle.legacy import compendium_cache
from autoWordle.modules import sqlite_utils, statics
from autoWordle.webapp import app_state
from tests.support import WORD_LENGTH, claim_job

if TYPE_CHECKING:
    import pathlib
    import sqlite3
    from collections.abc import Iterator


#: File name of the scratch database the transaction tests write to.
SCRATCH_DB_FILE = "scratch.sqlite"
#: File name of the compendium cache the batch test writes to.
CACHE_DB_FILE = "cache.sqlite"
#: A language stem for job-store rows.
LANG = "en"
#: Word length of the job queued behind it.
QUEUED_LENGTH = 6
#: A pattern code that has a table in the test cache.
KNOWN_PATTERN = 11111
#: A pattern code with no table: inserting under it fails.
MISSING_PATTERN = 22222
#: Packed guess/target words inserted under `KNOWN_PATTERN`.
ENTRIES = ([101, 102], [201, 202])


class InjectedError(RuntimeError):
    """Raised on purpose inside a transaction."""


@pytest.fixture(name="db")
def db_fixture(tmp_path: "pathlib.Path") -> "Iterator[sqlite3.Connection]":
    """Open a scratch database holding one empty table `t`.

    Args:
        tmp_path (pathlib.Path): Pytest's per-test temporary directory.

    Yields:
        sqlite3.Connection: The connection, closed after the test whatever its outcome.
    """
    db = sqlite_utils.open_connection(str(tmp_path / SCRATCH_DB_FILE))
    _ = db.execute("CREATE TABLE t (x INTEGER)")
    yield db
    db.close()


@pytest.fixture(name="store")
def store_fixture(tmp_path: "pathlib.Path") -> "Iterator[precompute_store.PrecomputeJobStore]":
    """Open an empty job store.

    Args:
        tmp_path (pathlib.Path): Pytest's per-test temporary directory.

    Yields:
        precompute_store.PrecomputeJobStore: The store, closed after the test.
    """
    store = precompute_store.PrecomputeJobStore(tmp_path / app_state.PRECOMPUTE_JOBS_DB_FILE)
    yield store
    store.close()


@pytest.fixture(name="cache")
def cache_fixture(tmp_path: "pathlib.Path") -> "Iterator[compendium_cache.CacheDB]":
    """Open a compendium cache with a table for `KNOWN_PATTERN` only.

    Args:
        tmp_path (pathlib.Path): Pytest's per-test temporary directory.

    Yields:
        compendium_cache.CacheDB: The cache, closed after the test.
    """
    cache = compendium_cache.CacheDB(tmp_path / CACHE_DB_FILE, [KNOWN_PATTERN])
    yield cache
    cache.close()


def test_transaction_commits_the_block(db: "sqlite3.Connection") -> None:
    """Writes made inside the block are kept."""
    with sqlite_utils.transaction(db):
        _ = db.execute("INSERT INTO t VALUES (1)")

    assert db.execute("SELECT x FROM t").fetchall() == [(1,)]


def test_transaction_rolls_back_every_write_on_error(db: "sqlite3.Connection") -> None:
    """A failure inside the block undoes all of its writes, then propagates."""
    with pytest.raises(InjectedError), sqlite_utils.transaction(db):
        _ = db.execute("INSERT INTO t VALUES (1)")
        raise InjectedError

    assert db.execute("SELECT x FROM t").fetchall() == []


def test_mark_done_is_undone_when_handing_the_queue_on_fails(
    store: precompute_store.PrecomputeJobStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Marking a job done and claiming the next one is all-or-nothing."""
    job = claim_job(store, LANG, WORD_LENGTH)
    _ = store.request(LANG, QUEUED_LENGTH)

    def fail_claim() -> None:
        """Stand in for the queue hand-off, failing after the job was marked done.

        Raises:
            InjectedError: Always.
        """
        raise InjectedError

    # The private hand-off step is replaced on purpose: no public input makes it fail
    # between the two writes this test needs to see rolled back together.
    monkeypatch.setattr(store, "_claim_next_queued", fail_claim)
    with pytest.raises(InjectedError):
        _ = store.mark_done(job)

    status = store.get_status(LANG, WORD_LENGTH)
    assert status is not None
    assert status.status == statics.PrecomputeStatus.RUNNING


def test_cache_batch_is_all_or_nothing(cache: compendium_cache.CacheDB) -> None:
    """A batch failing on one pattern leaves none of its rows behind."""
    saved = cache.add_entries_batch({KNOWN_PATTERN: ENTRIES, MISSING_PATTERN: ENTRIES})

    assert saved is False
    assert [cache.get_words_for_guess(KNOWN_PATTERN, guess) for guess in ENTRIES[0]] == [[], []]
