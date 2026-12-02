#!/usr/bin/env python3
"""Tests for `autoWordle.app.precompute_store.PrecomputeJobStore`."""

import sqlite3
from typing import TYPE_CHECKING

import pytest

from autoWordle.app import precompute_store
from autoWordle.modules import statics
from autoWordle.webapp import app_state
from tests.support import claim_job

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator

    from autoWordle.app import precompute_records
    from tests.support import FakeClock

#: The first job requested: it runs.
FIRST = ("en", 5)
#: A second combination: queued behind `FIRST`.
SECOND = ("fr", 6)
#: A third combination: queued behind `SECOND`.
THIRD = ("wordle", 5)
#: Progress a running job reports.
FRACTION = 0.42
#: Time left a running job reports with `FRACTION`.
ETA_SECONDS = 12.3
#: Error recorded for a failed build.
FAILURE = statics.ErrorCode.BUILD_FAILED
#: Past this idle time a running job is stale (`STALE_TIMEOUT_SECONDS` is a strict bound).
STALE_AGE = precompute_store.STALE_TIMEOUT_SECONDS + 1


@pytest.fixture(name="store")
def store_fixture(tmp_path: "pathlib.Path") -> "Iterator[precompute_store.PrecomputeJobStore]":
    """Open an empty job store in `tmp_path`.

    Args:
        tmp_path (pathlib.Path): Pytest's per-test temporary directory.

    Yields:
        precompute_store.PrecomputeJobStore: The store, closed after the test.
    """
    store = precompute_store.PrecomputeJobStore(tmp_path / app_state.PRECOMPUTE_JOBS_DB_FILE)
    yield store
    store.close()


def _job(
    store: precompute_store.PrecomputeJobStore, job: tuple[str, int]
) -> "precompute_records.PrecomputeJobStatus":
    """Read a job that must exist.

    Args:
        store (precompute_store.PrecomputeJobStore): The store.
        job (tuple[str, int]): `(lang, word_length)`.

    Returns:
        precompute_records.PrecomputeJobStatus: Its status.
    """
    status = store.get_status(*job)
    assert status is not None
    return status


def _combo(job: "precompute_records.ClaimedJob | None") -> tuple[str, int] | None:
    """Name a claimed job by its combination (or `None`).

    Args:
        job (precompute_records.ClaimedJob | None): A claim.

    Returns:
        tuple[str, int] | None: `(lang, word_length)`, or `None` without a claim.
    """
    return None if job is None else (job.lang, job.word_length)


def test_first_request_starts_immediately(store: precompute_store.PrecomputeJobStore) -> None:
    """With nothing running, the requester runs the build itself."""
    result = store.request(*FIRST)

    assert (result.status, result.position, result.job is not None) == (
        statics.PrecomputeStatus.RUNNING,
        None,
        True,
    )


def test_duplicate_request_does_not_restart(store: precompute_store.PrecomputeJobStore) -> None:
    """Asking again for a running build joins it instead of starting a second one."""
    _ = store.request(*FIRST)

    result = store.request(*FIRST)

    assert (result.status, result.job is not None) == (statics.PrecomputeStatus.RUNNING, False)


def test_second_different_combo_queues_behind_running_job(
    store: precompute_store.PrecomputeJobStore,
) -> None:
    """One build at a time: another combination waits, first in line."""
    _ = store.request(*FIRST)

    result = store.request(*SECOND)

    assert (result.status, result.position, result.job is not None) == (
        statics.PrecomputeStatus.QUEUED,
        1,
        False,
    )


def test_multiple_queued_jobs_get_increasing_positions(
    store: precompute_store.PrecomputeJobStore,
) -> None:
    """Queued jobs are numbered in request order."""
    _ = store.request(*FIRST)

    second = store.request(*SECOND)
    third = store.request(*THIRD)

    assert (second.position, third.position) == (1, 2)


@pytest.mark.usefixtures("clock")
def test_queue_position_breaks_ties_on_identical_timestamps(
    store: precompute_store.PrecomputeJobStore,
) -> None:
    """Two jobs queued in the same clock tick get distinct positions, in claim order.

    A coarse clock (about 15.6 ms on Windows) used to give both position 1.
    """
    first = claim_job(store, *FIRST)
    _ = store.request(*SECOND)
    _ = store.request(*THIRD)

    assert (_job(store, SECOND).position, _job(store, THIRD).position) == (1, 2)
    assert _combo(store.mark_done(first)) == SECOND


def test_update_progress_and_get_status_round_trip(
    store: precompute_store.PrecomputeJobStore,
) -> None:
    """Reported progress reads back."""
    store.update_progress(claim_job(store, *FIRST), FRACTION, ETA_SECONDS)

    status = _job(store, FIRST)
    assert (status.status, status.fraction_done, status.eta_seconds) == (
        statics.PrecomputeStatus.RUNNING,
        FRACTION,
        ETA_SECONDS,
    )


def test_get_status_missing_job_returns_none(store: precompute_store.PrecomputeJobStore) -> None:
    """A job never requested has no status."""
    assert store.get_status(*FIRST) is None


def test_mark_done_claims_next_queued_job(store: precompute_store.PrecomputeJobStore) -> None:
    """Finishing a job starts the oldest queued one; the rest move up."""
    first = claim_job(store, *FIRST)
    _ = store.request(*SECOND)
    _ = store.request(*THIRD)

    assert _combo(store.mark_done(first)) == SECOND

    assert _job(store, FIRST).status == statics.PrecomputeStatus.DONE
    assert _job(store, SECOND).status == statics.PrecomputeStatus.RUNNING
    assert _job(store, THIRD).position == 1


def test_mark_done_with_empty_queue_returns_none(
    store: precompute_store.PrecomputeJobStore,
) -> None:
    """Nothing queued: nothing to run next."""
    assert store.mark_done(claim_job(store, *FIRST)) is None


def test_mark_failed_records_error_and_dispatches_next(
    store: precompute_store.PrecomputeJobStore,
) -> None:
    """A failed job keeps its error and still hands the queue on."""
    first = claim_job(store, *FIRST)
    _ = store.request(*SECOND)

    assert _combo(store.mark_failed(first, FAILURE)) == SECOND

    failed = _job(store, FIRST)
    assert (failed.status, failed.error) == (statics.PrecomputeStatus.FAILED, "BUILD_FAILED")


def test_stale_running_job_is_reclaimed_by_a_new_request(
    store: precompute_store.PrecomputeJobStore, clock: "FakeClock"
) -> None:
    """A running job whose worker went silent can be restarted by the next request."""
    _ = store.request(*FIRST)
    clock.advance(STALE_AGE)

    result = store.request(*FIRST)

    assert (result.status, result.job is not None) == (statics.PrecomputeStatus.RUNNING, True)


def test_running_job_at_the_stale_limit_is_not_reclaimed(
    store: precompute_store.PrecomputeJobStore, clock: "FakeClock"
) -> None:
    """Exactly `STALE_TIMEOUT_SECONDS` of silence is still alive."""
    _ = store.request(*FIRST)
    clock.advance(precompute_store.STALE_TIMEOUT_SECONDS)

    assert store.request(*FIRST).job is None
    assert store.reclaim_stale_running() is None


def test_reclaim_stale_running_returns_none_when_nothing_stale(
    store: precompute_store.PrecomputeJobStore,
) -> None:
    """A live running job is left alone."""
    _ = store.request(*FIRST)

    assert store.reclaim_stale_running() is None
    assert _job(store, FIRST).status == statics.PrecomputeStatus.RUNNING


def test_reclaim_stale_running_returns_none_when_nothing_running(
    store: precompute_store.PrecomputeJobStore,
) -> None:
    """An empty store has nothing to reclaim."""
    assert store.reclaim_stale_running() is None


def test_reclaim_stale_running_fails_crashed_job_and_promotes_queue(
    store: precompute_store.PrecomputeJobStore, clock: "FakeClock"
) -> None:
    """A crashed worker's job is failed with a reason, and the next queued job promoted.

    A crashed worker never reaches `mark_failed`: without this the queue would
    wait behind it forever.
    """
    _ = store.request(*FIRST)
    _ = store.request(*SECOND)
    clock.advance(STALE_AGE)

    assert _combo(store.reclaim_stale_running()) == SECOND

    failed = _job(store, FIRST)
    assert failed.status == statics.PrecomputeStatus.FAILED
    assert failed.error
    assert _job(store, SECOND).status == statics.PrecomputeStatus.RUNNING


def test_reclaim_stale_running_with_no_queue_just_fails_the_stale_job(
    store: precompute_store.PrecomputeJobStore, clock: "FakeClock"
) -> None:
    """With nothing queued, the stale job is failed and nothing is promoted."""
    _ = store.request(*FIRST)
    clock.advance(STALE_AGE)

    assert store.reclaim_stale_running() is None
    assert _job(store, FIRST).status == statics.PrecomputeStatus.FAILED


def test_get_running_job_ignores_a_stale_one(
    store: precompute_store.PrecomputeJobStore, clock: "FakeClock"
) -> None:
    """A stale running row is no live progress to show a queued client."""
    _ = store.request(*FIRST)
    clock.advance(STALE_AGE)

    assert store.get_running_job() is None


def test_done_job_can_be_requested_again(store: precompute_store.PrecomputeJobStore) -> None:
    """A finished combination can be rebuilt."""
    _ = store.mark_done(claim_job(store, *FIRST))

    result = store.request(*FIRST)

    assert (result.status, result.job is not None) == (statics.PrecomputeStatus.RUNNING, True)


def test_prune_finished_keeps_recent_and_unfinished_jobs(
    store: precompute_store.PrecomputeJobStore, clock: "FakeClock"
) -> None:
    """Only finished jobs at least as old as the retention are deleted."""
    first = claim_job(store, *FIRST)
    _ = store.request(*SECOND)
    _ = store.mark_done(first)
    clock.advance(precompute_store.FINISHED_RETENTION_SECONDS - 1)
    kept = store.prune_finished(precompute_store.FINISHED_RETENTION_SECONDS)
    clock.advance(1)

    pruned = store.prune_finished(precompute_store.FINISHED_RETENTION_SECONDS)

    assert (kept, pruned) == (0, 1)
    assert store.get_status(*FIRST) is None
    assert _job(store, SECOND).status == statics.PrecomputeStatus.RUNNING


def test_a_reclaimed_build_ending_late_neither_revives_nor_hands_on(
    store: precompute_store.PrecomputeJobStore, clock: "FakeClock"
) -> None:
    """A build reclaimed as stale but still alive can't end its job or claim the next one.

    It used to flip its FAILED row to DONE and claim the third job while the second ran:
    two builds at once.
    """
    first = claim_job(store, *FIRST)
    _ = store.request(*SECOND)
    _ = store.request(*THIRD)
    clock.advance(STALE_AGE)
    assert _combo(store.reclaim_stale_running()) == SECOND

    store.update_progress(first, FRACTION, ETA_SECONDS)

    assert store.mark_done(first) is None
    assert _job(store, FIRST).status == statics.PrecomputeStatus.FAILED
    assert _job(store, FIRST).fraction_done == 0.0
    assert _job(store, SECOND).status == statics.PrecomputeStatus.RUNNING
    assert _job(store, THIRD).status == statics.PrecomputeStatus.QUEUED


def test_a_restarted_build_locks_its_presumed_dead_predecessor_out(
    store: precompute_store.PrecomputeJobStore, clock: "FakeClock"
) -> None:
    """Restarting a stale combination gives it a new owner: the old build's reports are dropped."""
    stale = claim_job(store, *FIRST)
    clock.advance(STALE_AGE)
    fresh = claim_job(store, *FIRST)

    store.update_progress(stale, FRACTION, ETA_SECONDS)
    assert store.mark_failed(stale, FAILURE) is None

    restarted = _job(store, FIRST)
    assert (restarted.status, restarted.fraction_done, restarted.error) == (
        statics.PrecomputeStatus.RUNNING,
        0.0,
        "",
    )
    assert store.mark_done(fresh) is None
    assert _job(store, FIRST).status == statics.PrecomputeStatus.DONE


def test_reclaim_fails_every_stale_row_and_keeps_one_build_at_a_time(
    store: precompute_store.PrecomputeJobStore, clock: "FakeClock"
) -> None:
    """Two stale rows (left by two dead workers) are both failed, and one job is promoted."""
    first = claim_job(store, *FIRST)
    _ = store.request(*SECOND)
    _ = store.request(*THIRD)
    _ = store.mark_done(first)  # SECOND now runs...
    clock.advance(STALE_AGE)  # ...and dies.
    _ = claim_job(store, *FIRST)  # FIRST is rebuilt alongside the dead SECOND...
    clock.advance(STALE_AGE)  # ...and dies too.

    assert _combo(store.reclaim_stale_running()) == THIRD
    assert _job(store, FIRST).status == statics.PrecomputeStatus.FAILED
    assert _job(store, SECOND).status == statics.PrecomputeStatus.FAILED


def test_reclaim_promotes_nothing_while_a_live_build_runs(
    store: precompute_store.PrecomputeJobStore, clock: "FakeClock"
) -> None:
    """A stale row next to a live build is failed, but the queue waits for the live one."""
    _ = claim_job(store, *FIRST)
    _ = store.request(*SECOND)
    clock.advance(STALE_AGE)
    _ = claim_job(store, *THIRD)  # FIRST went silent: THIRD takes the free slot.

    assert store.reclaim_stale_running() is None
    assert _job(store, FIRST).status == statics.PrecomputeStatus.FAILED
    assert _job(store, SECOND).status == statics.PrecomputeStatus.QUEUED


def test_an_older_database_gains_the_owner_column(tmp_path: "pathlib.Path") -> None:
    """A job database from before ownership tokens is migrated on open."""
    path = tmp_path / app_state.PRECOMPUTE_JOBS_DB_FILE
    db = sqlite3.connect(path)
    _ = db.execute(
        "CREATE TABLE precompute_jobs (lang TEXT NOT NULL, word_length INTEGER NOT NULL, "
        + "status TEXT NOT NULL, fraction_done REAL NOT NULL DEFAULT 0.0, "
        + "eta_seconds REAL NOT NULL DEFAULT 0.0, error TEXT NOT NULL DEFAULT '', "
        + "created_timestamp REAL NOT NULL, updated_timestamp REAL NOT NULL, "
        + "PRIMARY KEY (lang, word_length))"
    )
    db.close()

    store = precompute_store.PrecomputeJobStore(path)
    try:
        assert store.mark_done(claim_job(store, *FIRST)) is None
    finally:
        store.close()
