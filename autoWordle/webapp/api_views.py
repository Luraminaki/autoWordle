#!/usr/bin/env python3
"""FastAPI routes for the autoWordle solver/game API.

Routes are plain `def` functions, which FastAPI runs in its thread pool, so a
slow solver call never blocks the event loop; everything they share (the
`app_state.AppState` each one receives through `Depends`) is safe to use from
those threads (see `AppState`). The precompute routes live in
`precompute_views`, on top of this module's helpers. Expected failures come
back as a 200 response with `status == ERROR` and a `statics.ErrorCode`;
anything unexpected is left to the application's single top-level exception
handler (see `main`).

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import ipaddress
import logging
from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from autoWordle.app import models, paths, sources
from autoWordle.modules import statics
from autoWordle.webapp import api_schemas, app_state

if TYPE_CHECKING:
    from autoWordle.app import rate_limiter, schemas, session_store

logger = logging.getLogger(__name__)

#: `detail` of the 429 a rate-limited request gets (the frontend shows it as is).
TOO_MANY_REQUESTS_DETAIL = "Too many requests - please slow down and try again shortly."

#: The application state, injected into a route by naming a parameter with this type.
StateDep = Annotated[app_state.AppState, Depends(app_state.get_state)]


def _client_key(request: Request, client_ip_header: str | None) -> str:
    """Identify the caller for rate limiting.

    Reads the proxy-set header named by `client_ip_header` when configured and
    holding an IP address (see `schemas.AppConfig`), never a client-controlled
    `X-Forwarded-For` entry; falls back to the TCP peer address. Only a parsed
    address is used as a key: anything else in the header would let one client
    pick unlimited keys of any size.

    Args:
        request (Request): The incoming request.
        client_ip_header (str | None): The configured proxy header, if any.

    Returns:
        str: The client's address (normalized when it came from the header), or
        `"unknown"` if there is none.
    """
    if client_ip_header and (header_value := request.headers.get(client_ip_header)):
        if (client_ip := _parse_ip(header_value)) is not None:
            return client_ip
        logger.warning("Ignored a %s header that is not an IP address", client_ip_header)
    return request.client.host if request.client else "unknown"


def _parse_ip(value: str) -> str | None:
    """Normalize `value` if it is an IP address.

    Args:
        value (str): A header value, from outside.

    Returns:
        str | None: The address in its canonical form, or `None` if `value` isn't one.
    """
    try:
        return str(ipaddress.ip_address(value.strip()))
    # The value comes from outside: parsing it is the only check there is.
    except ValueError:
        return None


def _rate_limit(
    request: Request, config: "schemas.AppConfig", limiter: "rate_limiter.RateLimiter"
) -> None:
    """Refuse the request with a 429 once its client is over `limiter`'s budget.

    Args:
        request (Request): The incoming request.
        config (schemas.AppConfig): The app's config (its client address header).
        limiter (rate_limiter.RateLimiter): The budget to charge.

    Raises:
        HTTPException: 429, when the client is over the limit.
    """
    if not limiter.allow(_client_key(request, config.client_ip_header)):
        raise HTTPException(status_code=429, detail=TOO_MANY_REQUESTS_DETAIL)


def rate_limit_default(request: Request, state: StateDep) -> None:
    """Router-wide default rate limit dependency.

    Args:
        request (Request): The incoming request.
        state (app_state.AppState): The application state.
    """
    _rate_limit(request, state.app_sources.config, state.default_rate_limiter)


def rate_limit_precompute(request: Request, state: StateDep) -> None:
    """Stricter rate limit dependency for the expensive `/precompute` route.

    Args:
        request (Request): The incoming request.
        state (app_state.AppState): The application state.
    """
    _rate_limit(request, state.app_sources.config, state.precompute_rate_limiter)


route = APIRouter(prefix="/api/app", tags=["API"], dependencies=[Depends(rate_limit_default)])


def error_response[R: api_schemas.StatusResponse](
    response_type: type[R], error: statics.ErrorCode
) -> R:
    """Build a failed response of `response_type`.

    Args:
        response_type (type[R]): The route's response model.
        error (statics.ErrorCode): Why the request was refused.

    Returns:
        R: The response, with `status == ERROR`.
    """
    return response_type(status=statics.StatusFunction.ERROR, error=error)


def _load_session(
    sessions: "session_store.SessionStore", session_uuid: str
) -> models.GameSession | None:
    """Load a session, logging (as routine, not as an error) when it doesn't exist.

    Args:
        sessions (session_store.SessionStore): The session store.
        session_uuid (str): Session to load.

    Returns:
        models.GameSession | None: The session, or `None` if it is unknown,
        expired, deleted or evicted.
    """
    session = sessions.load(session_uuid)
    if session is None:
        logger.info("Session %s not found", models.redact_uuid(session_uuid))
    return session


def word_length_allowed(config: "schemas.AppConfig", word_length: int) -> bool:
    """Tell whether `word_length` is within the configured range, logging a refusal.

    Args:
        config (schemas.AppConfig): The app's config.
        word_length (int): Requested word length.

    Returns:
        bool: `True` if allowed.
    """
    if config.allows(word_length):
        return True
    logger.info("Refused out-of-range word length %d", word_length)
    return False


@route.get("/version")
def get_version() -> api_schemas.VersionResponse:
    """Report the running application version.

    Returns:
        api_schemas.VersionResponse: The installed package version.
    """
    return api_schemas.VersionResponse(
        status=statics.StatusFunction.SUCCESS, version=paths.get_app_version()
    )


@route.get("/get_active_games")
def get_active_games(state: StateDep) -> api_schemas.ActiveGamesResponse:
    """Garbage-collect expired sessions and report how many are still active.

    Args:
        state (app_state.AppState): The application state.

    Returns:
        api_schemas.ActiveGamesResponse: The number of stored sessions.
    """
    _ = state.sessions.delete_expired(state.app_sources.config.session_ttl_seconds)
    return api_schemas.ActiveGamesResponse(
        status=statics.StatusFunction.SUCCESS, active_games=state.sessions.count()
    )


@route.get("/get_app_sources")
def get_app_sources(state: StateDep) -> api_schemas.AppSourcesResponse:
    """Report available languages/word lengths and their solver capabilities.

    Builds the client view from the already-loaded sources instead of
    re-scanning the data folder (see `sources.build_client_view`).

    Args:
        state (app_state.AppState): The application state.

    Returns:
        api_schemas.AppSourcesResponse: The client-safe view of the sources.
    """
    return api_schemas.AppSourcesResponse(
        status=statics.StatusFunction.SUCCESS,
        app_sources=sources.build_client_view(state.app_sources),
    )


@route.post("/create_game_session")
def create_game_session(
    request: api_schemas.CreateGameSessionRequest, state: StateDep
) -> api_schemas.CreateGameSessionResponse:
    """Create a new game session, evicting the least recently active one if the store is full.

    Args:
        request (api_schemas.CreateGameSessionRequest): Language, length, mode and tries.
        state (app_state.AppState): The application state.

    Returns:
        api_schemas.CreateGameSessionResponse: The new session's UUID, or the refusal.
    """
    response_type = api_schemas.CreateGameSessionResponse
    config = state.app_sources.config
    if not word_length_allowed(config, request.word_length):
        return error_response(response_type, statics.ErrorCode.WORD_LENGTH_OUT_OF_RANGE)

    # Purge expired sessions first, so an eviction only ever hits a live
    # session when the store is genuinely full of them.
    _ = state.sessions.delete_expired(config.session_ttl_seconds)

    lang = request.lang.lower()
    # Refreshes the launcher if another worker built its solver data since
    # the sources were loaded - see sources.refresh_lang_launcher_if_stale.
    lang_launcher = sources.refresh_lang_launcher_if_stale(
        state.app_sources, lang, request.word_length
    )
    if lang_launcher is None:
        return error_response(response_type, statics.ErrorCode.UNAVAILABLE_LANGUAGE_LENGTH)
    if (refusal := models.mode_refusal(lang_launcher, request.game_mode)) is not None:
        return error_response(response_type, refusal)

    session = models.create_game_session(
        lang, request.word_length, lang_launcher, request.game_mode, request.max_tries
    )

    _ = state.sessions.insert(session, config.max_sessions)
    return response_type(
        status=statics.StatusFunction.SUCCESS,
        session_uuid=session.meta.session_uuid,
        session_stats=session.meta,
    )


@route.post("/reset_game_session")
def reset_game_session(
    request: api_schemas.ResetGameSessionRequest, state: StateDep
) -> api_schemas.ResetGameSessionResponse:
    """Reset an existing game session to a fresh state.

    Args:
        request (api_schemas.ResetGameSessionRequest): Session, new mode and tries.
        state (app_state.AppState): The application state.

    Returns:
        api_schemas.ResetGameSessionResponse: The reset session's stats, or the refusal.
    """
    response_type = api_schemas.ResetGameSessionResponse
    if (session := _load_session(state.sessions, request.session_uuid)) is None:
        return error_response(response_type, statics.ErrorCode.SESSION_NOT_FOUND)
    if not word_length_allowed(state.app_sources.config, session.meta.word_length):
        return error_response(response_type, statics.ErrorCode.WORD_LENGTH_OUT_OF_RANGE)

    refusal = models.mode_refusal(session.game.language_launcher, request.game_mode)
    if refusal is not None:
        return error_response(response_type, refusal)

    models.reset_game_session(session, request.game_mode, request.max_tries)

    if not state.sessions.save(session):
        return error_response(response_type, statics.ErrorCode.SESSION_CONFLICT)
    return response_type(status=statics.StatusFunction.SUCCESS, session_stats=session.meta)


@route.post("/delete_game_session")
def delete_game_session(
    request: api_schemas.DeleteGameSessionRequest, state: StateDep
) -> api_schemas.StatusResponse:
    """Delete a game session (a no-op if it doesn't exist).

    Args:
        request (api_schemas.DeleteGameSessionRequest): Session to delete.
        state (app_state.AppState): The application state.

    Returns:
        api_schemas.StatusResponse: Always a success.
    """
    state.sessions.delete(request.session_uuid)
    return api_schemas.StatusResponse(status=statics.StatusFunction.SUCCESS)


@route.post("/get_game_session_stats")
def get_game_session_stats(
    request: api_schemas.GameSessionStatsRequest, state: StateDep
) -> api_schemas.GameSessionStatsResponse:
    """Report a session's current metadata (mode, tries, guesses, patterns, timestamps).

    Args:
        request (api_schemas.GameSessionStatsRequest): Session to inspect.
        state (app_state.AppState): The application state.

    Returns:
        api_schemas.GameSessionStatsResponse: The session's metadata, or the refusal.
    """
    response_type = api_schemas.GameSessionStatsResponse
    if (session := _load_session(state.sessions, request.session_uuid)) is None:
        return error_response(response_type, statics.ErrorCode.SESSION_NOT_FOUND)
    return response_type(
        status=statics.StatusFunction.SUCCESS,
        session_stats=models.get_game_session_stats(session),
    )


@route.post("/get_word_to_guess")
def get_word_to_guess(
    request: api_schemas.WordToGuessRequest, state: StateDep
) -> api_schemas.WordToGuessResponse:
    """Reveal the word to guess for a session, whatever its mode (an accepted debug cheat).

    Args:
        request (api_schemas.WordToGuessRequest): Session to inspect.
        state (app_state.AppState): The application state.

    Returns:
        api_schemas.WordToGuessResponse: The hidden word, or the refusal.
    """
    response_type = api_schemas.WordToGuessResponse
    if (session := _load_session(state.sessions, request.session_uuid)) is None:
        return error_response(response_type, statics.ErrorCode.SESSION_NOT_FOUND)
    return response_type(
        status=statics.StatusFunction.SUCCESS, word=models.get_word_to_guess(session)
    )


@route.post("/get_guess_stats")
def get_guess_stats(
    request: api_schemas.GuessStatsRequest, state: StateDep
) -> api_schemas.GuessStatsResponse:
    """Compute elimination/solver statistics for a guess and its resulting pattern.

    Args:
        request (api_schemas.GuessStatsRequest): Session, guess and its emoji pattern.
        state (app_state.AppState): The application state.

    Returns:
        api_schemas.GuessStatsResponse: The statistics (`None` when the guess isn't a
        word of the list or the pattern leaves no candidate - the session is then left
        unchanged - or in PLAY mode), or the refusal.
    """
    response_type = api_schemas.GuessStatsResponse
    if (session := _load_session(state.sessions, request.session_uuid)) is None:
        return error_response(response_type, statics.ErrorCode.SESSION_NOT_FOUND)
    word_length = session.meta.word_length
    if len(request.word) != word_length or len(request.pattern) != word_length:
        return error_response(response_type, statics.ErrorCode.INVALID_LENGTH)

    stats = models.get_guess_stats(session, request.word, request.pattern)
    # No statistics means nothing was changed: there is nothing to save.
    if stats is not None and not state.sessions.save(session):
        return error_response(response_type, statics.ErrorCode.SESSION_CONFLICT)
    return response_type(status=statics.StatusFunction.SUCCESS, guess_stats=stats)


@route.post("/get_initial_hints")
def get_initial_hints(
    request: api_schemas.InitialHintsRequest, state: StateDep
) -> api_schemas.GuessStatsResponse:
    """Report solver hints for the state before any guess has been made (Assisted mode).

    Args:
        request (api_schemas.InitialHintsRequest): Session to inspect.
        state (app_state.AppState): The application state.

    Returns:
        api_schemas.GuessStatsResponse: The hints (`None` outside Assisted mode), or the refusal.
    """
    response_type = api_schemas.GuessStatsResponse
    if (session := _load_session(state.sessions, request.session_uuid)) is None:
        return error_response(response_type, statics.ErrorCode.SESSION_NOT_FOUND)
    return response_type(
        status=statics.StatusFunction.SUCCESS, guess_stats=models.get_initial_hints(session)
    )


@route.post("/submit_guess")
def submit_guess(
    request: api_schemas.SubmitGuessRequest, state: StateDep
) -> api_schemas.SubmitGuessResponse:
    """Submit a guess against a session's hidden word.

    Args:
        request (api_schemas.SubmitGuessRequest): Session and guessed word.
        state (app_state.AppState): The application state.

    Returns:
        api_schemas.SubmitGuessResponse: The resulting emoji pattern, or the refusal.
    """
    response_type = api_schemas.SubmitGuessResponse
    if (session := _load_session(state.sessions, request.session_uuid)) is None:
        return error_response(response_type, statics.ErrorCode.SESSION_NOT_FOUND)

    if (refusal := models.guess_refusal(session)) is not None:
        return error_response(response_type, refusal)

    # The client knows the word it sent: the code alone is enough, nothing is echoed back.
    if (pattern := models.submit_guess(session, request.word)) is None:
        return error_response(response_type, statics.ErrorCode.INVALID_WORD)
    if not state.sessions.save(session):
        return error_response(response_type, statics.ErrorCode.SESSION_CONFLICT)
    return response_type(
        status=statics.StatusFunction.SUCCESS,
        pattern=pattern,
        current_tries=session.meta.current_tries,
    )
