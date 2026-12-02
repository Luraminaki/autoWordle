#!/usr/bin/env python3
"""FastAPI routes building solver data: trigger a precompute job, stream its progress.

Shares `api_views`' rate limits and helpers, and its injected
`app_state.AppState`. `precompute` is a plain `def` (run in FastAPI's thread
pool); the SSE stream is `async`.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import asyncio
import json
import logging
from typing import TYPE_CHECKING, Annotated, NotRequired, TypedDict

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from fastapi.responses import StreamingResponse

from autoWordle.app import precompute_jobs, precompute_records, precompute_store
from autoWordle.modules import statics
from autoWordle.webapp import api_schemas, api_views, app_state

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

logger = logging.getLogger(__name__)

#: Server-side poll interval for the SSE progress stream below - the client
#: never polls (a single long-lived EventSource connection), this is only how
#: often the generator re-reads the shared, multi-worker-safe job store.
PROGRESS_POLL_INTERVAL_SECONDS = 1.0

#: Stream `status` for a job never requested (not a `PrecomputeStatus`; `precompute.js` mirrors it).
SSE_JOB_NOT_FOUND = "not_found"
#: Stream `status` when the stream itself failed or was refused (`precompute.js` mirrors it).
SSE_STREAM_ERROR = "error"


class CurrentJobPayload(TypedDict):
    """The running build, as a queued job's event shows it."""

    lang: str
    word_length: int
    fraction_done: float
    eta_seconds: float


class ProgressPayload(TypedDict):
    """One progress event of a job."""

    status: str
    fraction_done: float
    eta_seconds: float
    position: int | None
    error: str
    # Only for a queued job: the build it waits behind, if one runs.
    current_job: NotRequired[CurrentJobPayload | None]


class StreamEndPayload(TypedDict):
    """The last event of a stream that can't report a job (see the `SSE_*` statuses)."""

    status: str
    error: NotRequired[str]


route = APIRouter(
    prefix="/api/app", tags=["Precompute"], dependencies=[Depends(api_views.rate_limit_default)]
)


@route.post("/precompute", dependencies=[Depends(api_views.rate_limit_precompute)])
def precompute(
    request: api_schemas.PrecomputeRequest,
    background_tasks: BackgroundTasks,
    state: api_views.StateDep,
) -> api_schemas.PrecomputeResponse:
    """Trigger (or join) an exhaustive-data build for a language/word length.

    Returns immediately - the claimed `job` in the underlying job-store result
    decides whether *this* request is the one that actually schedules the
    build as a background task (seconds, or minutes with `use_compendium`); a duplicate
    request for the same, already-running/queued combination just reports
    its current status instead of starting a second one.

    Args:
        request (api_schemas.PrecomputeRequest): Language and word length to build.
        background_tasks (BackgroundTasks): Where the build is scheduled.
        state (app_state.AppState): The application state.

    Returns:
        api_schemas.PrecomputeResponse: The job's status and queue position, or the refusal.
    """
    response_type = api_schemas.PrecomputeResponse
    if not api_views.word_length_allowed(state.app_sources.config, request.word_length):
        return api_views.error_response(response_type, statics.ErrorCode.WORD_LENGTH_OUT_OF_RANGE)

    # Lazily purge finished job rows, or they accumulate forever.
    _ = state.jobs.prune_finished(precompute_store.FINISHED_RETENTION_SECONDS)

    # A crashed worker never marks its own job failed - opportunistically
    # detect and reclaim that here too (not just from the SSE loop below),
    # so a queue stuck behind a dead worker gets a chance to recover even
    # if nobody has an active /precompute_progress connection open.
    promoted = state.jobs.reclaim_stale_running()
    if promoted is not None:
        background_tasks.add_task(
            precompute_jobs.run_precompute_job, state.app_sources, state.jobs, promoted
        )

    lang = request.lang.lower()
    if lang not in state.app_sources.langs:
        return api_views.error_response(response_type, statics.ErrorCode.UNKNOWN_LANGUAGE)

    result = precompute_jobs.request_precompute(
        state.app_sources, state.jobs, lang, request.word_length
    )

    if result.job is not None:
        background_tasks.add_task(
            precompute_jobs.run_precompute_job, state.app_sources, state.jobs, result.job
        )
    return response_type(
        status=statics.StatusFunction.SUCCESS,
        job_status=result.status,
        queue_position=result.position,
    )


def progress_payload(
    job: precompute_records.PrecomputeJobStatus, jobs: precompute_store.PrecomputeJobStore
) -> ProgressPayload:
    """Build one SSE payload for a job's current status.

    Split out from the generator below so it's a plain function a test can
    call directly with a synthetic `job`, instead of only being reachable by
    fully draining a live SSE stream - which, for a job that's QUEUED and
    never resolves, never terminates.

    Args:
        job (precompute_records.PrecomputeJobStatus): The job to describe.
        jobs (precompute_store.PrecomputeJobStore): The job store, for the running job.

    Returns:
        ProgressPayload: JSON-serializable payload for this job's SSE event.
    """
    payload: ProgressPayload = {
        "status": job.status.value,
        "fraction_done": job.fraction_done,
        "eta_seconds": job.eta_seconds,
        "position": job.position,
        "error": job.error,
    }

    # A queued job's own fraction_done/eta_seconds are meaningless
    # placeholders (nothing updates them until it starts running) - surface
    # whichever job *is* currently running instead, so a queued caller sees
    # real, live progress rather than a static screen indistinguishable from
    # a hang.
    if job.status == statics.PrecomputeStatus.QUEUED:
        running = jobs.get_running_job()
        payload["current_job"] = (
            {
                "lang": running.lang,
                "word_length": running.word_length,
                "fraction_done": running.fraction_done,
                "eta_seconds": running.eta_seconds,
            }
            if running
            else None
        )

    return payload


def _sse_event(payload: ProgressPayload | StreamEndPayload) -> str:
    """Format one Server-Sent Events message.

    Args:
        payload (ProgressPayload | StreamEndPayload): JSON-serializable event data.

    Returns:
        str: The `data:` line and its blank-line terminator.
    """
    return f"data: {json.dumps(payload)}\n\n"


async def _progress_events(
    state: app_state.AppState, lang: str, word_length: int
) -> "AsyncIterator[str]":
    """Yield a job's progress events until it finishes.

    Args:
        state (app_state.AppState): The application state.
        lang (str): Language stem, lowercased.
        word_length (int): Word length.

    Yields:
        str: One SSE message per poll.
    """
    # The store's calls block (SQLite, its lock): they run in a worker thread, so
    # a slow disk never stalls the event loop serving every other request.
    while True:
        # See PrecomputeJobStore.reclaim_stale_running's docstring - this store
        # can detect a crashed worker's abandoned job but can't run anything
        # itself, so any open SSE connection is what restarts a stuck queue.
        promoted = await asyncio.to_thread(state.jobs.reclaim_stale_running)
        if promoted is not None:
            state.start_build(promoted)

        job = await asyncio.to_thread(state.jobs.get_status, lang, word_length)
        if job is None:
            yield _sse_event({"status": SSE_JOB_NOT_FOUND})
            return

        yield _sse_event(await asyncio.to_thread(progress_payload, job, state.jobs))
        if job.status in (statics.PrecomputeStatus.DONE, statics.PrecomputeStatus.FAILED):
            return

        await asyncio.sleep(PROGRESS_POLL_INTERVAL_SECONDS)


async def _guarded_events(events: "AsyncIterator[str]") -> "AsyncIterator[str]":
    """Relay `events`, turning an unexpected failure into a final error event.

    Args:
        events (AsyncIterator[str]): The stream to relay.

    Yields:
        str: The relayed messages, then an error event if `events` failed.
    """
    try:
        async for event in events:
            yield event
    # The response has already started streaming, so the app's exception
    # handler can no longer answer: the stream itself must tell the client.
    except Exception:  # pylint: disable=broad-exception-caught  # see the comment above
        logger.exception("Precompute progress stream failed")
        yield _sse_event({"status": SSE_STREAM_ERROR, "error": statics.ErrorCode.INTERNAL_ERROR})


async def _single_event(payload: StreamEndPayload) -> "AsyncIterator[str]":
    """Yield one SSE message, for a stream refused up front.

    Args:
        payload (StreamEndPayload): JSON-serializable event data.

    Yields:
        str: The message.
    """
    yield _sse_event(payload)


@route.get("/precompute_progress")
async def precompute_progress(
    lang: Annotated[str, Query(min_length=1, max_length=api_schemas.MAX_LANG_LENGTH)],
    word_length: int,
    state: api_views.StateDep,
) -> StreamingResponse:
    """Stream live progress for a precompute job via Server-Sent Events until it finishes.

    The client holds a single `EventSource` connection and never polls;
    the polling happens server-side against the shared, multi-worker-safe
    job store (see `precompute_store`'s module docstring) to feed this stream.

    Args:
        lang (str): Language stem.
        word_length (int): Word length.
        state (app_state.AppState): The application state.

    Returns:
        StreamingResponse: The `text/event-stream` of progress events.
    """
    if not api_views.word_length_allowed(state.app_sources.config, word_length):
        refused: StreamEndPayload = {
            "status": SSE_STREAM_ERROR,
            "error": statics.ErrorCode.WORD_LENGTH_OUT_OF_RANGE,
        }
        return StreamingResponse(_single_event(refused), media_type="text/event-stream")

    events = _guarded_events(_progress_events(state, lang.lower(), word_length))
    return StreamingResponse(events, media_type="text/event-stream")
