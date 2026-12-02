#!/usr/bin/env python3
"""The state every route shares: application sources, SQLite stores and rate limiters.

Built once per application by `main.create_app`'s lifespan (at startup, not at
import), attached to the FastAPI app, and handed to each route through the
`get_state` dependency - so importing the routes loads no config and opens no
database, and a test can build an app on a throwaway root of its own.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import asyncio
import dataclasses
import logging
from typing import TYPE_CHECKING

from fastapi import Request

from autoWordle.app import (
    precompute_jobs,
    precompute_records,
    precompute_store,
    rate_limiter,
    session_store,
    sources,
)
from autoWordle.modules import solver

if TYPE_CHECKING:
    import pathlib

    from starlette.applications import Starlette

    from autoWordle.app import schemas

logger = logging.getLogger(__name__)

#: Session database, in the configured data folder.
SESSIONS_DB_FILE = "sessions.sqlite"
#: Precompute job database, in the configured data folder.
PRECOMPUTE_JOBS_DB_FILE = "precompute_jobs.sqlite"
#: Both rate limits are budgets per minute (see `schemas.AppConfig`).
RATE_LIMIT_WINDOW_SECONDS = 60.0


@dataclasses.dataclass
class AppState:
    """Everything the routes share; routes run in a thread pool, so who guards what matters.

    - `sessions`, `jobs` and both rate limiters guard their own state with a
      lock each, and are safe to call from any thread.
    - `app_sources` has no lock of its own: it is read freely, and only ever
      changed by replacing one `pre_computed` entry at a time
      (`sources.install_ranked_launcher`, under `sources._REFRESH_LOCK`),
      which readers iterating it see through a `list()` snapshot.
    - `builds` is only touched from the event loop's thread (`start_build`,
      its done-callback, `wait_for_builds`).
    """

    app_sources: "schemas.AppSources"
    sessions: session_store.SessionStore
    jobs: precompute_store.PrecomputeJobStore
    default_rate_limiter: rate_limiter.RateLimiter
    precompute_rate_limiter: rate_limiter.RateLimiter
    #: Builds `start_build` runs on the event loop's executor, until each one ends.
    builds: "set[asyncio.Future[None]]" = dataclasses.field(default_factory=set)

    def start_build(self, job: precompute_records.ClaimedJob) -> None:
        """Run a precompute job (and the queue behind it) on the event loop's executor.

        For callers with no request to hang a background task on (the SSE
        stream). The build is tracked until it ends, so shutdown can wait for
        it (see `wait_for_builds`) instead of closing the stores under it.
        Must be called from the event loop's thread.

        Args:
            job (precompute_records.ClaimedJob): The job to run, claimed by the caller.
        """
        build = asyncio.get_running_loop().run_in_executor(
            None, precompute_jobs.run_precompute_job, self.app_sources, self.jobs, job
        )
        self.builds.add(build)
        build.add_done_callback(self._build_ended)

    def _build_ended(self, build: "asyncio.Future[None]") -> None:
        """Forget an ended build, logging it if it crashed.

        `run_precompute_job` handles a failing build itself; what reaches here
        (the job store failing) would otherwise only surface as asyncio's
        "exception was never retrieved", if ever.

        Args:
            build (asyncio.Future[None]): The build that ended.
        """
        self.builds.discard(build)
        if build.cancelled():
            return
        if (error := build.exception()) is not None:
            logger.error("Solver data build crashed", exc_info=error)

    async def wait_for_builds(self) -> None:
        """Wait until every build `start_build` started has ended.

        A thread can't be cancelled, and a build stopped midway would leave its
        job `running` until another worker reclaims it as stale: shutdown waits,
        as uvicorn already does for the builds `/precompute` schedules as
        background tasks (seconds, minutes with `use_compendium`).
        """
        if not self.builds:
            return
        logger.info("Waiting for %d solver data build(s) to end...", len(self.builds))
        _ = await asyncio.wait(self.builds)

    def close(self) -> None:
        """Close both stores' and the language launchers' database connections."""
        self.sessions.close()
        self.jobs.close()
        sources.close_lang_launchers(self.app_sources)


def build_state(app_root: "pathlib.Path") -> AppState:
    """Load the sources under `app_root` and open the stores in its data folder.

    Args:
        app_root (pathlib.Path): Directory holding `config.json` and the data folder.

    Returns:
        AppState: The state, its stores open (see `AppState.close`).
    """
    app_sources = sources.init_app_sources(app_root=app_root)
    config = app_sources.config
    solver.limit_concurrent_rankings(config.max_concurrent_rankings)
    data_folder = app_root / config.data_folder
    return AppState(
        app_sources=app_sources,
        sessions=session_store.SessionStore(data_folder / SESSIONS_DB_FILE, app_sources),
        jobs=precompute_store.PrecomputeJobStore(data_folder / PRECOMPUTE_JOBS_DB_FILE),
        default_rate_limiter=rate_limiter.RateLimiter(
            limit=config.default_rate_limit_per_minute, window_seconds=RATE_LIMIT_WINDOW_SECONDS
        ),
        precompute_rate_limiter=rate_limiter.RateLimiter(
            limit=config.precompute_rate_limit_per_minute,
            window_seconds=RATE_LIMIT_WINDOW_SECONDS,
        ),
    )


def attach(app: "Starlette", state: AppState) -> None:
    """Make `state` the one `state_of(app)` returns.

    Args:
        app (Starlette): The application.
        state (AppState): Its state.
    """
    app.state.autowordle = state


def state_of(app: "Starlette") -> AppState:
    """Return the state `attach` gave `app`.

    Args:
        app (Starlette): A started application.

    Returns:
        AppState: Its state.
    """
    state: AppState = app.state.autowordle
    return state


def get_state(request: Request) -> AppState:
    """Route dependency: the state of the application serving `request`.

    Args:
        request (Request): The incoming request.

    Returns:
        AppState: The application's state.
    """
    return state_of(request.app)
