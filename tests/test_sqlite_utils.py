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


def test_transaction_commits_the_block(tmp_path: "pathlib.Path") -> None:
    """Writes made inside the block are kept."""
    db = sqlite_utils.open_connection(str(tmp_path / "t.sqlite"))
    _ = db.execute("CREATE TABLE t (x INTEGER)")

    with sqlite_utils.transaction(db):
        _ = db.execute("INSERT INTO t VALUES (1)")

    assert db.execute("SELECT x FROM t").fetchall() == [(1,)]
    db.close()


def test_transaction_rolls_back_every_write_on_error(tmp_path: "pathlib.Path") -> None:
    """A failure inside the block undoes all of its writes, then propagates."""
    db = sqlite_utils.open_connection(str(tmp_path / "t.sqlite"))
    _ = db.execute("CREATE TABLE t (x INTEGER)")

    with pytest.raises(InjectedError), sqlite_utils.transaction(db):
        _ = db.execute("INSERT INTO t VALUES (1)")
        raise InjectedError

    assert db.execute("SELECT x FROM t").fetchall() == []
    db.close()


def test_mark_done_is_undone_when_handing_the_queue_on_fails(
    tmp_path: "pathlib.Path", monkeypatch: pytest.MonkeyPatch
) -> None:
    """Marking a job done and claiming the next one is all-or-nothing."""
    store = precompute_store.PrecomputeJobStore(tmp_path / app_state.PRECOMPUTE_JOBS_DB_FILE)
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
    store.close()


def test_cache_batch_is_all_or_nothing(tmp_path: "pathlib.Path") -> None:
    """A batch failing on one pattern leaves none of its rows behind."""
    cache = compendium_cache.CacheDB(tmp_path / "cache.sqlite", [KNOWN_PATTERN])

    saved = cache.add_entries_batch({KNOWN_PATTERN: ENTRIES, MISSING_PATTERN: ENTRIES})

    assert saved is False
    assert [cache.get_words_for_guess(KNOWN_PATTERN, guess) for guess in ENTRIES[0]] == [[], []]
    cache.close()
