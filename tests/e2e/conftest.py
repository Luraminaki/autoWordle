"""End-to-end fixtures: the real server in a subprocess, on a throwaway app root.

The server is `uvicorn` running the app factory, started once per session on a socket
this process binds (no free-port race), with its working directory, `config.json`, data
and logs all in a temporary directory: the repository's `config.json`, `data/` and root
stay untouched. Each test gets a fresh browser context (pytest-playwright's `page`), so
no stored session leaks from one test to the next.
"""

import os
import pathlib
import shutil
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from typing import TYPE_CHECKING

import pytest

from autoWordle import main
from autoWordle.app import paths, schemas
from autoWordle.modules import helpers
from tests.api_support import VERSION_URL
from tests.e2e.game_page import (
    LONG_LANG,
    LONG_WORDS,
    PAIR_LANG,
    PAIR_WORDS,
    SPARE_LANG,
    SPARE_WORDS,
    open_app,
)
from tests.support import DATA_FOLDER, MINI_WORDS_FILE, WORD_LENGTH, write_app_root

if TYPE_CHECKING:
    from collections.abc import Iterator
    from typing import IO

    from playwright.sync_api import Page

#: The repository, whose static frontend is copied into the app root the server serves.
REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
#: Interface the server listens on: loopback only.
HOST = "127.0.0.1"
#: Requests per minute allowed per client: far above what the suite sends, so no test is
#: refused by the rate limiter (the default limits are sized for real players).
RATE_LIMIT_PER_MINUTE = 100_000
#: How long the server may take to load and answer its first request.
STARTUP_TIMEOUT_SECONDS = 30.0
#: How long the server may take to stop once asked to.
SHUTDOWN_TIMEOUT_SECONDS = 10.0
#: Server output file, in the app root: shown when the server fails to start.
SERVER_LOG_FILE = "uvicorn.out"


def _setting_variable(field: str) -> str:
    """Name the environment variable overriding one `AppConfig` setting.

    Args:
        field (str): Setting name.

    Returns:
        str: Its `AUTOWORDLE_*` variable.
    """
    # A renamed setting must fail here, not leave the server on its default.
    assert schemas.AppConfig.model_fields.get(field) is not None, field
    return f"{paths.ENV_PREFIX}{field.upper()}"


def _server_environment(app_root: pathlib.Path) -> dict[str, str]:
    """Build the server's environment: the developer's `AUTOWORDLE_*` hidden, the test's set.

    Args:
        app_root (pathlib.Path): The throwaway app root.

    Returns:
        dict[str, str]: The environment.
    """
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(paths.ENV_PREFIX)}
    env[paths.APP_ROOT_ENV_VAR] = str(app_root)
    # The server runs from the app root: import the checkout's package, not an installed copy.
    env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(REPO_ROOT), env.get("PYTHONPATH"))))
    for field in ("default_rate_limit_per_minute", "precompute_rate_limit_per_minute"):
        env[_setting_variable(field)] = str(RATE_LIMIT_PER_MINUTE)
    return env


def _wait_until_serving(url: str, server: subprocess.Popen[bytes], log: pathlib.Path) -> None:
    """Block until the server answers its version route; fail with its output otherwise.

    The listening socket exists before the server starts, so the request waits in its
    backlog until the app has loaded: no polling. If the server dies, its socket closes
    and the request fails at once.

    Args:
        url (str): The server's base URL.
        server (subprocess.Popen[bytes]): The server process.
        log (pathlib.Path): Its output file.
    """
    try:
        with urllib.request.urlopen(url + VERSION_URL, timeout=STARTUP_TIMEOUT_SECONDS):
            return
    except (urllib.error.URLError, ConnectionError, TimeoutError) as error:
        server.kill()
        _ = server.wait()
        pytest.fail(f"The server did not start ({error}):\n{log.read_text(encoding='utf-8')}")


def _start_server(
    app_root: pathlib.Path, listener: socket.socket, output: "IO[bytes]"
) -> subprocess.Popen[bytes]:
    """Start uvicorn on the app factory, serving on `listener`, in `app_root`.

    Args:
        app_root (pathlib.Path): The throwaway app root: the server's working directory,
            so its log files land there too.
        listener (socket.socket): The bound, listening socket the server inherits.
        output (IO[bytes]): Where its console output goes.

    Returns:
        subprocess.Popen[bytes]: The server process.
    """
    listener.set_inheritable(True)
    factory = f"{main.__name__}:{main.create_app.__name__}"
    return subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "--factory", factory, "--fd", str(listener.fileno())],
        cwd=app_root,
        env=_server_environment(app_root),
        stdout=output,
        stderr=subprocess.STDOUT,
        pass_fds=(listener.fileno(),),
    )


def _stop(server: subprocess.Popen[bytes]) -> None:
    """Ask the server to shut down cleanly, and kill it if it doesn't in time.

    Args:
        server (subprocess.Popen[bytes]): The server process.
    """
    server.terminate()
    try:
        _ = server.wait(timeout=SHUTDOWN_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        server.kill()
        _ = server.wait()


@pytest.fixture(name="live_server", scope="session")
def live_server_fixture(tmp_path_factory: pytest.TempPathFactory) -> "Iterator[str]":
    """Serve the app (API and frontend) on the mini list and three more, for the whole session.

    Args:
        tmp_path_factory (pytest.TempPathFactory): Makes the throwaway app root.

    Yields:
        str: The server's base URL.
    """
    app_root = write_app_root(tmp_path_factory.mktemp("e2e_app_root"))
    data_folder = app_root / DATA_FOLDER
    lists = {
        lang: (data_folder / lang).with_suffix(MINI_WORDS_FILE.suffix)
        for lang in (PAIR_LANG, LONG_LANG, SPARE_LANG)
    }
    _ = lists[PAIR_LANG].write_text("\n".join(PAIR_WORDS), encoding="utf-8")
    _ = lists[LONG_LANG].write_text("\n".join(LONG_WORDS), encoding="utf-8")
    _ = lists[SPARE_LANG].write_text("\n".join(SPARE_WORDS), encoding="utf-8")
    # Solver data for the mini and pair lists (Solve/Assisted); the long and spare lists
    # have none, for the "Build solver data" button.
    for ranked in (data_folder / MINI_WORDS_FILE.name, lists[PAIR_LANG]):
        helpers.LangLauncher(ranked, compute_best_opening=True, word_length=WORD_LENGTH).close()
    _ = shutil.copytree(REPO_ROOT / main.FRONTEND_DIR, app_root / main.FRONTEND_DIR)
    log = app_root / SERVER_LOG_FILE
    with socket.create_server((HOST, 0)) as listener, log.open("wb") as output:
        server = _start_server(app_root, listener, output)
        url = f"http://{HOST}:{listener.getsockname()[1]}"
    # Closed here, the socket stays open in the server only: it closes if the server dies.
    with server:
        _wait_until_serving(url, server, log)
        yield url
        _stop(server)


@pytest.fixture
def app_page(page: "Page", live_server: str) -> "Page":
    """Open the app's setup screen in a fresh browser context.

    Args:
        page (Page): pytest-playwright's page, in a new context per test.
        live_server (str): The server's base URL.

    Returns:
        Page: The page, showing the setup screen.
    """
    open_app(page, live_server)
    return page
