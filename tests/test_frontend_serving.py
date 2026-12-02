#!/usr/bin/env python3
"""Serving the frontend: versioned URLs in the index page, and the cache headers of every answer."""

import json
import pathlib
import re
import shutil
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient

from autoWordle import main
from autoWordle.webapp import frontend
from tests.api_support import APP_SOURCES_URL, PROGRESS_URL, VERSION_URL
from tests.support import LANG, WORD_LENGTH

if TYPE_CHECKING:
    from collections.abc import Iterator

#: The repository's frontend, copied into each test's app root.
REPO_FRONTEND = pathlib.Path(__file__).parents[1] / main.FRONTEND_DIR
#: The entry module the index page loads.
ENTRY_MODULE = "/js/app.js"
#: A stylesheet the index page links.
STYLESHEET = "/css/base.css"
#: Files the page uses without a version in their URL.
UNVERSIONED_FILES = ("/icon.svg", "/manifest.json")
#: A version no file has.
STALE_VERSION = "0123456789abcdef"
#: The page's import map.
_IMPORT_MAP = re.compile(r'<script type="importmap">(.*?)</script>')
#: The page's preload links.
_PRELOAD = re.compile(r'<link rel="modulepreload" href="([^"]+)">')


@pytest.fixture(name="site_root")
def site_root_fixture(test_app_root: pathlib.Path) -> pathlib.Path:
    """Copy the real frontend into the test app root.

    Args:
        test_app_root (pathlib.Path): The throwaway app root.

    Returns:
        pathlib.Path: The copied frontend directory.
    """
    return pathlib.Path(shutil.copytree(REPO_FRONTEND, test_app_root / main.FRONTEND_DIR))


@pytest.fixture(name="site")
def site_fixture(test_app_root: pathlib.Path, site_root: pathlib.Path) -> "Iterator[TestClient]":
    """Start the app on the app root holding the real frontend.

    Args:
        test_app_root (pathlib.Path): The throwaway app root.
        site_root (pathlib.Path): Its frontend (copied first).

    Yields:
        TestClient: A client of the started application.
    """
    assert site_root.is_dir()
    with TestClient(main.create_app(test_app_root, setup_logging=False)) as client:
        yield client


def _modules(site_root: pathlib.Path) -> set[str]:
    """List the frontend's modules by URL path.

    Args:
        site_root (pathlib.Path): The frontend directory.

    Returns:
        set[str]: Their paths ("/js/app.js").
    """
    return {"/" + file.relative_to(site_root).as_posix() for file in site_root.rglob("*.js")}


def _import_map(page: str) -> dict[str, str]:
    """Read the import map of the served index page.

    Args:
        page (str): The page.

    Returns:
        dict[str, str]: Plain module URL to versioned URL.
    """
    found = _IMPORT_MAP.search(page)
    assert found is not None
    return json.loads(found.group(1))["imports"]


def test_every_module_is_mapped_and_preloaded(site: TestClient, site_root: pathlib.Path) -> None:
    """The import map and the preload links cover every module on disk, versioned."""
    page = site.get("/").text
    imports = _import_map(page)

    assert set(imports) == _modules(site_root)
    assert all(
        re.fullmatch(rf"{re.escape(path)}\?v=[0-9a-f]{{16}}", url) for path, url in imports.items()
    )
    assert set(_PRELOAD.findall(page)) == set(imports.values())
    assert page.index('type="importmap"') < page.index('rel="modulepreload"')


def test_the_entry_module_and_stylesheets_are_versioned(site: TestClient) -> None:
    """The page's own script and stylesheet links carry the same versions as the map."""
    page = site.get("/").text
    entry = _import_map(page)[ENTRY_MODULE]

    assert f'src="{entry}"' in page
    assert re.search(rf'href="{re.escape(STYLESHEET)}\?v=[0-9a-f]{{16}}"', page) is not None
    assert 'href="css/' not in page


def test_the_index_page_is_revalidated(site: TestClient) -> None:
    """The page is `no-cache` with an ETag; the same ETag gets a 304 without a body."""
    page = site.get("/")
    again = site.get("/", headers={"If-None-Match": page.headers["etag"]})

    assert page.headers["cache-control"] == "no-cache"
    assert (again.status_code, again.content) == (304, b"")
    assert site.get(f"/{frontend.INDEX_FILE}").text == page.text


def test_a_versioned_file_is_cached_for_good(site: TestClient) -> None:
    """The current version's URL is immutable for a year."""
    versioned = _import_map(site.get("/").text)[ENTRY_MODULE]

    answer = site.get(versioned)

    assert answer.status_code == 200
    assert answer.headers["cache-control"] == "public, max-age=31536000, immutable"


@pytest.mark.parametrize(
    "url", [ENTRY_MODULE, f"{ENTRY_MODULE}?v={STALE_VERSION}", *UNVERSIONED_FILES]
)
def test_an_unversioned_or_stale_url_is_revalidated(site: TestClient, url: str) -> None:
    """Without the current version in its URL, a file is served but revalidated each time."""
    answer = site.get(url)

    assert (answer.status_code, answer.headers["cache-control"]) == (200, "no-cache")


def test_a_module_missing_from_the_map_still_loads(
    site: TestClient, site_root: pathlib.Path
) -> None:
    """A file added after startup has no version: it's served plainly, revalidated."""
    _ = (site_root / "js" / "late.js").write_text("export const LATE = 1;\n", encoding="utf-8")

    answer = site.get("/js/late.js")

    assert (answer.status_code, answer.headers["cache-control"]) == (200, "no-cache")


@pytest.mark.parametrize("url", [VERSION_URL, APP_SOURCES_URL])
def test_api_answers_are_never_stored(site: TestClient, url: str) -> None:
    """Session and server state must not be reused from a cache."""
    assert site.get(url).headers["cache-control"] == "no-store"


def test_the_progress_stream_is_not_cached(site: TestClient) -> None:
    """The progress stream is `no-cache`, like a stream, not `no-store`."""
    answer = site.get(PROGRESS_URL, params={"lang": LANG, "word_length": WORD_LENGTH})

    assert answer.headers["content-type"].startswith("text/event-stream")
    assert answer.headers["cache-control"] == "no-cache"


def test_a_changed_file_gets_a_new_version(site_root: pathlib.Path) -> None:
    """Only the edited file's version changes."""
    before = frontend.load_frontend(site_root).versions
    module = site_root / ENTRY_MODULE.lstrip("/")
    _ = module.write_text(module.read_text(encoding="utf-8") + "\n// edited\n", encoding="utf-8")

    after = frontend.load_frontend(site_root).versions

    assert {path for path in before if before[path] != after[path]} == {ENTRY_MODULE}
