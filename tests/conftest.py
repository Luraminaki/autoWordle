#!/usr/bin/env python3
"""Shared pytest fixtures: a throwaway app root on the mini list, the app and its test client.

Nothing here reads or writes the repository's own `config.json` or `data/`:
every app is built on its test's `tmp_path`, from any working directory.
"""

import random
import time
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient

from autoWordle import main
from autoWordle.webapp import app_state, precompute_views
from tests.support import MINI_WORDS_FILE, RANDOM_SEED, FakeClock, write_app_root

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Iterator

    from fastapi import FastAPI


@pytest.fixture(autouse=True)
def seeded_random() -> None:
    """Seed `random` so every test draws the same target words, whatever the test order."""
    random.seed(RANDOM_SEED)


@pytest.fixture
def mini_words_file() -> "pathlib.Path":
    """Path to the small synthetic 5-letter word list used across tests."""
    return MINI_WORDS_FILE


@pytest.fixture(name="test_app_root")
def test_app_root_fixture(tmp_path: "pathlib.Path") -> "pathlib.Path":
    """A throwaway app root (`config.json` + data folder) holding only the mini list."""
    return write_app_root(tmp_path)


@pytest.fixture(name="app")
def app_fixture(test_app_root: "pathlib.Path") -> "FastAPI":
    """The application on `test_app_root`, leaving pytest's logging setup alone."""
    return main.create_app(test_app_root, setup_logging=False)


@pytest.fixture(name="client")
def client_fixture(app: "FastAPI") -> "Iterator[TestClient]":
    """A started test client: its state is loaded, and its stores are closed afterwards."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def state(app: "FastAPI", client: TestClient) -> app_state.AppState:
    """The started app's shared state (stores, sources, rate limiters)."""
    assert client.app is app
    return app_state.state_of(app)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """A fake `time.time`: session and job timestamps only move when the test advances it."""
    fake = FakeClock()
    monkeypatch.setattr(time, "time", fake)
    return fake


@pytest.fixture
def instant_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the SSE progress stream poll the job store without waiting."""
    monkeypatch.setattr(precompute_views, "PROGRESS_POLL_INTERVAL_SECONDS", 0.0)
