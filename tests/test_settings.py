#!/usr/bin/env python3
"""Tests for `autoWordle.app.schemas.load_config`: where each setting comes from, in what order.

`conftest.isolated_environment` hides the developer's own `AUTOWORDLE_*` variables, and
every app root here is a fresh `tmp_path`: no real environment or `.env` is ever read.
"""

import logging
import pathlib

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from autoWordle import main
from autoWordle.app import paths, schemas
from autoWordle.modules import solver
from tests.support import MAX_SESSIONS, write_app_root

#: `max_sessions` set by the `.env` file in the priority tests.
DOTENV_MAX_SESSIONS = 7
#: `max_sessions` set by the environment in the priority tests.
ENV_MAX_SESSIONS = 9
#: A proxy header name a deploy would configure.
PROXY_HEADER = "CF-Connecting-IP"
#: A ranking cap other than the CPU count of any test machine's default.
RANKING_CAP = 2


def _env(key: str) -> str:
    """Name the environment variable (and `.env` key) overriding `key`.

    Args:
        key (str): A config key.

    Returns:
        str: `AUTOWORDLE_<KEY>`.
    """
    return f"{paths.ENV_PREFIX}{key.upper()}"


def _write_dotenv(root: pathlib.Path, *lines: str) -> None:
    """Write the app root's `.env` file.

    Args:
        root (pathlib.Path): The app root.
        *lines (str): Its lines.
    """
    _ = (root / paths.DOTENV_FILE).write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_config_json_alone_with_the_code_defaults(tmp_path: pathlib.Path) -> None:
    """Without `.env` (missing is fine) or variables, `config.json` and the defaults apply."""
    conf = schemas.load_config(write_app_root(tmp_path))

    assert (conf.max_sessions, conf.default_rate_limit_per_minute) == (MAX_SESSIONS, 60)
    assert conf.client_ip_header is None


def test_dotenv_overrides_config_json(tmp_path: pathlib.Path) -> None:
    """A `.env` line wins over `config.json`."""
    root = write_app_root(tmp_path)
    _write_dotenv(root, f"{_env('max_sessions')}={DOTENV_MAX_SESSIONS}")

    assert schemas.load_config(root).max_sessions == DOTENV_MAX_SESSIONS


def test_environment_overrides_dotenv(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real environment variable wins over `.env`, in any case."""
    root = write_app_root(tmp_path)
    _write_dotenv(root, f"{_env('max_sessions')}={DOTENV_MAX_SESSIONS}")
    monkeypatch.setenv(_env("max_sessions").lower(), str(ENV_MAX_SESSIONS))

    assert schemas.load_config(root).max_sessions == ENV_MAX_SESSIONS


def test_null_and_json_lists_are_parsed(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`null` is `None` (`.env` or environment), and a list is written in JSON."""
    root = write_app_root(tmp_path, client_ip_header=PROXY_HEADER)
    _write_dotenv(root, f"{_env('client_ip_header')}=null")
    monkeypatch.setenv(_env("default_word_lengths"), "[5, 6]")

    conf = schemas.load_config(root)

    assert conf.client_ip_header is None
    assert list(conf.default_word_lengths) == [5, 6]


def test_a_header_can_be_set_from_the_environment(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Render's setting: the proxy header comes from the service's environment."""
    monkeypatch.setenv(_env("client_ip_header"), PROXY_HEADER)

    assert schemas.load_config(write_app_root(tmp_path)).client_ip_header == PROXY_HEADER


def test_an_invalid_environment_value_stops_startup_naming_the_key(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A value that doesn't validate fails at startup, naming the setting."""
    monkeypatch.setenv(_env("max_sessions"), "lots")
    app = main.create_app(write_app_root(tmp_path), setup_logging=False)

    with pytest.raises(ValidationError, match="max_sessions"), TestClient(app):
        pass


def test_a_misspelled_dotenv_key_is_rejected(tmp_path: pathlib.Path) -> None:
    """A typo in an `AUTOWORDLE_*` line of `.env` fails instead of being ignored."""
    root = write_app_root(tmp_path)
    _write_dotenv(root, f"{_env('max_sesions')}={DOTENV_MAX_SESSIONS}")

    with pytest.raises(ValidationError, match="max_sesions"):
        _ = schemas.load_config(root)


def test_unrelated_variables_are_ignored(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Variables without the prefix, in `.env` or the environment, aren't settings."""
    root = write_app_root(tmp_path)
    _write_dotenv(root, "MAX_SESSIONS=1")
    monkeypatch.setenv(_env("not_a_setting"), "1")

    assert schemas.load_config(root).max_sessions == MAX_SESSIONS


def test_the_app_root_variable_is_not_a_setting(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """`AUTOWORDLE_APP_ROOT` shares the prefix but isn't read as an `app_root` key.

    In the environment it locates the app; in `.env` (found through it) it can't, so it's
    ignored with a warning instead of failing as an unknown key.
    """
    root = write_app_root(tmp_path)
    monkeypatch.setenv(paths.APP_ROOT_ENV_VAR, str(root))
    _write_dotenv(root, f"{paths.APP_ROOT_ENV_VAR}={root}")

    with caplog.at_level(logging.WARNING, logger=schemas.logger.name):
        conf = schemas.load_config(paths.get_app_root())

    assert conf.max_sessions == MAX_SESSIONS
    assert [record.name for record in caplog.records] == [schemas.logger.name]


def test_the_ranking_cap_is_applied_at_startup(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`max_concurrent_rankings` sets the solver's bound when the app starts."""
    # Restored after the test: the bound is process-wide.
    monkeypatch.setattr(solver.RANKING_SLOTS, "count", solver.RANKING_SLOTS.count)
    monkeypatch.setattr(solver.RANKING_SLOTS, "semaphore", solver.RANKING_SLOTS.semaphore)
    monkeypatch.setenv(_env("max_concurrent_rankings"), str(RANKING_CAP))

    with TestClient(main.create_app(write_app_root(tmp_path), setup_logging=False)):
        count = solver.RANKING_SLOTS.count

    assert count == RANKING_CAP


def test_no_ranking_cap_means_one_per_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without a cap, the bound is the usable CPU count."""
    monkeypatch.setattr(solver.RANKING_SLOTS, "count", solver.RANKING_SLOTS.count)
    monkeypatch.setattr(solver.RANKING_SLOTS, "semaphore", solver.RANKING_SLOTS.semaphore)

    solver.limit_concurrent_rankings(None)

    assert solver.RANKING_SLOTS.count == solver.ranking_slots()


#: The documented `.env` template, at the repository root.
ENV_EXAMPLE = pathlib.Path(__file__).parents[1] / ".env.example"


@pytest.mark.parametrize("key", list(schemas.AppConfig.model_fields))
def test_every_setting_is_in_the_env_template(key: str) -> None:
    """`.env.example` shows a commented line for every setting."""
    assert f"\n# {_env(key)}=" in ENV_EXAMPLE.read_text(encoding="utf-8")


def test_the_env_template_lines_validate(tmp_path: pathlib.Path) -> None:
    """Uncommented, every `.env.example` line is a valid override."""
    root = write_app_root(tmp_path)
    lines = ENV_EXAMPLE.read_text(encoding="utf-8").splitlines()
    commented_out = f"# {paths.ENV_PREFIX}"
    _write_dotenv(
        root, *(line.removeprefix("# ") for line in lines if line.startswith(commented_out))
    )

    assert schemas.load_config(root).client_ip_header == PROXY_HEADER
