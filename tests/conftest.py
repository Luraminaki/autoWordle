#!/usr/bin/env python3
"""Shared pytest fixtures: a throwaway app root on the mini list, the app and its test client.

Nothing here reads or writes the repository's own `config.json` or `data/`:
every app is built on its test's `tmp_path`, from any working directory.
"""

import logging
import os
import random
import time
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient

from autoWordle import main
from autoWordle.app import logging_utils, paths, sources
from autoWordle.webapp import app_state, precompute_views
from tests.support import RANDOM_SEED, FakeClock, write_app_root

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator

    from fastapi import FastAPI

    from autoWordle.app import schemas


#: Marker of the end-to-end tests (registered in `pyproject.toml`).
E2E_MARKER = "e2e"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Run the end-to-end tests last, after every other test.

    Playwright's sync API keeps an asyncio loop running in the main thread from its first
    test to the end of the session: any test calling `asyncio.run` after it would fail.

    Args:
        items (list[pytest.Item]): The collected tests, reordered in place.
    """
    items.sort(key=lambda item: item.get_closest_marker(E2E_MARKER) is not None)


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hide the developer's own `AUTOWORDLE_*` variables: tests set the ones they need.

    Args:
        monkeypatch (pytest.MonkeyPatch): Restores them afterwards.
    """
    for name in list(os.environ):
        if name.upper().startswith(paths.ENV_PREFIX):
            monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def seeded_random() -> None:
    """Seed `random` so every test draws the same target words, whatever the test order."""
    random.seed(RANDOM_SEED)


@pytest.fixture(name="test_app_root")
def test_app_root_fixture(tmp_path: "pathlib.Path") -> "pathlib.Path":
    """Lay out a throwaway app root (`config.json` + data folder) holding only the mini list.

    Args:
        tmp_path (pathlib.Path): Pytest's per-test temporary directory.

    Returns:
        pathlib.Path: The app root.
    """
    return write_app_root(tmp_path)


@pytest.fixture
def app_sources(test_app_root: "pathlib.Path") -> "schemas.AppSources":
    """Load the test app root's sources: the mini list, without solver data.

    Args:
        test_app_root (pathlib.Path): The throwaway app root.

    Returns:
        schemas.AppSources: The sources.
    """
    return sources.init_app_sources(app_root=test_app_root)


@pytest.fixture(name="app")
def app_fixture(test_app_root: "pathlib.Path") -> "FastAPI":
    """Build the application on `test_app_root`, leaving pytest's logging setup alone.

    Args:
        test_app_root (pathlib.Path): The throwaway app root.

    Returns:
        FastAPI: The application, not started yet.
    """
    return main.create_app(test_app_root, setup_logging=False)


@pytest.fixture(name="client")
def client_fixture(app: "FastAPI") -> "Iterator[TestClient]":
    """Start the application: its state is loaded, and its stores are closed afterwards.

    Args:
        app (FastAPI): The application.

    Yields:
        TestClient: A client of the started application.
    """
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def state(app: "FastAPI", client: TestClient) -> app_state.AppState:
    """Give the started app's shared state (stores, sources, rate limiters).

    Args:
        app (FastAPI): The application.
        client (TestClient): Its started client (the state exists once it started).

    Returns:
        app_state.AppState: The state.
    """
    assert client.app is app
    return app_state.state_of(app)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """Replace `time.time`: session and job timestamps only move when the test advances it.

    Args:
        monkeypatch (pytest.MonkeyPatch): Restores the real clock afterwards.

    Returns:
        FakeClock: The clock to advance.
    """
    fake = FakeClock()
    monkeypatch.setattr(time, "time", fake)
    return fake


@pytest.fixture
def restore_logging() -> "Iterator[None]":
    """Undo a test's logging setup: drop the root handlers it added and restore the root level.

    Yields:
        None: While the test runs.
    """
    level = logging.getLogger().level
    yield
    logging_utils.reset_logging()
    logging.getLogger().setLevel(level)


@pytest.fixture
def instant_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the SSE progress stream poll the job store without waiting.

    Args:
        monkeypatch (pytest.MonkeyPatch): Restores the interval afterwards.
    """
    monkeypatch.setattr(precompute_views, "PROGRESS_POLL_INTERVAL_SECONDS", 0.0)
