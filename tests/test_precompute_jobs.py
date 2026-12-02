#!/usr/bin/env python3
"""Tests for `autoWordle.app.precompute_jobs`: requesting builds and running the queue."""

from typing import TYPE_CHECKING

import pytest

from autoWordle.app import precompute_jobs, precompute_store, sources
from autoWordle.modules import statics
from autoWordle.webapp import app_state
from tests.support import (
    LANG,
    OTHER_WORD_LENGTH,
    WORD_LENGTH,
    claim_job,
    mini_launcher,
)

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator

    from autoWordle.app import schemas


@pytest.fixture(name="jobs")
def jobs_fixture(test_app_root: "pathlib.Path") -> "Iterator[precompute_store.PrecomputeJobStore]":
    """Open an empty job store in the test app root.

    Args:
        test_app_root (pathlib.Path): The throwaway app root.

    Yields:
        precompute_store.PrecomputeJobStore: The store, closed after the test.
    """
    store = precompute_store.PrecomputeJobStore(test_app_root / app_state.PRECOMPUTE_JOBS_DB_FILE)
    yield store
    store.close()


def _status(jobs: precompute_store.PrecomputeJobStore, word_length: int) -> tuple[str, str]:
    """Read a mini-list job's status and error, which must exist.

    Args:
        jobs (precompute_store.PrecomputeJobStore): The job store.
        word_length (int): The job's word length.

    Returns:
        tuple[str, str]: `(status, error)`.
    """
    job = jobs.get_status(LANG, word_length)
    assert job is not None
    return job.status.value, job.error


def test_run_hands_the_queue_on_after_a_successful_build(
    app_sources: "schemas.AppSources", jobs: precompute_store.PrecomputeJobStore
) -> None:
    """Once its build is done, the job runs the next queued one in the same thread.

    The queued 6-letter build fails (the mini list has no such word): it is still
    run, and the queue ends with both jobs finished.
    """
    job = claim_job(jobs, LANG, WORD_LENGTH)
    _ = jobs.request(LANG, OTHER_WORD_LENGTH)

    precompute_jobs.run_precompute_job(app_sources, jobs, job)

    assert _status(jobs, WORD_LENGTH) == ("done", "")
    assert _status(jobs, OTHER_WORD_LENGTH) == (
        "failed",
        "BUILD_FAILED",
    )
    assert mini_launcher(app_sources).words_information


def test_run_hands_the_queue_on_after_a_failed_build(
    app_sources: "schemas.AppSources", jobs: precompute_store.PrecomputeJobStore
) -> None:
    """A failed build is marked failed with the generic message, then the queue goes on."""
    job = claim_job(jobs, LANG, OTHER_WORD_LENGTH)
    _ = jobs.request(LANG, WORD_LENGTH)

    precompute_jobs.run_precompute_job(app_sources, jobs, job)

    assert _status(jobs, OTHER_WORD_LENGTH) == (
        "failed",
        "BUILD_FAILED",
    )
    assert _status(jobs, WORD_LENGTH) == ("done", "")
    assert jobs.get_running_job() is None


def test_request_short_circuits_when_the_data_is_already_built(
    app_sources: "schemas.AppSources", jobs: precompute_store.PrecomputeJobStore
) -> None:
    """With the ranking loaded, a request answers `done` and records no job."""
    precompute_jobs.run_precompute_job(app_sources, jobs, claim_job(jobs, LANG, WORD_LENGTH))
    jobs_before = jobs.prune_finished(retention_seconds=0)

    result = precompute_jobs.request_precompute(app_sources, jobs, LANG, WORD_LENGTH)

    assert jobs_before == 1
    assert (result.status, result.position, result.job is not None) == (
        statics.PrecomputeStatus.DONE,
        None,
        False,
    )
    assert jobs.get_status(LANG, WORD_LENGTH) is None


def test_a_build_installs_its_launcher_under_the_refresh_lock(
    app_sources: "schemas.AppSources",
    jobs: precompute_store.PrecomputeJobStore,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The finished build swaps its launcher in while holding the lock refreshes check under."""
    installed_while_locked: list[bool] = []

    class _WatchingLock:
        """Stands in for `sources._REFRESH_LOCK`, noting whether the launcher got installed."""

        def __enter__(self) -> None:
            """Take the lock: nothing installed yet."""
            installed_while_locked.append(False)

        def __exit__(self, *_exc: object) -> None:
            """Release it, noting whether the ranked launcher is in place now.

            Args:
                *_exc (object): Ignored exception details.
            """
            installed_while_locked[-1] = bool(mini_launcher(app_sources).words_information)

    monkeypatch.setattr(sources, "_REFRESH_LOCK", _WatchingLock())

    precompute_jobs.run_precompute_job(app_sources, jobs, claim_job(jobs, LANG, WORD_LENGTH))

    assert installed_while_locked == [True]
