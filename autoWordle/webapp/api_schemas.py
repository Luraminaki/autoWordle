#!/usr/bin/env python3
"""HTTP request/response contracts for the FastAPI routes in `webapp.api_views`.

Split out from `autoWordle.app.schemas`, which keeps only the core domain
models (`AppConfig`, `AppSources`, `GameSessionMeta`, `GuessStats`, ...) that
`autoWordle.app.models` itself depends on, independent of any web transport.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import enum

from pydantic import BaseModel, Field

from autoWordle.app.schemas import AppSourcesClientView, GameSessionMeta, GuessStats
from autoWordle.modules import statics

# Upper bound on a session's `max_tries`: every guess is stored with the
# session and drawn as a board row by the frontend.
MAX_TRIES_LIMIT = 50
# Longest language stem accepted (a word list's file name, e.g. `wordle`).
MAX_LANG_LENGTH = 64
# A guess pattern: one feedback emoji per letter, nothing else.
_PATTERN_REGEX = f"^[{statics.PATTERN_EMOJI}]+$"


class ErrorCode(enum.StrEnum):
    """Machine-readable `error` values of a failed (`status == ERROR`) response."""

    # The session doesn't exist (never did, expired, deleted or evicted).
    SESSION_NOT_FOUND = "SESSION_NOT_FOUND"
    # Another request changed the session between this one's load and save.
    SESSION_CONFLICT = "SESSION_CONFLICT"
    # The word length is outside the configured `min_word_length`..`max_word_length`.
    WORD_LENGTH_OUT_OF_RANGE = "WORD_LENGTH_OUT_OF_RANGE"
    # A guess or pattern doesn't have the session's word length.
    INVALID_LENGTH = "INVALID_LENGTH"
    INVALID_WORD = "INVALID_WORD"
    NO_TRIES_REMAINING = "NO_TRIES_REMAINING"
    # Anything unexpected - the details are only in the server log.
    INTERNAL_ERROR = "INTERNAL_ERROR"


class StatusResponse(BaseModel):
    """Common envelope shared by every API response."""

    status: statics.StatusFunction
    error: str = ""


class VersionResponse(StatusResponse):
    """Response body for `GET /version`."""

    version: str = ""


class ActiveGamesResponse(StatusResponse):
    """Response body for `GET /get_active_games`."""

    active_games: int = 0


class AppSourcesResponse(StatusResponse):
    """Response body for `GET /get_app_sources`."""

    app_sources: AppSourcesClientView | None = None


class CreateGameSessionRequest(BaseModel):
    """Request body for `POST /create_game_session`."""

    lang: str = Field(min_length=1, max_length=MAX_LANG_LENGTH)
    word_length: int = Field(gt=0)
    max_tries: int = Field(gt=0, le=MAX_TRIES_LIMIT, default=6)
    game_mode: statics.GameMode = statics.GameMode.GAME_MODE_PLAY


class CreateGameSessionResponse(StatusResponse):
    """Response body for `POST /create_game_session`."""

    session_uuid: str | None = None


class ResetGameSessionRequest(BaseModel):
    """Request body for `POST /reset_game_session`."""

    session_uuid: str
    game_mode: statics.GameMode = statics.GameMode.GAME_MODE_PLAY
    max_tries: int = Field(gt=0, le=MAX_TRIES_LIMIT, default=6)


class ResetGameSessionResponse(StatusResponse):
    """Response body for `POST /reset_game_session`.

    Includes the freshly-reset `session_stats` directly (same shape as
    `GameSessionStatsResponse`) so callers don't need a second
    `get_game_session_stats` round trip just to learn the state their own
    reset request produced - collapsing what would otherwise be two
    sequential calls (with a failure window between them: reset succeeds,
    then the follow-up fetch fails, leaving the caller out of sync) into one.
    """

    session_stats: GameSessionMeta | None = None


class DeleteGameSessionRequest(BaseModel):
    """Request body for `POST /delete_game_session`."""

    session_uuid: str


class GameSessionStatsRequest(BaseModel):
    """Request body for `POST /get_game_session_stats`."""

    session_uuid: str


class GameSessionStatsResponse(StatusResponse):
    """Response body for `POST /get_game_session_stats`."""

    session_stats: GameSessionMeta | None = None


class WordToGuessRequest(BaseModel):
    """Request body for `POST /get_word_to_guess`."""

    session_uuid: str


class WordToGuessResponse(StatusResponse):
    """Response body for `POST /get_word_to_guess`."""

    word: str = ""


class GuessStatsRequest(BaseModel):
    """Request body for `POST /get_guess_stats`."""

    session_uuid: str
    word: str = Field(min_length=1, max_length=statics.MAX_SUPPORTED_WORD_LENGTH)
    pattern: str = Field(
        min_length=1, max_length=statics.MAX_SUPPORTED_WORD_LENGTH, pattern=_PATTERN_REGEX
    )


class GuessStatsResponse(StatusResponse):
    """Response body for `POST /get_guess_stats`."""

    guess_stats: GuessStats | None = None


class InitialHintsRequest(BaseModel):
    """Request body for `POST /get_initial_hints`."""

    session_uuid: str


class SubmitGuessRequest(BaseModel):
    """Request body for `POST /submit_guess`."""

    session_uuid: str
    word: str = Field(min_length=1, max_length=statics.MAX_SUPPORTED_WORD_LENGTH)


class SubmitGuessResponse(StatusResponse):
    """Response body for `POST /submit_guess`."""

    pattern: str | None = None


class PrecomputeRequest(BaseModel):
    """Request body for `POST /precompute`."""

    lang: str = Field(min_length=1, max_length=MAX_LANG_LENGTH)
    word_length: int = Field(gt=0)


class PrecomputeResponse(StatusResponse):
    """Response body for `POST /precompute`."""

    job_status: statics.PrecomputeStatus | None = None
    queue_position: int | None = None
