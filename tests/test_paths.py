#!/usr/bin/env python3
"""Tests for `autoWordle.app.paths`: app root resolution, config loading, version lookup."""

import importlib.metadata
from typing import TYPE_CHECKING

import pytest

from autoWordle.app import paths

if TYPE_CHECKING:
    import pathlib

#: Placeholder version of a checkout the package was never installed from.
DEV_VERSION = "0.0.0-dev"


def test_app_root_defaults_to_the_working_directory(
    tmp_path: "pathlib.Path", monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without the environment variable, the app runs from where it was started."""
    monkeypatch.delenv(paths.APP_ROOT_ENV_VAR, raising=False)
    monkeypatch.chdir(tmp_path)

    assert paths.get_app_root() == tmp_path


def test_app_root_environment_variable_wins_and_is_resolved(
    tmp_path: "pathlib.Path", monkeypatch: pytest.MonkeyPatch
) -> None:
    """The variable overrides the working directory, `~` and `..` resolved."""
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv(paths.APP_ROOT_ENV_VAR, "~/../app")
    monkeypatch.chdir(tmp_path / "home")

    assert paths.get_app_root() == tmp_path / "app"


def test_load_json_config_reads_the_file(tmp_path: "pathlib.Path") -> None:
    """A config file is parsed as JSON."""
    config_file = tmp_path / paths.CONFIG_FILE
    _ = config_file.write_text('{"service_id": "wordle"}', encoding="utf-8")

    assert paths.load_json_config(config_file) == {"service_id": "wordle"}


def test_load_json_config_names_a_missing_file(tmp_path: "pathlib.Path") -> None:
    """A missing config is reported with its path."""
    missing = tmp_path / paths.CONFIG_FILE

    with pytest.raises(FileNotFoundError, match=f"Config file not found: {missing}"):
        _ = paths.load_json_config(missing)


def test_app_version_falls_back_when_the_package_is_not_installed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run from a bare checkout, the version is a placeholder instead of a crash."""

    def not_installed(distribution: str) -> str:
        """Stand in for `importlib.metadata.version` on an uninstalled package.

        Args:
            distribution (str): The distribution asked for.

        Raises:
            importlib.metadata.PackageNotFoundError: Always.
        """
        raise importlib.metadata.PackageNotFoundError(distribution)

    monkeypatch.setattr(importlib.metadata, "version", not_installed)

    assert paths.get_app_version() == DEV_VERSION
