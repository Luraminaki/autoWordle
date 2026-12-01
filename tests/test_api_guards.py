#!/usr/bin/env python3
"""Regression tests for the API's input guards, error codes and session handling."""

# ==================================================================================================
import importlib.metadata
import json
import logging

import pytest
from fastapi.testclient import TestClient

from autoWordle.app import rate_limiter
from autoWordle.modules import statics
from autoWordle.webapp import api_schemas, api_views

# ==================================================================================================

#: Language of the test app root (its `mini.txt` word list).
LANG = "mini"
#: Word length of every mini word, inside the default 4..8 range.
WORD_LENGTH = 5
#: A word length above the default `max_word_length` (8); 21 used to exhaust the server's memory.
OVERSIZED_LENGTH = 21
#: `MAX_SESSIONS` of the test config (see conftest).
MAX_SESSIONS = 5
#: A session UUID that was never created.
UNKNOWN_UUID = "00000000-0000-0000-0000-000000000000"
#: A mini word used as a guess.
GUESS = "crane"
#: The pattern `GUESS` gets against "table": only "table" in the mini list produces it.
GUESS_VS_ANSWER = "⬛⬛🟨⬛🟩"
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
#: Name of the proxy-set client address header (the config default).
CLIENT_IP_HEADER = "CF-Connecting-IP"
#: Distribution name the installed version is read from.
DISTRIBUTION = "autowordle"
#: An origin other than the app's own, as a cross-site page would send.
FOREIGN_ORIGIN = "https://evil.example"
#: Session-bound routes taking only a `session_uuid` body.
SESSION_ROUTES = [
    "/api/app/get_game_session_stats",
    "/api/app/get_word_to_guess",
    "/api/app/get_initial_hints",
    "/api/app/reset_game_session",
]


def _create(client: TestClient, game_mode: statics.GameMode, **overrides: object) -> dict:
    """Call `/create_game_session` for the mini list.

    Args:
        client (TestClient): The test client.
        game_mode (statics.GameMode): Session mode.
        **overrides (object): Request fields replacing the defaults.

    Returns:
        dict: The response body.
    """
    body = {"lang": LANG, "word_length": WORD_LENGTH, "game_mode": game_mode, **overrides}
    return client.post("/api/app/create_game_session", json=body).json()


def _build_solver_data(client: TestClient) -> None:
    """Build the mini list's ranking, enabling SOLVE and ASSISTED sessions.

    Args:
        client (TestClient): The test client.
    """
    body = client.post(
        "/api/app/precompute", json={"lang": LANG, "word_length": WORD_LENGTH}
    ).json()
    assert body["status"] == "SUCCESS"


def _first_event(client: TestClient, word_length: int) -> dict:
    """Read the first event of `/precompute_progress`.

    Args:
        client (TestClient): The test client.
        word_length (int): Requested word length.

    Returns:
        dict: The event's JSON payload.
    """
    with client.stream(
        "GET", "/api/app/precompute_progress", params={"lang": LANG, "word_length": word_length}
    ) as stream:
        line = next(line for line in stream.iter_lines() if line.startswith("data: "))
    return json.loads(line.removeprefix("data: "))


def test_create_refuses_an_out_of_range_word_length(client: TestClient) -> None:
    """A length outside min..max_word_length is refused with its own code."""
    body = _create(client, statics.GameMode.GAME_MODE_PLAY, word_length=OVERSIZED_LENGTH)

    assert body["status"] == "ERROR"
    assert body["error"] == "WORD_LENGTH_OUT_OF_RANGE"


def test_precompute_refuses_an_out_of_range_word_length(client: TestClient) -> None:
    """No build is ever queued for a length outside the range."""
    response = client.post(
        "/api/app/precompute", json={"lang": LANG, "word_length": OVERSIZED_LENGTH}
    )

    assert response.json()["error"] == "WORD_LENGTH_OUT_OF_RANGE"
    assert api_views.PRECOMPUTE_STORE.get_status(LANG, OVERSIZED_LENGTH) is None


def test_precompute_progress_refuses_an_out_of_range_word_length(client: TestClient) -> None:
    """The progress stream answers an out-of-range length with an error event."""
    assert _first_event(client, OVERSIZED_LENGTH) == {
        "status": "error",
        "error": "WORD_LENGTH_OUT_OF_RANGE",
    }


def test_reset_refuses_a_session_whose_length_left_the_range(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A session created before the range shrank can't be reset into a new game."""
    session_uuid = _create(client, statics.GameMode.GAME_MODE_PLAY)["session_uuid"]
    monkeypatch.setattr(api_views.APP_SOURCES.config, "max_word_length", WORD_LENGTH - 1)

    body = client.post("/api/app/reset_game_session", json={"session_uuid": session_uuid}).json()

    assert body["error"] == "WORD_LENGTH_OUT_OF_RANGE"


@pytest.mark.parametrize("path", SESSION_ROUTES)
def test_unknown_session_is_reported_as_not_found(
    client: TestClient, path: str, caplog: pytest.LogCaptureFixture
) -> None:
    """An unknown session gets SESSION_NOT_FOUND, logged as routine, not an internal error."""
    with caplog.at_level(logging.INFO):
        body = client.post(path, json={"session_uuid": UNKNOWN_UUID}).json()

    assert body["status"] == "ERROR"
    assert body["error"] == "SESSION_NOT_FOUND"
    assert [record for record in caplog.records if record.levelno >= logging.WARNING] == []
    assert all(UNKNOWN_UUID not in record.getMessage() for record in caplog.records)


def test_unknown_session_on_guess_routes_is_reported_as_not_found(client: TestClient) -> None:
    """The guess routes report an unknown session the same way."""
    submit = client.post(
        "/api/app/submit_guess", json={"session_uuid": UNKNOWN_UUID, "word": GUESS}
    ).json()
    stats = client.post(
        "/api/app/get_guess_stats",
        json={"session_uuid": UNKNOWN_UUID, "word": GUESS, "pattern": GUESS_VS_ANSWER},
    ).json()

    assert submit["error"] == "SESSION_NOT_FOUND"
    assert stats["error"] == "SESSION_NOT_FOUND"


def test_full_store_evicts_the_oldest_session_instead_of_refusing(client: TestClient) -> None:
    """Creating past MAX_SESSIONS succeeds; the least recently active session is evicted."""
    bodies = [_create(client, statics.GameMode.GAME_MODE_PLAY) for _ in range(MAX_SESSIONS + 1)]

    assert [body["status"] for body in bodies] == ["SUCCESS"] * (MAX_SESSIONS + 1)
    assert api_views.SESSION_STORE.count() == MAX_SESSIONS
    oldest = client.post(
        "/api/app/get_game_session_stats", json={"session_uuid": bodies[0]["session_uuid"]}
    ).json()
    assert oldest["error"] == "SESSION_NOT_FOUND"


def test_guess_stats_rejects_a_malformed_pattern(client: TestClient) -> None:
    """A pattern with a foreign character is a validation error, not an internal one."""
    _build_solver_data(client)
    session_uuid = _create(client, statics.GameMode.GAME_MODE_SOLVE)["session_uuid"]

    response = client.post(
        "/api/app/get_guess_stats",
        json={"session_uuid": session_uuid, "word": GUESS, "pattern": MALFORMED_PATTERN},
    )

    assert response.status_code == 422


def test_guess_stats_rejects_a_wrong_length_pattern(client: TestClient) -> None:
    """A pattern shorter than the session's words is refused with INVALID_LENGTH."""
    _build_solver_data(client)
    session_uuid = _create(client, statics.GameMode.GAME_MODE_SOLVE)["session_uuid"]

    body = client.post(
        "/api/app/get_guess_stats",
        json={"session_uuid": session_uuid, "word": GUESS, "pattern": SHORT_PATTERN},
    ).json()

    assert body["error"] == "INVALID_LENGTH"


def test_impossible_pattern_leaves_the_session_usable(client: TestClient) -> None:
    """After a pattern no word produces, a corrected pattern still narrows the full pool."""
    _build_solver_data(client)
    session_uuid = _create(client, statics.GameMode.GAME_MODE_SOLVE)["session_uuid"]

    refused = client.post(
        "/api/app/get_guess_stats",
        json={"session_uuid": session_uuid, "word": GUESS, "pattern": IMPOSSIBLE_PATTERN},
    ).json()
    corrected = client.post(
        "/api/app/get_guess_stats",
        json={"session_uuid": session_uuid, "word": GUESS, "pattern": GUESS_VS_ANSWER},
    ).json()

    assert refused["guess_stats"] is None
    assert corrected["guess_stats"]["pool_words"] == [{"table": 0.0}]


def test_reset_into_solve_mode_needs_solver_data(client: TestClient) -> None:
    """Reset runs the same mode check as creation: no SOLVE without a ranking."""
    session_uuid = _create(client, statics.GameMode.GAME_MODE_PLAY)["session_uuid"]

    body = client.post(
        "/api/app/reset_game_session",
        json={"session_uuid": session_uuid, "game_mode": statics.GameMode.GAME_MODE_SOLVE},
    ).json()
    stats = client.post(
        "/api/app/get_game_session_stats", json={"session_uuid": session_uuid}
    ).json()

    assert body["status"] == "ERROR"
    assert "exhaustive solver data" in body["error"]
    assert stats["session_stats"]["game_mode"] == "GAME_MODE_PLAY"


def test_submit_guess_in_solve_mode_is_refused_explicitly(client: TestClient) -> None:
    """The mode refusal comes back as its own message, not as INTERNAL_ERROR."""
    _build_solver_data(client)
    session_uuid = _create(client, statics.GameMode.GAME_MODE_SOLVE)["session_uuid"]

    body = client.post(
        "/api/app/submit_guess", json={"session_uuid": session_uuid, "word": GUESS}
    ).json()

    assert body["status"] == "ERROR"
    assert "GAME_MODE_SOLVE" in body["error"]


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

    assert client.post("/api/app/create_game_session", json=body).status_code == 422


def test_unexpected_error_gets_the_generic_envelope(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A route's unhandled exception reaches the app handler: 500, INTERNAL_ERROR, no detail."""

    def fail() -> int:
        raise RuntimeError("secret detail")

    monkeypatch.setattr(api_views.SESSION_STORE, "count", fail)
    raw_client = TestClient(client.app, raise_server_exceptions=False)

    response = raw_client.get("/api/app/get_active_games")

    assert response.status_code == 500
    assert response.json() == {"status": "ERROR", "error": "INTERNAL_ERROR"}


def test_no_cors_headers_are_sent(client: TestClient) -> None:
    """The frontend is same-origin: no cross-origin access is granted."""
    response = client.get("/api/app/version", headers={"Origin": FOREIGN_ORIGIN})

    assert "access-control-allow-origin" not in response.headers


def test_openapi_reports_the_installed_version(client: TestClient) -> None:
    """`/docs` shows the package version, not FastAPI's 0.1.0 default."""
    info = client.get("/openapi.json").json()["info"]

    assert info["version"] == importlib.metadata.version(DISTRIBUTION)


def test_rate_limit_keys_on_the_proxy_client_header(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Behind the proxy, two clients have separate budgets; a forged X-Forwarded-For has none."""
    monkeypatch.setattr(
        api_views, "DEFAULT_RATE_LIMITER", rate_limiter.RateLimiter(limit=1, window_seconds=60.0)
    )

    first = client.get("/api/app/version", headers={CLIENT_IP_HEADER: CLIENT_A})
    other_client = client.get("/api/app/version", headers={CLIENT_IP_HEADER: CLIENT_B})
    spoofed = client.get(
        "/api/app/version",
        headers={CLIENT_IP_HEADER: CLIENT_A, "X-Forwarded-For": CLIENT_B},
    )

    assert [first.status_code, other_client.status_code, spoofed.status_code] == [200, 200, 429]


def test_rate_limit_falls_back_to_the_peer_without_the_header(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the proxy header, every forged X-Forwarded-For shares the peer's budget."""
    monkeypatch.setattr(
        api_views, "DEFAULT_RATE_LIMITER", rate_limiter.RateLimiter(limit=1, window_seconds=60.0)
    )

    first = client.get("/api/app/version", headers={"X-Forwarded-For": CLIENT_A})
    second = client.get("/api/app/version", headers={"X-Forwarded-For": CLIENT_B})

    assert [first.status_code, second.status_code] == [200, 429]
