#!/usr/bin/env python3
"""End-to-end tests of the solver-data build routes: `/precompute` and its SSE progress stream."""

import asyncio
import logging
import threading
from typing import TYPE_CHECKING

import pytest

from autoWordle.app import precompute_jobs, precompute_store
from autoWordle.modules import helpers, statics
from autoWordle.webapp import app_state, precompute_views
from tests.api_support import new_session, progress_events, request_precompute
from tests.support import (
    LANG,
    OTHER_WORD_LENGTH,
    UNKNOWN_LANG,
    WORD_LENGTH,
    claim_job,
    first_progress_event,
    stall_behind_a_dead_worker,
)

if TYPE_CHECKING:
    from fastapi.testclient import TestClient

    from autoWordle.app import precompute_records, schemas
    from tests.support import FakeClock

#: Raised by the failing build: an internal path the client must never see.
SECRET_PATH_ERROR = r"Permission denied: C:\secret\internal\path\wordle_en.txt"
#: Progress the running job reports while another one waits behind it.
RUNNING_FRACTION = 0.42
#: Time left the running job reports with `RUNNING_FRACTION`.
RUNNING_ETA_SECONDS = 17.0


class _Recorder:
    """Stands in for `precompute_jobs.run_precompute_job`, recording what it was asked to run."""

    def __init__(self, jobs: precompute_store.PrecomputeJobStore | None = None) -> None:
        """Record nothing yet.

        Args:
            jobs (precompute_store.PrecomputeJobStore | None): When given, each job is marked
                done in it, as a real build would end.
        """
        self.jobs: precompute_store.PrecomputeJobStore | None = jobs
        self.calls: list[tuple[str, int]] = []

    def __call__(
        self,
        _app_sources: "schemas.AppSources",
        _job_store: precompute_store.PrecomputeJobStore,
        job: "precompute_records.ClaimedJob",
    ) -> None:
        """Record one scheduled build.

        Args:
            _app_sources (schemas.AppSources): Ignored.
            _job_store (precompute_store.PrecomputeJobStore): Ignored.
            job (precompute_records.ClaimedJob): The job to build.
        """
        self.calls.append((job.lang, job.word_length))
        if self.jobs is not None:
            _ = self.jobs.mark_done(job)


def _failing_launcher(*_args: object, **_kwargs: object) -> helpers.LangLauncher:
    """Stand in for `LangLauncher`, failing like an unreadable word list.

    Args:
        *_args (object): Ignored.
        **_kwargs (object): Ignored.

    Raises:
        PermissionError: Always, with an internal path in its message.
    """
    raise PermissionError(13, SECRET_PATH_ERROR)


def _status(state: "app_state.AppState", word_length: int) -> statics.PrecomputeStatus:
    """Read a mini-list job's status, which must exist.

    Args:
        state (app_state.AppState): The started app's state.
        word_length (int): The job's word length.

    Returns:
        statics.PrecomputeStatus: Its status.
    """
    job = state.jobs.get_status(LANG, word_length)
    assert job is not None
    return job.status


def test_precompute_builds_and_enables_solve_mode(client: "TestClient") -> None:
    """The build runs, its stream ends on `done` at 100%, and SOLVE sessions become possible."""
    body = request_precompute(client)

    events = progress_events(client)

    assert (body["status"], body["job_status"], body["queue_position"]) == (
        "SUCCESS",
        "running",
        None,
    )
    assert [(event["status"], event["fraction_done"]) for event in events] == [("done", 1.0)]
    assert new_session(client, statics.GameMode.GAME_MODE_SOLVE)


def test_precompute_skips_the_job_store_when_data_is_already_built(
    client: "TestClient", state: "app_state.AppState", monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second request for built data answers `done` without touching the job store at all."""
    _ = request_precompute(client)

    def refuse(lang: str, word_length: int) -> "precompute_records.PrecomputeRequestResult":
        """Stand in for the job store's `request`, which must not be reached.

        Args:
            lang (str): Language requested.
            word_length (int): Word length requested.

        Raises:
            AssertionError: Always.
        """
        raise AssertionError(f"job store reached for {lang}/{word_length}")

    monkeypatch.setattr(state.jobs, "request", refuse)

    body = request_precompute(client)

    assert (body["status"], body["job_status"], body["queue_position"]) == ("SUCCESS", "done", None)


def test_duplicate_request_joins_the_running_job(
    client: "TestClient", state: "app_state.AppState", monkeypatch: pytest.MonkeyPatch
) -> None:
    """While a build runs, asking again reports it and schedules no second build."""
    _ = state.jobs.request(LANG, WORD_LENGTH)
    recorder = _Recorder()
    monkeypatch.setattr(precompute_jobs, "run_precompute_job", recorder)

    body = request_precompute(client)

    assert body["job_status"] == "running"
    assert recorder.calls == []


def test_second_combination_queues_behind_the_running_job(
    client: "TestClient", state: "app_state.AppState"
) -> None:
    """Only one build runs at a time: another combination is queued, first in line."""
    _ = state.jobs.request(LANG, WORD_LENGTH)

    body = request_precompute(client, word_length=OTHER_WORD_LENGTH)

    assert (body["job_status"], body["queue_position"]) == ("queued", 1)


def test_failed_build_streams_a_generic_message(
    client: "TestClient", monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed build's error never carries the exception (it can hold internal paths)."""
    monkeypatch.setattr(helpers, "LangLauncher", _failing_launcher)

    _ = request_precompute(client)

    assert progress_events(client) == [
        {
            "status": "failed",
            "fraction_done": 0.0,
            "eta_seconds": 0.0,
            "position": None,
            "error": "BUILD_FAILED",
        }
    ]


def test_precompute_prunes_old_finished_jobs(
    client: "TestClient", state: "app_state.AppState", clock: "FakeClock"
) -> None:
    """Any `/precompute` call deletes the finished jobs older than the retention window."""
    _ = state.jobs.mark_done(claim_job(state.jobs, LANG, OTHER_WORD_LENGTH))
    clock.advance(precompute_store.FINISHED_RETENTION_SECONDS)

    _ = request_precompute(client)

    assert state.jobs.get_status(LANG, OTHER_WORD_LENGTH) is None


def test_precompute_refuses_an_unknown_language(
    client: "TestClient", state: "app_state.AppState"
) -> None:
    """An unknown language is refused with its code, and no job is created."""
    body = request_precompute(client, lang=UNKNOWN_LANG)

    assert (body["status"], body["error"]) == ("ERROR", "UNKNOWN_LANGUAGE")
    assert state.jobs.get_status(UNKNOWN_LANG, WORD_LENGTH) is None


def test_precompute_reclaims_a_stale_job_and_schedules_the_promoted_one(
    client: "TestClient",
    state: "app_state.AppState",
    clock: "FakeClock",
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A crashed worker's job is failed and the job queued behind it is actually started."""
    stall_behind_a_dead_worker(state, clock, running=WORD_LENGTH, queued=OTHER_WORD_LENGTH)
    recorder = _Recorder()
    monkeypatch.setattr(precompute_jobs, "run_precompute_job", recorder)

    _ = request_precompute(client, lang=UNKNOWN_LANG)

    assert recorder.calls == [(LANG, OTHER_WORD_LENGTH)]
    assert _status(state, WORD_LENGTH) == statics.PrecomputeStatus.FAILED
    assert _status(state, OTHER_WORD_LENGTH) == statics.PrecomputeStatus.RUNNING


def test_queued_payload_shows_the_running_job_progress(state: "app_state.AppState") -> None:
    """A queued job's event carries the running job's live progress, not its own placeholders."""
    state.jobs.update_progress(
        claim_job(state.jobs, LANG, WORD_LENGTH), RUNNING_FRACTION, RUNNING_ETA_SECONDS
    )
    _ = state.jobs.request(LANG, OTHER_WORD_LENGTH)
    queued = state.jobs.get_status(LANG, OTHER_WORD_LENGTH)
    assert queued is not None

    payload = precompute_views.progress_payload(queued, state.jobs)

    assert payload == {
        "status": "queued",
        "fraction_done": 0.0,
        "eta_seconds": 0.0,
        "position": 1,
        "error": "",
        "current_job": {
            "lang": LANG,
            "word_length": WORD_LENGTH,
            "fraction_done": RUNNING_FRACTION,
            "eta_seconds": RUNNING_ETA_SECONDS,
        },
    }


@pytest.mark.usefixtures("instant_progress")
def test_progress_streams_queued_then_running_then_done(
    client: "TestClient", state: "app_state.AppState", monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stream follows the job through the queue and ends once it is done."""
    blocker = claim_job(state.jobs, LANG, OTHER_WORD_LENGTH)
    _ = state.jobs.request(LANG, WORD_LENGTH)
    real_get_status = state.jobs.get_status
    handed_on: list[precompute_records.ClaimedJob | None] = []

    def end_blocker() -> None:
        """End the blocking build, which hands the queue on to the streamed job."""
        handed_on.append(state.jobs.mark_done(blocker))

    def end_job() -> None:
        """End the streamed job's build."""
        job = handed_on[0]
        assert job is not None
        _ = state.jobs.mark_done(job)

    # One transition before each poll after the first: the blocker ends, then the job.
    transitions = iter([lambda: None, end_blocker, end_job])

    def scripted_get_status(
        lang: str, word_length: int
    ) -> "precompute_records.PrecomputeJobStatus":
        """Advance the queue one step, then read the job as the stream would.

        Args:
            lang (str): The job's language.
            word_length (int): The job's word length.

        Returns:
            precompute_records.PrecomputeJobStatus: The job after the step.
        """
        _ = next(transitions)()
        job = real_get_status(lang, word_length)
        assert job is not None
        return job

    monkeypatch.setattr(state.jobs, "get_status", scripted_get_status)

    events = progress_events(client)

    assert [event["status"] for event in events] == ["queued", "running", "done"]
    assert events[0]["current_job"]["word_length"] == OTHER_WORD_LENGTH
    assert events[0]["position"] == 1


@pytest.mark.usefixtures("instant_progress")
def test_progress_stream_restarts_a_queue_stuck_behind_a_dead_worker(
    client: "TestClient",
    state: "app_state.AppState",
    clock: "FakeClock",
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An open stream fails the stale job and runs the one queued behind it until done."""
    stall_behind_a_dead_worker(state, clock, running=OTHER_WORD_LENGTH, queued=WORD_LENGTH)
    recorder = _Recorder(state.jobs)
    monkeypatch.setattr(precompute_jobs, "run_precompute_job", recorder)

    events = progress_events(client)

    assert recorder.calls == [(LANG, WORD_LENGTH)]
    # The build runs in another thread: the stream may or may not see it still running first.
    assert {event["status"] for event in events[:-1]} <= {"running"}
    assert events[-1]["status"] == "done"
    assert _status(state, OTHER_WORD_LENGTH) == statics.PrecomputeStatus.FAILED


def test_progress_stream_reports_an_unexpected_failure_as_its_last_event(
    client: "TestClient", state: "app_state.AppState", monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crash mid-stream ends it with an INTERNAL_ERROR event (the response already started)."""
    _ = state.jobs.request(LANG, WORD_LENGTH)

    def crash(lang: str, word_length: int) -> "precompute_records.PrecomputeJobStatus":
        """Stand in for the job lookup, crashing.

        Args:
            lang (str): Language looked up.
            word_length (int): Word length looked up.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError(f"lookup of {lang}/{word_length} crashed")

    monkeypatch.setattr(state.jobs, "get_status", crash)

    assert progress_events(client) == [{"status": "error", "error": "INTERNAL_ERROR"}]


def test_progress_stream_reports_a_job_never_requested(client: "TestClient") -> None:
    """Asking for a job nobody requested ends the stream at once with `not_found`."""
    assert progress_events(client) == [{"status": "not_found"}]


def test_progress_stream_reads_the_store_off_the_event_loop(
    state: "app_state.AppState", monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stream's blocking store reads run in a worker thread, not on the event loop."""
    _ = state.jobs.request(LANG, WORD_LENGTH)
    real_get_status = state.jobs.get_status
    on_the_loop: list[bool] = []

    def recording_get_status(
        lang: str, word_length: int
    ) -> "precompute_records.PrecomputeJobStatus | None":
        """Record whether this runs on the loop's thread, then read the job.

        Args:
            lang (str): The job's language.
            word_length (int): The job's word length.

        Returns:
            precompute_records.PrecomputeJobStatus | None: The job.
        """
        on_the_loop.append(threading.current_thread() is threading.main_thread())
        return real_get_status(lang, word_length)

    monkeypatch.setattr(state.jobs, "get_status", recording_get_status)

    # The loop runs in this (main) thread, unlike the test client's.
    _ = asyncio.run(first_progress_event(state))

    assert on_the_loop == [False]


def test_a_crashing_build_started_by_the_stream_is_logged(
    state: "app_state.AppState",
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A stream-started build that crashes outside its own job handling is logged."""

    def crashing_build(*_args: object) -> None:
        """Stand in for the build, crashing past its own error handling.

        Args:
            *_args (object): Ignored.

        Raises:
            RuntimeError: Always.
        """
        raise RuntimeError(SECRET_PATH_ERROR)

    monkeypatch.setattr(precompute_jobs, "run_precompute_job", crashing_build)

    async def start_and_wait() -> None:
        """Start the build on this loop and wait for it to end."""
        state.start_build(claim_job(state.jobs, LANG, WORD_LENGTH))
        await state.wait_for_builds()

    with caplog.at_level(logging.ERROR, logger=app_state.logger.name):
        asyncio.run(start_and_wait())

    assert [
        record.exc_info is not None
        for record in caplog.records
        if record.name == app_state.logger.name
    ] == [True]
