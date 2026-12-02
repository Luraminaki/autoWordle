#!/usr/bin/env python3
"""Regression tests for the API's input guards, error codes, rate limits and crash handler."""

import importlib.metadata
import logging

import pytest
from fastapi.testclient import TestClient

from autoWordle import main
from autoWordle.app import models, rate_limiter
from autoWordle.modules import statics
from autoWordle.webapp import api_schemas, api_views, app_state
from tests.api_support import (
    ACTIVE_GAMES_URL,
    CREATE_URL,
    GUESS_STATS_URL,
    PRECOMPUTE_URL,
    RESET_URL,
    SESSION_ONLY_URLS,
    SESSION_STATS_URL,
    SUBMIT_URL,
    UNKNOWN_UUID,
    VERSION_URL,
    build_solver_data,
    create_session,
    new_session,
    post_session,
    progress_events,
    request_precompute,
)
from tests.support import DISTRIBUTION, GUESS, GUESS_VS_TABLE, LANG, MAX_SESSIONS, WORD_LENGTH

#: A word length above the default `max_word_length` (8); 21 used to exhaust the server's memory.
OVERSIZED_LENGTH = 21
#: All-miss for `GUESS`: every mini word shares a letter with "crane", so no word produces it.
IMPOSSIBLE_PATTERN = "⬛⬛⬛⬛⬛"
#: A pattern with a character that isn't one of the three feedback emoji.
MALFORMED_PATTERN = "🟩🟩X🟩🟩"
#: A well-formed pattern one letter short of `WORD_LENGTH`.
SHORT_PATTERN = "🟩🟩🟩🟩"
#: A client address, as Cloudflare would report it in `CF-Connecting-IP`.
CLIENT_A = "203.0.113.1"
#: Another client address.
CLIENT_B = "203.0.113.2"
#: The client address header Cloudflare (so Render) sets, as a deploy configures it.
PROXY_HEADER = "CF-Connecting-IP"
#: A client-controlled forwarding header the rate limiter must never trust.
FORWARDED_FOR_HEADER = "X-Forwarded-For"
#: A proxy header value that isn't an IP address (a client sending its own header).
NOT_AN_ADDRESS = "x" * 64
#: An origin other than the app's own, as a cross-site page would send.
FOREIGN_ORIGIN = "https://evil.example"
#: A budget of one request: the second one in a window is refused.
ONE_REQUEST = 1
#: Raised by the stand-in that makes a route crash; must never reach the client.
SECRET_DETAIL = "secret detail"


def _limit_to_one_request(state: app_state.AppState, monkeypatch: pytest.MonkeyPatch) -> None:
    """Give every client a default budget of one request per window.

    Args:
        state (app_state.AppState): The started app's state.
        monkeypatch (pytest.MonkeyPatch): Undoes the change after the test.
    """
    limiter = rate_limiter.RateLimiter(
        limit=ONE_REQUEST, window_seconds=app_state.RATE_LIMIT_WINDOW_SECONDS
    )
    monkeypatch.setattr(state, "default_rate_limiter", limiter)


def _trust_proxy_header(state: app_state.AppState, monkeypatch: pytest.MonkeyPatch) -> str:
    """Configure the started app as deployed behind Cloudflare: trust `PROXY_HEADER`.

    Args:
        state (app_state.AppState): The started app's state.
        monkeypatch (pytest.MonkeyPatch): Undoes the change after the test.

    Returns:
        str: The trusted header's name.
    """
    monkeypatch.setattr(state.app_sources.config, "client_ip_header", PROXY_HEADER)
    return PROXY_HEADER


def test_create_refuses_an_out_of_range_word_length(client: TestClient) -> None:
    """A length outside min..max_word_length is refused with its own code."""
    body = create_session(client, word_length=OVERSIZED_LENGTH)

    assert body["status"] == "ERROR"
    assert body["error"] == "WORD_LENGTH_OUT_OF_RANGE"


def test_precompute_refuses_an_out_of_range_word_length(
    client: TestClient, state: app_state.AppState
) -> None:
    """No build is ever queued for a length outside the range."""
    body = request_precompute(client, word_length=OVERSIZED_LENGTH)

    assert body["error"] == "WORD_LENGTH_OUT_OF_RANGE"
    assert state.jobs.get_status(LANG, OVERSIZED_LENGTH) is None


def test_precompute_progress_refuses_an_out_of_range_word_length(client: TestClient) -> None:
    """The progress stream answers an out-of-range length with a single error event."""
    assert progress_events(client, word_length=OVERSIZED_LENGTH) == [
        {"status": "error", "error": "WORD_LENGTH_OUT_OF_RANGE"}
    ]


def test_reset_refuses_a_session_whose_length_left_the_range(
    client: TestClient, state: app_state.AppState, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A session created before the range shrank can't be reset into a new game."""
    session_uuid = new_session(client)
    monkeypatch.setattr(state.app_sources.config, "max_word_length", WORD_LENGTH - 1)

    body = post_session(client, RESET_URL, session_uuid)

    assert body["error"] == "WORD_LENGTH_OUT_OF_RANGE"


@pytest.mark.parametrize("url", SESSION_ONLY_URLS)
def test_unknown_session_is_reported_as_not_found(
    client: TestClient, url: str, caplog: pytest.LogCaptureFixture
) -> None:
    """An unknown session gets SESSION_NOT_FOUND, logged as routine and with its UUID redacted."""
    with caplog.at_level(logging.INFO):
        body = post_session(client, url, UNKNOWN_UUID)

    assert body["status"] == "ERROR"
    assert body["error"] == "SESSION_NOT_FOUND"
    assert [record for record in caplog.records if record.levelno >= logging.WARNING] == []
    assert models.redact_uuid(UNKNOWN_UUID) in caplog.text
    assert UNKNOWN_UUID not in caplog.text


def test_unknown_session_on_guess_routes_is_reported_as_not_found(client: TestClient) -> None:
    """The guess routes report an unknown session the same way."""
    submit = post_session(client, SUBMIT_URL, UNKNOWN_UUID, word=GUESS)
    stats = post_session(client, GUESS_STATS_URL, UNKNOWN_UUID, word=GUESS, pattern=GUESS_VS_TABLE)

    assert submit["error"] == "SESSION_NOT_FOUND"
    assert stats["error"] == "SESSION_NOT_FOUND"


def test_full_store_evicts_the_oldest_session_instead_of_refusing(
    client: TestClient, state: app_state.AppState
) -> None:
    """Creating past MAX_SESSIONS succeeds; the least recently active session is evicted."""
    bodies = [create_session(client) for _ in range(MAX_SESSIONS + 1)]

    assert [body["status"] for body in bodies] == ["SUCCESS"] * (MAX_SESSIONS + 1)
    assert state.sessions.count() == MAX_SESSIONS
    oldest = post_session(client, SESSION_STATS_URL, bodies[0]["session_uuid"])
    assert oldest["error"] == "SESSION_NOT_FOUND"


def test_guess_stats_rejects_a_malformed_pattern(client: TestClient) -> None:
    """A pattern with a foreign character is a validation error, not an internal one."""
    build_solver_data(client)
    session_uuid = new_session(client, statics.GameMode.GAME_MODE_SOLVE)

    response = client.post(
        GUESS_STATS_URL,
        json={"session_uuid": session_uuid, "word": GUESS, "pattern": MALFORMED_PATTERN},
    )

    assert response.status_code == 422


def test_guess_stats_rejects_a_wrong_length_pattern(client: TestClient) -> None:
    """A pattern shorter than the session's words is refused with INVALID_LENGTH."""
    build_solver_data(client)
    session_uuid = new_session(client, statics.GameMode.GAME_MODE_SOLVE)

    body = post_session(client, GUESS_STATS_URL, session_uuid, word=GUESS, pattern=SHORT_PATTERN)

    assert body["error"] == "INVALID_LENGTH"


def test_impossible_pattern_leaves_the_session_usable(client: TestClient) -> None:
    """After a pattern no word produces, a corrected pattern still narrows the full pool."""
    build_solver_data(client)
    session_uuid = new_session(client, statics.GameMode.GAME_MODE_SOLVE)

    refused = post_session(
        client, GUESS_STATS_URL, session_uuid, word=GUESS, pattern=IMPOSSIBLE_PATTERN
    )
    corrected = post_session(
        client, GUESS_STATS_URL, session_uuid, word=GUESS, pattern=GUESS_VS_TABLE
    )

    assert refused["guess_stats"] is None
    assert corrected["guess_stats"]["pool_words"] == [{"table": 0.0}]


def test_reset_into_solve_mode_needs_solver_data(client: TestClient) -> None:
    """Reset runs the same mode check as creation: no SOLVE without a ranking."""
    session_uuid = new_session(client)

    body = post_session(client, RESET_URL, session_uuid, game_mode=statics.GameMode.GAME_MODE_SOLVE)
    stats = post_session(client, SESSION_STATS_URL, session_uuid)

    assert body["status"] == "ERROR"
    assert body["error"] == "SOLVER_DATA_MISSING"
    assert stats["session_stats"]["game_mode"] == "GAME_MODE_PLAY"


def test_submit_guess_in_solve_mode_is_refused_explicitly(client: TestClient) -> None:
    """The mode refusal comes back as its own code, not as INTERNAL_ERROR."""
    build_solver_data(client)
    session_uuid = new_session(client, statics.GameMode.GAME_MODE_SOLVE)

    body = post_session(client, SUBMIT_URL, session_uuid, word=GUESS)

    assert body["status"] == "ERROR"
    assert body["error"] == "SUBMIT_IN_SOLVE_MODE"


@pytest.mark.parametrize(
    "overrides",
    [
        {"max_tries": api_schemas.MAX_TRIES_LIMIT + 1},
        {"lang": "x" * (api_schemas.MAX_LANG_LENGTH + 1)},
    ],
)
def test_create_bounds_its_inputs(client: TestClient, overrides: dict) -> None:
    """Oversized tries or language names are validation errors."""
    body = {"lang": LANG, "word_length": WORD_LENGTH, **overrides}

    assert client.post(CREATE_URL, json=body).status_code == 422


def test_unexpected_error_gets_the_generic_envelope(
    client: TestClient,
    state: app_state.AppState,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A route's unhandled exception reaches the app handler: 500, INTERNAL_ERROR, no detail.

    The handler logs one line without the traceback: the server logs that one itself.
    """

    def fail() -> int:
        """Stand in for the session count, crashing.

        Raises:
            RuntimeError: Always, with a detail the client must not see.
        """
        raise RuntimeError(SECRET_DETAIL)

    monkeypatch.setattr(state.sessions, "count", fail)
    raw_client = TestClient(client.app, raise_server_exceptions=False)

    with caplog.at_level(logging.ERROR, logger=main.logger.name):
        response = raw_client.get(ACTIVE_GAMES_URL)

    assert response.status_code == 500
    assert response.json() == {"status": "ERROR", "error": "INTERNAL_ERROR"}
    # Answered outside the cache middleware: the handler sets it itself.
    assert response.headers["cache-control"] == "no-store"
    handler_records = [record for record in caplog.records if record.name == main.logger.name]
    assert [(record.getMessage(), record.exc_info) for record in handler_records] == [
        (f"Unhandled RuntimeError on GET {ACTIVE_GAMES_URL}", None)
    ]


def test_no_cors_headers_are_sent(client: TestClient) -> None:
    """The frontend is same-origin: no cross-origin access is granted."""
    response = client.get(VERSION_URL, headers={"Origin": FOREIGN_ORIGIN})

    assert "access-control-allow-origin" not in response.headers


def test_openapi_reports_the_installed_version(client: TestClient) -> None:
    """`/docs` shows the package version, not FastAPI's 0.1.0 default."""
    info = client.get("/openapi.json").json()["info"]

    assert info["version"] == importlib.metadata.version(DISTRIBUTION)


def test_rate_limit_keys_on_the_proxy_client_header(
    client: TestClient, state: app_state.AppState, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Behind the proxy, two clients have separate budgets; a forged X-Forwarded-For has none."""
    _limit_to_one_request(state, monkeypatch)
    proxy_header = _trust_proxy_header(state, monkeypatch)

    first = client.get(VERSION_URL, headers={proxy_header: CLIENT_A})
    other_client = client.get(VERSION_URL, headers={proxy_header: CLIENT_B})
    spoofed = client.get(
        VERSION_URL, headers={proxy_header: CLIENT_A, FORWARDED_FOR_HEADER: CLIENT_B}
    )

    assert [first.status_code, other_client.status_code, spoofed.status_code] == [200, 200, 429]


def test_rate_limit_ignores_a_proxy_header_that_is_not_an_address(
    client: TestClient, state: app_state.AppState, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Values that aren't IP addresses can't each open a budget: they share the peer's."""
    _limit_to_one_request(state, monkeypatch)
    proxy_header = _trust_proxy_header(state, monkeypatch)

    first = client.get(VERSION_URL, headers={proxy_header: NOT_AN_ADDRESS})
    second = client.get(VERSION_URL, headers={proxy_header: NOT_AN_ADDRESS * 2})

    assert [first.status_code, second.status_code] == [200, 429]


@pytest.mark.parametrize("header", [FORWARDED_FOR_HEADER, PROXY_HEADER])
def test_rate_limit_falls_back_to_the_peer_without_a_trusted_header(
    client: TestClient, state: app_state.AppState, monkeypatch: pytest.MonkeyPatch, header: str
) -> None:
    """No header is trusted by default: forged addresses, even in `PROXY_HEADER`, share a budget."""
    _limit_to_one_request(state, monkeypatch)

    first = client.get(VERSION_URL, headers={header: CLIENT_A})
    second = client.get(VERSION_URL, headers={header: CLIENT_B})

    assert [first.status_code, second.status_code] == [200, 429]


def test_default_rate_limit_refuses_with_429_and_a_detail(
    client: TestClient, state: app_state.AppState, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over the default budget, any route answers 429 with FastAPI's `detail` the frontend shows."""
    _limit_to_one_request(state, monkeypatch)

    _ = client.get(VERSION_URL)
    refused = client.post(SESSION_STATS_URL, json={"session_uuid": UNKNOWN_UUID})

    assert refused.status_code == 429
    assert refused.json() == {"detail": api_views.TOO_MANY_REQUESTS_DETAIL}


def test_precompute_rate_limit_is_stricter_and_separate(
    client: TestClient, state: app_state.AppState, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`/precompute` has its own budget: exhausting it leaves the other routes reachable."""
    limiter = rate_limiter.RateLimiter(
        limit=ONE_REQUEST, window_seconds=app_state.RATE_LIMIT_WINDOW_SECONDS
    )
    monkeypatch.setattr(state, "precompute_rate_limiter", limiter)

    first = client.post(PRECOMPUTE_URL, json={"lang": LANG, "word_length": OVERSIZED_LENGTH})
    second = client.post(PRECOMPUTE_URL, json={"lang": LANG, "word_length": OVERSIZED_LENGTH})
    other_route = client.get(VERSION_URL)

    assert [first.status_code, second.status_code, other_route.status_code] == [200, 429, 200]
    assert second.json() == {"detail": api_views.TOO_MANY_REQUESTS_DETAIL}


@pytest.mark.parametrize(
    "case",
    [
        (RESET_URL, statics.GameMode.GAME_MODE_PLAY, {}),
        (SUBMIT_URL, statics.GameMode.GAME_MODE_PLAY, {"word": GUESS}),
        # Guess statistics are only saved in a solver mode.
        (
            GUESS_STATS_URL,
            statics.GameMode.GAME_MODE_SOLVE,
            {"word": GUESS, "pattern": GUESS_VS_TABLE},
        ),
    ],
)
def test_a_lost_update_is_reported_as_a_conflict(
    client: TestClient,
    state: app_state.AppState,
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[str, statics.GameMode, dict],
) -> None:
    """When another request saved the session first, the route answers SESSION_CONFLICT."""
    url, game_mode, fields = case
    build_solver_data(client)
    session_uuid = new_session(client, game_mode)

    def lose_the_race(_session: models.GameSession) -> bool:
        """Stand in for the store's `save`, as if a concurrent request saved first.

        Args:
            _session (models.GameSession): Ignored.

        Returns:
            bool: Always `False` (nothing written).
        """
        return False

    monkeypatch.setattr(state.sessions, "save", lose_the_race)

    body = post_session(client, url, session_uuid, **fields)

    assert (body["status"], body["error"]) == ("ERROR", "SESSION_CONFLICT")
