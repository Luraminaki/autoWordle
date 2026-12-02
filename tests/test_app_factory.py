#!/usr/bin/env python3
"""Tests for `autoWordle.main.create_app`: startup, logging, the frontend mount, shutdown."""

import logging
import sqlite3
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient

from autoWordle import main
from autoWordle.app import paths
from autoWordle.modules import helpers
from autoWordle.webapp import app_state
from tests.api_support import APP_SOURCES_URL, VERSION_URL
from tests.support import (
    DATA_FOLDER,
    LANG,
    MINI_WORDS_FILE,
    OTHER_WORD_LENGTH,
    WORD_LENGTH,
    mini_launcher,
    write_app_root,
)

if TYPE_CHECKING:
    import pathlib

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
