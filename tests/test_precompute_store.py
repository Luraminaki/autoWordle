#!/usr/bin/env python3
"""Tests for `autoWordle.app.precompute_store.PrecomputeJobStore`."""

from typing import TYPE_CHECKING

import pytest

from autoWordle.app import precompute_store
from autoWordle.modules import statics
from autoWordle.webapp import app_state

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator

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
FAILURE = "boom"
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
) -> precompute_store.PrecomputeJobStatus:
    """Read a job that must exist.

    Args:
        store (precompute_store.PrecomputeJobStore): The store.
        job (tuple[str, int]): `(lang, word_length)`.

    Returns:
        precompute_store.PrecomputeJobStatus: Its status.
    """
    status = store.get_status(*job)
    assert status is not None
    return status


def test_first_request_starts_immediately(store: precompute_store.PrecomputeJobStore) -> None:
    """With nothing running, the requester runs the build itself."""
    result = store.request(*FIRST)

    assert (result.status, result.position, result.should_start) == (
        statics.PrecomputeStatus.RUNNING,
        None,
        True,
    )


def test_duplicate_request_does_not_restart(store: precompute_store.PrecomputeJobStore) -> None:
    """Asking again for a running build joins it instead of starting a second one."""
    _ = store.request(*FIRST)

    result = store.request(*FIRST)

    assert (result.status, result.should_start) == (statics.PrecomputeStatus.RUNNING, False)


def test_second_different_combo_queues_behind_running_job(
    store: precompute_store.PrecomputeJobStore,
) -> None:
    """One build at a time: another combination waits, first in line."""
    _ = store.request(*FIRST)

    result = store.request(*SECOND)

    assert (result.status, result.position, result.should_start) == (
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
    _ = store.request(*FIRST)
    _ = store.request(*SECOND)
    _ = store.request(*THIRD)

    assert (_job(store, SECOND).position, _job(store, THIRD).position) == (1, 2)
    assert store.mark_done(*FIRST) == SECOND


def test_update_progress_and_get_status_round_trip(
    store: precompute_store.PrecomputeJobStore,
) -> None:
    """Reported progress reads back."""
    _ = store.request(*FIRST)

    store.update_progress(*FIRST, FRACTION, ETA_SECONDS)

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
    _ = store.request(*FIRST)
    _ = store.request(*SECOND)
    _ = store.request(*THIRD)

    assert store.mark_done(*FIRST) == SECOND

    assert _job(store, FIRST).status == statics.PrecomputeStatus.DONE
    assert _job(store, SECOND).status == statics.PrecomputeStatus.RUNNING
    assert _job(store, THIRD).position == 1


def test_mark_done_with_empty_queue_returns_none(
    store: precompute_store.PrecomputeJobStore,
) -> None:
    """Nothing queued: nothing to run next."""
    _ = store.request(*FIRST)

    assert store.mark_done(*FIRST) is None


def test_mark_failed_records_error_and_dispatches_next(
    store: precompute_store.PrecomputeJobStore,
) -> None:
    """A failed job keeps its error and still hands the queue on."""
    _ = store.request(*FIRST)
    _ = store.request(*SECOND)

    assert store.mark_failed(*FIRST, FAILURE) == SECOND

    failed = _job(store, FIRST)
    assert (failed.status, failed.error) == (statics.PrecomputeStatus.FAILED, FAILURE)


def test_stale_running_job_is_reclaimed_by_a_new_request(
    store: precompute_store.PrecomputeJobStore, clock: "FakeClock"
) -> None:
    """A running job whose worker went silent can be restarted by the next request."""
    _ = store.request(*FIRST)
    clock.advance(STALE_AGE)

    result = store.request(*FIRST)

    assert (result.status, result.should_start) == (statics.PrecomputeStatus.RUNNING, True)


def test_running_job_at_the_stale_limit_is_not_reclaimed(
    store: precompute_store.PrecomputeJobStore, clock: "FakeClock"
) -> None:
    """Exactly `STALE_TIMEOUT_SECONDS` of silence is still alive."""
    _ = store.request(*FIRST)
    clock.advance(precompute_store.STALE_TIMEOUT_SECONDS)

    assert store.request(*FIRST).should_start is False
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

    assert store.reclaim_stale_running() == SECOND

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
    _ = store.request(*FIRST)
    _ = store.mark_done(*FIRST)

    result = store.request(*FIRST)

    assert (result.status, result.should_start) == (statics.PrecomputeStatus.RUNNING, True)


def test_prune_finished_keeps_recent_and_unfinished_jobs(
    store: precompute_store.PrecomputeJobStore, clock: "FakeClock"
) -> None:
    """Only finished jobs at least as old as the retention are deleted."""
    _ = store.request(*FIRST)
    _ = store.request(*SECOND)
    _ = store.mark_done(*FIRST)
    clock.advance(precompute_store.FINISHED_RETENTION_SECONDS - 1)
    kept = store.prune_finished(precompute_store.FINISHED_RETENTION_SECONDS)
    clock.advance(1)

    pruned = store.prune_finished(precompute_store.FINISHED_RETENTION_SECONDS)

    assert (kept, pruned) == (0, 1)
    assert store.get_status(*FIRST) is None
    assert _job(store, SECOND).status == statics.PrecomputeStatus.RUNNING
