#!/usr/bin/env python3
"""FastAPI application factory.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import contextlib
import logging
from typing import TYPE_CHECKING

from fastapi import FastAPI, Request, Response, staticfiles  # noqa: TC002 FastAPI reads the route annotations at runtime
from fastapi.responses import JSONResponse

from autoWordle.app import logging_utils, paths, schemas
from autoWordle.modules import statics
from autoWordle.webapp import api_schemas, api_views, app_state, frontend, precompute_views

if TYPE_CHECKING:
    import pathlib
    from collections.abc import AsyncGenerator, Callable

logger = logging.getLogger(__name__)

#: The static frontend's directory, at the root of the app directory.
FRONTEND_DIR = "frontend"


def _configure_logging(app_root: "pathlib.Path") -> None:
    """Configure logging from `config.json`'s `logging_level`, before the sources load.

    Loading every language's word list (and possibly its solver data) logs
    as it goes: logging must already be configured by then, or those records
    are emitted before any handler exists to catch them.

    Args:
        app_root (pathlib.Path): Directory holding `config.json`.
    """
    logging_utils.configure_logging(level=schemas.load_config(app_root).logging_level)


async def _internal_error(request: "Request", exc: Exception) -> JSONResponse:
    """Answer any exception a route didn't handle: the app's single top-level crash handler.

    The client gets the generic `INTERNAL_ERROR` envelope; the exception
    itself (which can hold internal paths or data) only goes to the server log.

    Args:
        request (Request): The request that failed.
        exc (Exception): What it raised.

    Returns:
        JSONResponse: A 500 with the usual `{status, error}` body.
    """
    # No traceback here: Starlette re-raises the exception once this handler answered,
    # and the server (uvicorn) logs it with its traceback - logging it too doubled it.
    logger.error("Unhandled %s on %s %s", type(exc).__name__, request.method, request.url.path)
    body = api_schemas.StatusResponse(
        status=statics.StatusFunction.ERROR, error=statics.ErrorCode.INTERNAL_ERROR
    )
    # Starlette answers this outside every middleware: CacheHeaders never sees it.
    return JSONResponse(
        status_code=500,
        content=body.model_dump(mode="json"),
        headers={"Cache-Control": frontend.CACHE_NEVER},
    )


def _lifespan(
    app_root: "pathlib.Path", *, setup_logging: bool
) -> "Callable[[FastAPI], contextlib.AbstractAsyncContextManager[None]]":
    """Build the lifespan that loads the app's state at startup and closes it at shutdown.

    Args:
        app_root (pathlib.Path): Directory holding `config.json` and the data folder.
        setup_logging (bool): Whether to configure the process's logging first.

    Returns:
        Callable[[FastAPI], contextlib.AbstractAsyncContextManager[None]]: The lifespan.
    """

    @contextlib.asynccontextmanager
    async def lifespan(fastapi_app: FastAPI) -> "AsyncGenerator[None]":
        """Load the state, serve, then close the stores once the running builds ended.

        Args:
            fastapi_app (FastAPI): The application starting up.

        Yields:
            None: While the application serves.
        """
        if setup_logging:
            _configure_logging(app_root)
        state = app_state.build_state(app_root)
        app_state.attach(fastapi_app, state)
        try:
            yield
        finally:
            await state.wait_for_builds()
            state.close()

    return lifespan


def create_app(app_root: "pathlib.Path | None" = None, *, setup_logging: bool = True) -> FastAPI:
    """Build the FastAPI application: API routers first, then the static frontend mount.

    Nothing is loaded here: the config, word lists and stores load at startup
    (see `_lifespan`). No CORS middleware: the frontend is served by this same
    app (same origin).

    Args:
        app_root (pathlib.Path | None): Directory holding `config.json`, the data
            folder and the frontend. Defaults to `paths.get_app_root()`.
        setup_logging (bool): Whether startup configures the process's logging
            (the server does; a test keeps pytest's own).

    Returns:
        FastAPI: The configured application.
    """
    root = app_root or paths.get_app_root()
    fastapi_app = FastAPI(
        title="autoWordle",
        description="Wordle / Motus solver game web app.",
        version=paths.get_app_version(),
        lifespan=_lifespan(root, setup_logging=setup_logging),
    )
    fastapi_app.add_exception_handler(Exception, _internal_error)

    # The routers MUST come before the "/" static mount, which would otherwise
    # shadow every API path.
    fastapi_app.include_router(api_views.route)
    fastapi_app.include_router(precompute_views.route)

    frontend_dir = root / FRONTEND_DIR
    site = frontend.load_frontend(frontend_dir) if frontend_dir.is_dir() else None
    if site is not None:
        _serve_frontend(fastapi_app, site, frontend_dir)
    # Every answer gets its Cache-Control (see webapp/frontend.py), API ones included.
    fastapi_app.add_middleware(frontend.CacheHeaders, frontend=site)

    return fastapi_app


def _serve_frontend(
    fastapi_app: FastAPI, site: frontend.Frontend, frontend_dir: "pathlib.Path"
) -> None:
    """Serve the rewritten index page at `/`, and the frontend's files as they are.

    Args:
        fastapi_app (FastAPI): The application, its API routers already included.
        site (frontend.Frontend): The loaded frontend.
        frontend_dir (pathlib.Path): Its directory.
    """

    # A plain function over `site`: FastAPI builds the route from its signature
    # (`request: Request`), which a functools.partial would hide.
    def index(request: Request) -> Response:
        """Answer the index page with every stylesheet and module versioned.

        Args:
            request (Request): The page request.

        Returns:
            Response: The page, or a 304.
        """
        return frontend.index_response(site, request)

    for path in ("/", f"/{frontend.INDEX_FILE}"):
        fastapi_app.add_api_route(path, index, methods=["GET", "HEAD"], include_in_schema=False)
    fastapi_app.mount(
        "/", staticfiles.StaticFiles(directory=frontend_dir, html=True), name="autoWordle"
    )


app = create_app()

# Development alternative to `uvicorn --reload` (fastapi-cli comes with the [dev] extras):
# fastapi dev autoWordle/main.py
