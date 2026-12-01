#!/usr/bin/env python3
"""Shared pytest fixtures: a tiny synthetic app root/word list, and a test API client."""

# ==================================================================================================
import json
import pathlib
import shutil

import pytest
from fastapi.testclient import TestClient

from autoWordle.app import paths, precompute_store, rate_limiter, session_store, sources

# ==================================================================================================

MINI_WORDS_FILE = pathlib.Path(__file__).parent / "data" / "mini.txt"


@pytest.fixture
def mini_words_file() -> pathlib.Path:
    """Path to the small synthetic 5-letter word list used across tests."""
    return MINI_WORDS_FILE


@pytest.fixture(name="test_app_root")
def test_app_root_fixture(tmp_path: pathlib.Path) -> pathlib.Path:
    """A throwaway app root (config.json + data/) pointed at the mini word list.

    Never touches the real `data/` folder or its multi-hundred-MB precomputed
    sidecar files - everything here builds fresh, fast, from ~20 words.
    """
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    _ = shutil.copy(MINI_WORDS_FILE, data_dir / "mini.txt")

    config = {
        "service_id": "wordle-test",
        "logging_level": "INFO",
        "data_folder": "data/",
        "MAX_SESSIONS": 5,
        "SESSION_TTL_SECONDS": 1800,
        "default_word_lengths": [5],
    }
    _ = (tmp_path / "config.json").write_text(json.dumps(config), encoding="utf-8")

    return tmp_path


@pytest.fixture
def client(test_app_root: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> "TestClient":
    """A `TestClient` for the app, wired to `test_app_root` instead of the real repo data.

    `webapp.api_views` builds its module-level `APP_SOURCES`/`SESSION_STORE`/
    `PRECOMPUTE_STORE` once at import time; rather than evicting and
    re-importing `autoWordle.*` (which leaves duplicate module objects
    around and breaks `ProcessPoolExecutor`'s pickling identity checks for
    anything already imported by another test module), just swap those
    globals directly. `SESSION_STORE`/`PRECOMPUTE_STORE` point at throwaway
    sqlite files under `test_app_root`, never the real ones.
    `AUTOWORDLE_APP_ROOT` is also set so routes that rebuild sources on
    every call (`/get_app_sources`) resolve to `test_app_root` too.
    """
    # Set before importing `main`: its import-time app setup then reads this
    # test root's config and words instead of the repository's, and its log
    # file (relative to the working directory) lands here, not in the repo.
    monkeypatch.setenv(paths.APP_ROOT_ENV_VAR, str(test_app_root))
    monkeypatch.chdir(test_app_root)

    # Imported here, after the two lines above, on purpose (see their comment).
    from autoWordle.main import app  # noqa: PLC0415  # pylint: disable=import-outside-toplevel
    from autoWordle.webapp import (  # noqa: PLC0415  # pylint: disable=import-outside-toplevel
        api_views,
    )

    test_app_sources = sources.init_app_sources(app_root=test_app_root)
    monkeypatch.setattr(api_views, "APP_SOURCES", test_app_sources)
    monkeypatch.setattr(
        api_views,
        "SESSION_STORE",
        session_store.SessionStore(test_app_root / "sessions.sqlite", test_app_sources),
    )
    monkeypatch.setattr(
        api_views,
        "PRECOMPUTE_STORE",
        precompute_store.PrecomputeJobStore(test_app_root / "precompute_jobs.sqlite"),
    )
    # Fresh limiters per test, same reason as the stores above: the module-level
    # ones are process-global singletons built once at import time (against the
    # real config.json's limits, at that), so without this, hit counts would
    # leak across every test in the suite instead of resetting per test.
    monkeypatch.setattr(
        api_views,
        "DEFAULT_RATE_LIMITER",
        rate_limiter.RateLimiter(
            limit=test_app_sources.config.default_rate_limit_per_minute, window_seconds=60.0
        ),
    )
    monkeypatch.setattr(
        api_views,
        "PRECOMPUTE_RATE_LIMITER",
        rate_limiter.RateLimiter(
            limit=test_app_sources.config.precompute_rate_limit_per_minute, window_seconds=60.0
        ),
    )

    return TestClient(app)
