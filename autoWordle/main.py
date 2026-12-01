#!/usr/bin/env python3
"""FastAPI application factory.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import logging
from typing import TYPE_CHECKING

from fastapi import FastAPI, staticfiles
from fastapi.responses import JSONResponse

from autoWordle.app import logging_utils, paths, schemas
from autoWordle.modules import statics
from autoWordle.webapp import api_schemas

if TYPE_CHECKING:
    from fastapi import Request

logger = logging.getLogger(__name__)


def _configure_logging() -> None:
    """Configure logging from `config.json`'s `logging_level`, before `api_views` is imported.

    `webapp.api_views` builds its module-level `APP_SOURCES` (which loads
    every language's word list, and can trigger the whole solver-data
    precomputation pipeline) as soon as it's imported - logging must already
    be configured by then, or those log records get emitted before any
    handler exists to catch them.
    """
    app_root = paths.get_app_root()
    conf = schemas.AppConfig.model_validate(paths.load_json_config(app_root / "config.json"))
    logging_utils.configure_logging(level=conf.logging_level)


async def _internal_error(request: "Request", exc: Exception) -> JSONResponse:
    """Answer any exception a route didn't handle: the app's single top-level crash handler.

    The client gets the generic `INTERNAL_ERROR` envelope; the exception
    itself (which can hold internal paths or data) only goes to the log.

    Args:
        request (Request): The request that failed.
        exc (Exception): What it raised.

    Returns:
        JSONResponse: A 500 with the usual `{status, error}` body.
    """
    logger.error("Unhandled error on %s %s", request.method, request.url.path, exc_info=exc)
    body = api_schemas.StatusResponse(
        status=statics.StatusFunction.ERROR, error=api_schemas.ErrorCode.INTERNAL_ERROR
    )
    return JSONResponse(status_code=500, content=body.model_dump(mode="json"))


def create_app() -> FastAPI:
    """Build the FastAPI application: API routers first, then the static frontend mount.

    No CORS middleware: the frontend is served by this same app (same origin).

    Returns:
        FastAPI: The configured application.
    """
    _configure_logging()

    # Deferred: importing `api_views` triggers its module-level `APP_SOURCES`
    # load, which must happen after `_configure_logging()` above.
    from autoWordle.webapp import (  # noqa: PLC0415  # pylint: disable=import-outside-toplevel  # see above
        api_views,
        precompute_views,
    )

    fastapi_app = FastAPI(
        title="autoWordle",
        description="Wordle / Motus solver game web app.",
        version=paths.get_app_version(),
    )
    fastapi_app.add_exception_handler(Exception, _internal_error)

    # The routers MUST come before the "/" static mount, which would otherwise
    # shadow every API path.
    fastapi_app.include_router(api_views.route)
    fastapi_app.include_router(precompute_views.route)

    frontend_dir = paths.get_app_root() / "frontend"
    if frontend_dir.is_dir():
        fastapi_app.mount(
            "/", staticfiles.StaticFiles(directory=frontend_dir, html=True), name="autoWordle"
        )

    return fastapi_app


app = create_app()

# fastapi dev autoWordle/main.py
