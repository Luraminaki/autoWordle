#!/usr/bin/env python3
"""Precompute job orchestration: request an exhaustive-data build, then run the queue.

The job *state* (progress, queue, mutual exclusion) lives in
`precompute_store.PrecomputeJobStore`; this module decides when a build is
needed and runs it, swapping the freshly built `LangLauncher` into the shared
`schemas.AppSources`.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import functools
import logging

from autoWordle.app import precompute_store, schemas, sources
from autoWordle.modules import helpers, statics

logger = logging.getLogger(__name__)


class PrecomputeNotAllowedError(ValueError):
    """Raised when a precompute build is requested for an unknown language."""


# Client-facing message for a precompute build failure - the real exception
# (which can include internal file paths, e.g. a PermissionError's repr) is
# logged server-side via `logger.exception` instead, same policy as the
# `INTERNAL_ERROR` code the API returns for unexpected route failures.
PRECOMPUTE_FAILURE_MESSAGE = "Build failed - see server logs for details"


def request_precompute(
    app_sources: schemas.AppSources,
    job_store: precompute_store.PrecomputeJobStore,
    lang: str,
    word_length: int,
) -> precompute_store.PrecomputeRequestResult:
    """Request an exhaustive-data build for `lang`/`word_length`.

    Only validates that `lang` is known - the actual build (in
    `run_precompute_job`) re-reads `app_sources` itself once it actually
    runs, since a queued request might sit for a while before that happens.

    Short-circuits before ever touching `job_store` if `lang`/`word_length`
    already has real exhaustive data loaded. Without this, a request for an
    already-complete combination would still fall through to
    `job_store.request`, which treats a `done` row as reclaimable the same
    as a `failed` one - triggering a pointless (if cheap, since
    `LangLauncher` itself skips recomputing when its sidecar files already
    exist) `running -> done` cycle. The normal UI never causes this (the
    "Build solver data" button is hidden once data is available), but a
    direct API caller could otherwise hit it.

    Args:
        app_sources (schemas.AppSources): Assembled application sources.
        job_store (precompute_store.PrecomputeJobStore): Precompute job store.
        lang (str): Language stem.
        word_length (int): Word length to precompute.

    Returns:
        precompute_store.PrecomputeRequestResult: Current status/queue
        position, and whether the caller should run the build itself.

    Raises:
        PrecomputeNotAllowedError: If `lang` isn't a known language.
    """
    if lang not in app_sources.langs:
        raise PrecomputeNotAllowedError(f"Unknown language {lang!r}")

    # Checks (and refreshes, if another worker finished this build since
    # app_sources was last touched) the live state instead of reading
    # app_sources.langs[...] directly - see refresh_lang_launcher_if_stale.
    lang_launcher = sources.refresh_lang_launcher_if_stale(app_sources, lang, word_length)
    if lang_launcher is not None and lang_launcher.words_information:
        return precompute_store.PrecomputeRequestResult(
            status=statics.PrecomputeStatus.DONE, position=None, should_start=False
        )

    return job_store.request(lang, word_length)


def _build(
    app_sources: schemas.AppSources,
    job_store: precompute_store.PrecomputeJobStore,
    lang: str,
    word_length: int,
) -> None:
    """Build exhaustive data for one `(lang, word_length)` and swap it into `app_sources`.

    Args:
        app_sources (schemas.AppSources): Shared application sources, updated in place.
        job_store (precompute_store.PrecomputeJobStore): Receives the build's progress,
            which doubles as the job's liveness heartbeat.
        lang (str): Language stem.
        word_length (int): Word length.
    """
    lang_file = app_sources.langs[lang].path
    new_launcher = helpers.LangLauncher(
        lang_file,
        compute_best_opening=True,
        word_length=word_length,
        progress_callback=functools.partial(job_store.update_progress, lang, word_length),
        use_compendium=app_sources.config.use_compendium,
    )
    # A single item assignment: readers iterating `pre_computed` take a
    # `list()` snapshot first (see `sources.build_client_view`).
    app_sources.langs[lang].pre_computed[str(word_length)] = schemas.PrecomputedEntry(
        path=lang_file, length=word_length, lang_launcher=new_launcher, has_exhaustive_data=True
    )


def run_precompute_job(
    app_sources: schemas.AppSources,
    job_store: precompute_store.PrecomputeJobStore,
    lang: str,
    word_length: int,
) -> None:
    """Build exhaustive data for `lang`/`word_length`, then dispatch the next queued job if any.

    The background body scheduled via `fastapi.BackgroundTasks` by the
    `/precompute` route. Runs as a loop, not recursion - a long queue chained
    through recursive calls would grow the call stack for no reason, since
    this always runs in a thread-pool thread with no caller waiting on it.

    Args:
        app_sources (schemas.AppSources): Shared application sources, mutated in place once a
            build completes - the freshly built `LangLauncher` replaces (or
            creates) `app_sources.langs[lang].pre_computed[str(word_length)]`.
        job_store (precompute_store.PrecomputeJobStore): Precompute job store.
        lang (str): Language stem to build first.
        word_length (int): Word length to build first.
    """
    current: tuple[str, int] | None = (lang, word_length)

    while current is not None:
        current_lang, current_word_length = current
        try:
            _build(app_sources, job_store, current_lang, current_word_length)
        # Top-level handler of a background job: whatever failed, the job must be
        # marked failed and the queue handed on, or it stays 'running' forever.
        except Exception:  # pylint: disable=broad-exception-caught  # see the comment above
            logger.exception("Precompute job failed for %s/%d", current_lang, current_word_length)
            current = job_store.mark_failed(
                current_lang, current_word_length, PRECOMPUTE_FAILURE_MESSAGE
            )
            continue
        current = job_store.mark_done(current_lang, current_word_length)
