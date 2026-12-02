#!/usr/bin/env python3
"""Tests for `autoWordle.app.logging_utils`."""

import logging
import os
from typing import TYPE_CHECKING

import pytest

from autoWordle.app import logging_utils

if TYPE_CHECKING:
    import pathlib

#: Every test here reconfigures the root logger: undo it after each one.
pytestmark = pytest.mark.usefixtures("restore_logging")

#: Stem of the log files these tests write (in their own temporary directory).
LOG_STEM = "test_autowordle"
#: Process id of a first simulated worker.
WORKER_A_PID = 11111
#: Process id of a second simulated worker.
WORKER_B_PID = 22222
#: Handlers `configure_logging` installs: the rotating file and the console.
HANDLER_COUNT = 2


@pytest.fixture(name="log_dir")
def log_dir_fixture(tmp_path: "pathlib.Path", monkeypatch: pytest.MonkeyPatch) -> "pathlib.Path":
    """Work in `tmp_path`, where the log files land.

    Args:
        tmp_path (pathlib.Path): Pytest's per-test temporary directory.
        monkeypatch (pytest.MonkeyPatch): Restores the working directory afterwards.

    Returns:
        pathlib.Path: The directory the log files are written to.
    """
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_reset_logging_clears_handlers_and_filters() -> None:
    """Every root handler and filter is removed."""
    root = logging.getLogger()
    root.addHandler(logging.NullHandler())
    root.addFilter(logging.Filter())

    logging_utils.reset_logging()

    assert (root.handlers, root.filters) == ([], [])


def test_reset_logging_closes_the_removed_handlers(tmp_path: "pathlib.Path") -> None:
    """A removed file handler releases its file instead of leaking it."""
    handler = logging.FileHandler(tmp_path / "leak.log", encoding="utf-8")
    logging.getLogger().addHandler(handler)

    logging_utils.reset_logging()

    assert handler.stream is None


def test_configure_logging_sets_level_and_handlers(log_dir: "pathlib.Path") -> None:
    """The root logger gets the level, a file handler and a console handler."""
    logging_utils.configure_logging(log_file_stem=LOG_STEM, level=logging.DEBUG)

    root = logging.getLogger()
    assert root.level == logging.DEBUG
    assert len(root.handlers) == HANDLER_COUNT
    assert (log_dir / f"{LOG_STEM}.{os.getpid()}.log").is_file()


def test_configure_logging_suffixes_filename_with_pid_so_workers_cant_collide(
    log_dir: "pathlib.Path", monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two worker processes write two files, so one's rotation can't move the other's file."""
    for pid in (WORKER_A_PID, WORKER_B_PID):
        monkeypatch.setattr(os, "getpid", lambda pid=pid: pid)
        logging_utils.configure_logging(log_file_stem=LOG_STEM)

    assert sorted(path.name for path in log_dir.iterdir()) == [
        f"{LOG_STEM}.{WORKER_A_PID}.log",
        f"{LOG_STEM}.{WORKER_B_PID}.log",
    ]


@pytest.mark.usefixtures("log_dir")
def test_configure_logging_accepts_string_level() -> None:
    """A level name, as `config.json` spells it, works like the constant."""
    logging_utils.configure_logging(log_file_stem=LOG_STEM, level="WARNING")

    assert logging.getLogger().level == logging.WARNING


@pytest.mark.usefixtures("log_dir")
def test_configure_logging_is_idempotent() -> None:
    """Configuring twice doesn't stack handlers (every line would print twice)."""
    logging_utils.configure_logging(log_file_stem=LOG_STEM)
    logging_utils.configure_logging(log_file_stem=LOG_STEM)

    assert len(logging.getLogger().handlers) == HANDLER_COUNT
