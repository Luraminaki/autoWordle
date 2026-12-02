#!/usr/bin/env python3
"""The state every route shares: application sources, SQLite stores and rate limiters.

Built once per application by `main.create_app`'s lifespan (at startup, not at
import), attached to the FastAPI app, and handed to each route through the
`get_state` dependency - so importing the routes loads no config and opens no
database, and a test can build an app on a throwaway root of its own.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import dataclasses
from typing import TYPE_CHECKING

from fastapi import Request

from autoWordle.app import precompute_store, rate_limiter, session_store, sources

if TYPE_CHECKING:
    import pathlib

    from starlette.applications import Starlette

    from autoWordle.app import schemas

#: Session database, in the configured data folder.
SESSIONS_DB_FILE = "sessions.sqlite"
#: Precompute job database, in the configured data folder.
PRECOMPUTE_JOBS_DB_FILE = "precompute_jobs.sqlite"
#: Both rate limits are budgets per minute (see `schemas.AppConfig`).
RATE_LIMIT_WINDOW_SECONDS = 60.0


@dataclasses.dataclass
class AppState:
    """Everything the routes share, all of it thread-safe (routes run in a thread pool)."""

    app_sources: "schemas.AppSources"
    sessions: session_store.SessionStore
    jobs: precompute_store.PrecomputeJobStore
    default_rate_limiter: rate_limiter.RateLimiter
    precompute_rate_limiter: rate_limiter.RateLimiter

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
