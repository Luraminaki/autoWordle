#!/usr/bin/env python3
"""Serve the static frontend with content-versioned URLs and the matching cache headers.

At startup every stylesheet and module of the frontend is hashed. The index page
is rewritten once: its stylesheet and script URLs get `?v=<hash>`, and an import
map sends every module's plain URL (what `import './api.js'` resolves to) to its
versioned one, with a `modulepreload` link per module so they download in
parallel instead of one import level at a time. A versioned URL never changes
content, so it's cached for a year (`immutable`) - unless the file was edited
since it was hashed (served `no-cache` then: restart the server to version it);
everything else is revalidated (`no-cache`), the API answers are never stored
(`no-store`), and the progress stream is `no-cache`.

The list of modules comes from the files on disk: a module added or renamed
needs no edit here, and one missing from the map (a file added while the
server runs) still loads, unversioned and revalidated.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import dataclasses
import hashlib
import json
import re
import urllib.parse
from typing import TYPE_CHECKING

from fastapi import Request, Response

if TYPE_CHECKING:
    import pathlib

    from starlette.types import ASGIApp, Message, Receive, Scope, Send

#: The page served at `/`.
INDEX_FILE = "index.html"
#: Query parameter holding a file's content hash.
VERSION_PARAM = "v"
#: Hex digits of the SHA-256 kept as a file's version: plenty to tell versions apart.
VERSION_LENGTH = 16
#: A versioned file: its content never changes under that URL.
CACHE_IMMUTABLE = "public, max-age=31536000, immutable"
#: Anything else static (the index page, the icon, the manifest): revalidate every time.
CACHE_REVALIDATE = "no-cache"
#: API answers: session state, never to be reused.
CACHE_NEVER = "no-store"
#: The prefix of the API routes.
API_PREFIX = "/api/"
#: Content type of the progress stream (an API route that keeps the `no-cache` of a stream).
EVENT_STREAM = "text/event-stream"
#: Extensions whose URLs the index page gets versioned.
VERSIONED_SUFFIXES = (".js", ".css")
#: A local stylesheet or script reference of the index page: `src="js/app.js"`.
_ASSET_REFERENCE = re.compile(r'(?P<attr>src|href)="(?P<path>[^":?#]+\.(?:js|css))"')
#: Where the import map and the preload links go.
_HEAD_END = "</head>"


def _version(content: bytes) -> str:
    """Compute a file's version: the start of its SHA-256.

    Args:
        content (bytes): The file's bytes.

    Returns:
        str: The version.
    """
    return hashlib.sha256(content).hexdigest()[:VERSION_LENGTH]


@dataclasses.dataclass(frozen=True)
class Frontend:
    """The frontend's file versions and its rewritten index page.

    Attributes:
        directory (pathlib.Path): The frontend's directory.
        versions (dict[str, str]): Version of every stylesheet and module, by its URL
            path ("/js/app.js").
        stamps (dict[str, tuple[int, int]]): Size and modification time (ns) of each of
            those files when it was hashed.
        index_html (bytes): The index page, every stylesheet and module versioned.
        index_etag (str): The index page's ETag.
    """

    directory: "pathlib.Path"
    versions: dict[str, str]
    stamps: dict[str, tuple[int, int]]
    index_html: bytes
    index_etag: str

    def is_unchanged(self, path: str) -> bool:
        """Tell whether a hashed file is still the one its version was computed from.

        The files are read at request time: one edited while the server runs is
        served with its new content under the old version, which must not be kept.

        Args:
            path (str): A versioned file's URL path.

        Returns:
            bool: Whether its size and modification time are those it was hashed with.
        """
        try:
            stat = (self.directory / path.lstrip("/")).stat()
        except OSError:  # deleted (or unreadable) since: not the hashed file any more
            return False
        return (stat.st_size, stat.st_mtime_ns) == self.stamps[path]

    def cache_control(self, path: str, query: str) -> str:
        """Choose the Cache-Control of a static file request.

        Args:
            path (str): The URL path.
            query (str): The raw query string.

        Returns:
            str: `immutable` for the current version of a file not edited since it was
            hashed, else `no-cache` (an older version's URL, or an edited file, is
            answered with the current content, not to be kept).
        """
        asked = urllib.parse.parse_qs(query).get(VERSION_PARAM)
        if asked and self.versions.get(path) == asked[0] and self.is_unchanged(path):
            return CACHE_IMMUTABLE
        return CACHE_REVALIDATE


def _module_tags(versions: dict[str, str]) -> str:
    """Build the import map and the preload links of every module.

    Args:
        versions (dict[str, str]): Version of every stylesheet and module, by URL path.

    Returns:
        str: The HTML to put at the end of the page's head.
    """
    modules = sorted(path for path in versions if path.endswith(".js"))
    imports = {path: f"{path}?{VERSION_PARAM}={versions[path]}" for path in modules}
    # The import map comes first: a module fetch started before it would turn it down.
    tags = [f'<script type="importmap">{json.dumps({"imports": imports})}</script>']
    tags += [f'<link rel="modulepreload" href="{imports[path]}">' for path in modules]
    return "\n  ".join(tags) + "\n"


def _rewrite_index(html: str, versions: dict[str, str]) -> str:
    """Version the page's own stylesheet and script URLs, and add the module tags.

    Args:
        html (str): The index page as written.
        versions (dict[str, str]): Version of every stylesheet and module, by URL path.

    Returns:
        str: The page as served.
    """

    def versioned(match: re.Match[str]) -> str:
        """Add the version to one reference to a known file.

        Args:
            match (re.Match[str]): The `attr="path"` reference.

        Returns:
            str: The reference, versioned when the file exists.
        """
        path = "/" + match["path"].removeprefix("./").lstrip("/")
        if path not in versions:
            return match[0]
        return f'{match["attr"]}="{path}?{VERSION_PARAM}={versions[path]}"'

    html = _ASSET_REFERENCE.sub(versioned, html)
    return html.replace(_HEAD_END, "  " + _module_tags(versions) + _HEAD_END, 1)


def load_frontend(frontend_dir: "pathlib.Path") -> Frontend:
    """Hash every stylesheet and module of the frontend and build the index page served at `/`.

    Args:
        frontend_dir (pathlib.Path): The frontend's directory (with its `index.html`).

    Returns:
        Frontend: The versions and the rewritten index page.
    """
    versions: dict[str, str] = {}
    stamps: dict[str, tuple[int, int]] = {}
    for file in sorted(frontend_dir.rglob("*")):
        if not file.is_file() or file.suffix not in VERSIONED_SUFFIXES:
            continue
        path = "/" + file.relative_to(frontend_dir).as_posix()
        stat = file.stat()
        stamps[path] = (stat.st_size, stat.st_mtime_ns)
        versions[path] = _version(file.read_bytes())
    index_text = (frontend_dir / INDEX_FILE).read_text(encoding="utf-8")
    index_html = _rewrite_index(index_text, versions).encode("utf-8")
    return Frontend(
        directory=frontend_dir,
        versions=versions,
        stamps=stamps,
        index_html=index_html,
        index_etag=f'"{_version(index_html)}"',
    )


def _matches_etag(if_none_match: str | None, etag: str) -> bool:
    """Tell whether an If-None-Match header names an ETag (RFC 9110: weak comparison).

    Proxies such as Cloudflare weaken ETags (`W/"..."`), and a browser may send a
    list or `*`.

    Args:
        if_none_match (str | None): The header, if any.
        etag (str): The current (strong) ETag.

    Returns:
        bool: Whether the browser's copy is the current one.
    """
    if if_none_match is None:
        return False
    tags = [tag.strip().removeprefix("W/") for tag in if_none_match.split(",")]
    return "*" in tags or etag in tags


def index_response(frontend: Frontend, request: Request) -> Response:
    """Answer the index page, or 304 when the browser already has this one.

    Args:
        frontend (Frontend): The loaded frontend.
        request (Request): The page request.

    Returns:
        Response: The page (`no-cache`, with its ETag), or a 304.
    """
    headers = {"Cache-Control": CACHE_REVALIDATE, "ETag": frontend.index_etag}
    if _matches_etag(request.headers.get("if-none-match"), frontend.index_etag):
        return Response(status_code=304, headers=headers)
    return Response(frontend.index_html, media_type="text/html", headers=headers)


class CacheHeaders:
    """ASGI middleware giving every answer its Cache-Control (unless it set one itself)."""

    def __init__(self, app: "ASGIApp", frontend: Frontend | None) -> None:
        """Wrap the application.

        Args:
            app (ASGIApp): The application.
            frontend (Frontend | None): The loaded frontend, or None when there is none.
        """
        self.app: ASGIApp = app
        self.frontend: Frontend | None = frontend

    def _policy(self, scope: "Scope", content_type: str) -> str:
        """Choose the Cache-Control of an answer.

        Args:
            scope (Scope): The request.
            content_type (str): The answer's content type.

        Returns:
            str: The header value.
        """
        path: str = scope["path"]
        if content_type.startswith(EVENT_STREAM):
            return CACHE_REVALIDATE
        if path.startswith(API_PREFIX) or self.frontend is None:
            return CACHE_NEVER
        return self.frontend.cache_control(path, scope["query_string"].decode("latin-1"))

    async def __call__(self, scope: "Scope", receive: "Receive", send: "Send") -> None:
        """Pass the request on, adding the header to the answer's start.

        Args:
            scope (Scope): The connection.
            receive (Receive): Reads the request.
            send (Send): Writes the answer.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_cache_control(message: "Message") -> None:
            """Add Cache-Control to the answer's headers when it has none.

            Args:
                message (Message): One ASGI message of the answer.
            """
            if message["type"] == "http.response.start":
                headers: list[tuple[bytes, bytes]] = list(message.get("headers", []))
                names = {name.lower() for name, _ in headers}
                if b"cache-control" not in names:
                    content_type = dict(headers).get(b"content-type", b"").decode("latin-1")
                    headers.append((b"cache-control", self._policy(scope, content_type).encode()))
                    message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_cache_control)
