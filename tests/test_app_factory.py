#!/usr/bin/env python3
"""Tests for `autoWordle.main.create_app`: startup, logging, the frontend mount, shutdown."""

import asyncio
import collections.abc
import contextlib
import logging
import sqlite3
import threading
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient

from autoWordle import main
from autoWordle.app import paths, precompute_jobs
from autoWordle.modules import helpers
from autoWordle.webapp import app_state, precompute_views
from tests.api_support import APP_SOURCES_URL, VERSION_URL
from tests.support import (
    DATA_FOLDER,
    LANG,
    MINI_WORDS_FILE,
    OTHER_WORD_LENGTH,
    WORD_LENGTH,
    mini_launcher,
    stall_behind_a_dead_worker,
    write_app_root,
)

if TYPE_CHECKING:
    import pathlib

    from fastapi import FastAPI

    from autoWordle.app import precompute_store, schemas
    from tests.support import FakeClock

#: The frontend's entry page.
INDEX_HTML = "<!doctype html><title>autoWordle</title>"


def test_creating_the_app_loads_nothing(tmp_path: "pathlib.Path") -> None:
    """Building (or importing) the app reads no config: an empty root is fine until startup."""
    app = main.create_app(tmp_path, setup_logging=False)

    assert app.url_path_for("get_version") == VERSION_URL
    assert list(tmp_path.iterdir()) == []


def test_startup_without_a_config_fails(tmp_path: "pathlib.Path") -> None:
    """A root without `config.json` stops the server at startup, naming the file."""
    app = main.create_app(tmp_path, setup_logging=False)

    with pytest.raises(FileNotFoundError, match=paths.CONFIG_FILE), TestClient(app):
        pass


def test_startup_opens_the_stores_in_the_data_folder(test_app_root: "pathlib.Path") -> None:
    """The session and job databases are created in the configured data folder."""
    with TestClient(main.create_app(test_app_root, setup_logging=False)):
        data_files = {path.name for path in (test_app_root / DATA_FOLDER).iterdir()}

    assert {app_state.SESSIONS_DB_FILE, app_state.PRECOMPUTE_JOBS_DB_FILE} <= data_files


def test_shutdown_closes_the_stores(test_app_root: "pathlib.Path") -> None:
    """Once the server stops, its database connections are closed."""
    app = main.create_app(test_app_root, setup_logging=False)
    with TestClient(app):
        state = app_state.state_of(app)

    with pytest.raises(sqlite3.ProgrammingError):
        _ = state.sessions.count()


@pytest.mark.usefixtures("restore_logging")
def test_startup_configures_logging_from_the_config(
    tmp_path: "pathlib.Path", monkeypatch: pytest.MonkeyPatch
) -> None:
    """The server's logging takes `config.json`'s level before the word lists load."""
    _ = write_app_root(tmp_path, logging_level="WARNING")
    monkeypatch.chdir(tmp_path)

    with TestClient(main.create_app(tmp_path)):
        level = logging.getLogger().level

    assert level == logging.WARNING


def test_the_frontend_is_served_at_the_root(test_app_root: "pathlib.Path") -> None:
    """With a `frontend/` folder, `/` serves its index page next to the API."""
    frontend = test_app_root / main.FRONTEND_DIR
    frontend.mkdir()
    _ = (frontend / "index.html").write_text(INDEX_HTML, encoding="utf-8")

    with TestClient(main.create_app(test_app_root, setup_logging=False)) as client:
        page = client.get("/")
        sources = client.get(APP_SOURCES_URL).json()

    assert page.text == INDEX_HTML
    assert LANG in sources["app_sources"]["langs"]


def test_startup_skips_a_default_length_the_word_list_has_no_word_of(
    tmp_path: "pathlib.Path",
) -> None:
    """A default length missing from a word list starts the app, without offering that length."""
    root = write_app_root(tmp_path, default_word_lengths=[WORD_LENGTH, OTHER_WORD_LENGTH])

    with TestClient(main.create_app(root, setup_logging=False)) as client:
        langs = client.get(APP_SOURCES_URL).json()["app_sources"]["langs"]

    assert list(langs[LANG]["pre_computed"]) == ["5"]


def test_shutdown_closes_the_legacy_compendium(tmp_path: "pathlib.Path") -> None:
    """With `use_compendium`, the pattern compendium's connection is closed with the stores."""
    root = write_app_root(tmp_path, use_compendium=True)
    helpers.LangLauncher(
        root / DATA_FOLDER / MINI_WORDS_FILE.name,
        compute_best_opening=True,
        word_length=WORD_LENGTH,
        use_compendium=True,
    ).close()
    app = main.create_app(root, setup_logging=False)
    with TestClient(app):
        cache = mini_launcher(app_state.state_of(app).app_sources).cache
        assert cache is not None

    with pytest.raises(sqlite3.ProgrammingError):
        _ = cache.db.execute("SELECT 1")


async def _stop_mid_build(app: "FastAPI", clock: "FakeClock", release: threading.Event) -> None:
    """Start the app, let a progress stream start a build, then stop the app before it ends.

    Args:
        app (FastAPI): The application.
        clock (FakeClock): The fake clock, moved past the stale timeout.
        release (threading.Event): Lets the build end, set once the shutdown started.
    """
    lifespan = contextlib.AsyncExitStack()
    _ = await lifespan.enter_async_context(app.router.lifespan_context(app))
    state = app_state.state_of(app)
    # The stream's first poll fails the stale job and starts the one queued behind it.
    stall_behind_a_dead_worker(state, clock, running=OTHER_WORD_LENGTH, queued=WORD_LENGTH)
    response = await precompute_views.precompute_progress(LANG, WORD_LENGTH, state)
    events = aiter(response.body_iterator)
    _ = await anext(events)
    assert isinstance(events, collections.abc.AsyncGenerator)
    await events.aclose()

    stopping = asyncio.create_task(lifespan.aclose())
    # One scheduler step, not a delay: the shutdown runs until it has to wait for something.
    await asyncio.sleep(0)
    release.set()
    _ = await stopping


def test_shutdown_waits_for_a_build_the_progress_stream_started(
    test_app_root: "pathlib.Path", clock: "FakeClock", monkeypatch: pytest.MonkeyPatch
) -> None:
    """A build still running when the server stops ends before the job store closes."""
    release = threading.Event()
    next_jobs: list[tuple[str, int] | None] = []

    def blocked_build(
        _app_sources: "schemas.AppSources",
        job_store: "precompute_store.PrecomputeJobStore",
        lang: str,
        word_length: int,
    ) -> None:
        """Stand in for the build: wait for the shutdown, then record the job's end.

        Args:
            _app_sources (schemas.AppSources): Ignored.
            job_store (precompute_store.PrecomputeJobStore): Store the job ends in.
            lang (str): Language built.
            word_length (int): Word length built.
        """
        _ = release.wait()
        next_jobs.append(job_store.mark_done(lang, word_length))

    monkeypatch.setattr(precompute_jobs, "run_precompute_job", blocked_build)

    asyncio.run(
        _stop_mid_build(main.create_app(test_app_root, setup_logging=False), clock, release)
    )

    assert next_jobs == [None]
