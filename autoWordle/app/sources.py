#!/usr/bin/env python3
"""Application sources: `config.json` plus every language's word list and solver data.

`AppSources` is loaded once per process and shared by every request; this
module also keeps it current when solver data appears on disk later (built by
another worker), and derives the JSON-safe view the frontend gets.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import logging
import threading
from typing import TYPE_CHECKING, Literal, overload

from autoWordle.app import paths, schemas
from autoWordle.modules import helpers, statics, word_codec

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Iterable

logger = logging.getLogger(__name__)

# Serializes the slow path of `refresh_lang_launcher_if_stale`, so concurrent
# requests (routes run in a thread pool) don't each load the same launcher, and
# every install of a launcher. Reentrant: the refresh installs while holding it.
_REFRESH_LOCK = threading.RLock()


@overload
def init_app_sources(
    app_root: "pathlib.Path | None" = None, client: Literal[False] = False
) -> schemas.AppSources: ...
@overload
def init_app_sources(
    app_root: "pathlib.Path | None" = None, *, client: Literal[True]
) -> schemas.AppSourcesClientView: ...
def init_app_sources(
    app_root: "pathlib.Path | None" = None, client: bool = False
) -> schemas.AppSources | schemas.AppSourcesClientView:
    """Load `config.json` and every available language's word list / solver data.

    `client` picks not just the runtime values but the returned Pydantic
    *type*: `client=False` (default) returns `AppSources`, whose
    `PrecomputedEntry.lang_launcher` is always a real `LangLauncher` (or
    `None`) - never a string placeholder, so callers like
    `create_game_session` don't need to account for a case that can't happen
    on this path. `client=True` returns the distinct, JSON-serializable
    `AppSourcesClientView` instead (string placeholders throughout, no live
    objects), suitable for exposing to a frontend.

    Args:
        app_root (pathlib.Path | None): Directory `config.json` and the configured data folder are
            resolved relative to. Defaults to `paths.get_app_root()`.
        client (bool): When `True`, build the JSON-serializable client view instead.

    Returns:
        schemas.AppSources | schemas.AppSourcesClientView: Assembled
        application configuration and sources.
    """
    app_root = app_root or paths.get_app_root()
    conf = schemas.load_config(app_root)

    data_folder = app_root / conf.data_folder
    # Plain word lists are ``*.txt``; a completed exhaustive precomputation for
    # a given (language, word_length) always leaves a ``*_info.csv`` sidecar
    # (see `helpers.save_words_information`/`helpers.get_data_paths`), which is
    # what marks that combination as available. These used to both be sourced
    # from a single ``*.txt`` glob split on "contains an underscore", which
    # never matched anything since no ``.txt`` file is ever named that way -
    # exhaustive data was silently never discovered.
    lang_files = list(data_folder.glob("*.txt"))
    exhaustive_files = list(data_folder.glob("*_info.csv"))

    langs_raw = helpers.init_lang_app_data(
        lang_files,
        exhaustive_files,
        conf.default_word_lengths,
        client=client,
        use_compendium=conf.use_compendium,
    )
    game_modes = {mode.name: mode.value for mode in statics.GameMode}

    if client:
        client_langs = {
            lang: schemas.LangSourceClient.model_validate(
                {**source, "word_lengths": _allowed(conf, source["word_lengths"])}
            )
            for lang, source in langs_raw.items()
        }
        return schemas.AppSourcesClientView(langs=client_langs, game_modes=game_modes)

    langs = {lang: schemas.LangSource.model_validate(source) for lang, source in langs_raw.items()}
    return schemas.AppSources(config=conf, langs=langs, game_modes=game_modes)


def refresh_lang_launcher_if_stale(
    app_sources: schemas.AppSources, lang: str, word_length: int
) -> helpers.LangLauncher | None:
    """Look up `(lang, word_length)`'s `LangLauncher`, loading exhaustive data newly on disk.

    `app_sources` is a plain in-memory structure shared across a single
    process, unlike the session and precompute job stores (SQLite-backed
    specifically to stay correct across multiple `uvicorn` workers) - a build
    completed by `run_precompute_job` on a *different* worker mutates only
    that worker's own copy, so this worker's `app_sources` never learns about
    it on its own. Rather than re-scanning the whole data folder and
    re-parsing every language's word list on every request (what
    `init_app_sources` does) to catch that, this does exactly one cheap
    `Path.exists()` check for the specific combination being asked about, and
    only pays the cost of actually loading it if that check indicates
    something changed - `LangLauncher.compute_words_information` itself loads
    the existing sidecar rather than recomputing it, since the marker file
    already exists by the time this calls it.

    Args:
        app_sources (schemas.AppSources): Shared, mutable application sources.
        lang (str): Language stem.
        word_length (int): Word length.

    Returns:
        helpers.LangLauncher | None: The (possibly freshly loaded) launcher,
        or `None` if `lang` isn't known at all or its list has no word of
        `word_length`.
    """
    lang_source = app_sources.langs.get(lang)
    if lang_source is None:
        return None

    precomputed = lang_source.pre_computed.get(str(word_length))
    if (ranked := _ranked_launcher(precomputed)) is not None:
        return ranked  # already loaded with real exhaustive data - fast path, no disk I/O

    lang_path = precomputed.path if precomputed is not None else lang_source.path
    _, words_information_file = word_codec.get_data_paths(lang_path, word_length)

    if not words_information_file.exists():
        # Nothing new on disk either - return whatever's already loaded (a
        # bare, PLAY-only launcher for this length), or load one now.
        if precomputed is not None:
            return precomputed.lang_launcher
        return _install_play_launcher(app_sources, lang, word_length)

    with _REFRESH_LOCK:
        # Another thread may have loaded it while this one waited for the lock.
        if (ranked := _ranked_launcher(lang_source.pre_computed.get(str(word_length)))) is not None:
            return ranked

        logger.info(
            "Detected exhaustive data for %s/%d built elsewhere - loading it", lang, word_length
        )
        return install_ranked_launcher(app_sources, lang, word_length)


def install_ranked_launcher(
    app_sources: schemas.AppSources,
    lang: str,
    word_length: int,
    progress_callback: "Callable[[float, float], None] | None" = None,
) -> helpers.LangLauncher:
    """Load `(lang, word_length)`'s ranking (building it if it's not on disk) and install it.

    Shared by the refresh above and by a precompute build. The (possibly long)
    load runs outside `_REFRESH_LOCK`; swapping the entry in takes it, so it
    never interleaves with a refresh's check-then-install.

    Args:
        app_sources (schemas.AppSources): Shared application sources, updated in place.
        lang (str): Language stem, a known language.
        word_length (int): Word length.
        progress_callback (Callable[[float, float], None] | None): Forwarded to the
            build, if one runs.

    Returns:
        helpers.LangLauncher: The launcher now in `app_sources`.
    """
    lang_path = app_sources.langs[lang].path
    launcher = helpers.LangLauncher(
        lang_path,
        compute_best_opening=True,
        word_length=word_length,
        progress_callback=progress_callback,
        use_compendium=app_sources.config.use_compendium,
    )
    with _REFRESH_LOCK:
        # A single item assignment: readers iterating `pre_computed` take a
        # `list()` snapshot first (see `build_client_view`).
        app_sources.langs[lang].pre_computed[str(word_length)] = schemas.PrecomputedEntry(
            path=lang_path, length=word_length, lang_launcher=launcher, has_exhaustive_data=True
        )
    return launcher


def _install_play_launcher(
    app_sources: schemas.AppSources, lang: str, word_length: int
) -> helpers.LangLauncher | None:
    """Load a PLAY-only launcher for a length the word list has words of, but not loaded yet.

    Startup only loads `default_word_lengths` and built lengths; a PLAY game
    needs nothing but the word list, so any other length it has words of is
    loaded on first use (tens of milliseconds) instead of being refused.

    Checked here, not left to the callers: a stored session (or a queued
    build) may name a length the server no longer allows after a config change.

    Args:
        app_sources (schemas.AppSources): Shared application sources, updated in place.
        lang (str): Language stem, a known language.
        word_length (int): Word length.

    Returns:
        helpers.LangLauncher | None: The launcher, or `None` if the list has no
        word of this length or the length is outside
        `min_word_length`..`max_word_length`.
    """
    lang_source = app_sources.langs[lang]
    if word_length not in lang_source.word_lengths or not app_sources.config.allows(word_length):
        return None

    with _REFRESH_LOCK:
        # Another thread may have loaded it while this one waited for the lock.
        entry = lang_source.pre_computed.get(str(word_length))
        if entry is not None:
            return entry.lang_launcher
        logger.info("Loading <%s> at %d letters for PLAY games", lang, word_length)
        launcher = helpers.LangLauncher(
            lang_source.path,
            word_length=word_length,
            use_compendium=app_sources.config.use_compendium,
        )
        lang_source.pre_computed[str(word_length)] = schemas.PrecomputedEntry(
            path=lang_source.path, length=word_length, lang_launcher=launcher
        )
    return launcher


def _allowed(config: schemas.AppConfig, word_lengths: "Iterable[int]") -> list[int]:
    """Keep the word lengths the server accepts, in increasing order.

    Args:
        config (schemas.AppConfig): The server settings (`min_word_length`..`max_word_length`).
        word_lengths (Iterable[int]): Lengths a word list has words of.

    Returns:
        list[int]: The allowed ones, sorted.
    """
    return sorted(length for length in word_lengths if config.allows(length))


def close_lang_launchers(app_sources: schemas.AppSources) -> None:
    """Close every loaded `LangLauncher` (the legacy compendium's SQLite connections).

    Args:
        app_sources (schemas.AppSources): Application sources, no longer in use.
    """
    for lang_source in app_sources.langs.values():
        for entry in lang_source.pre_computed.values():
            if entry.lang_launcher is not None:
                entry.lang_launcher.close()


def _ranked_launcher(entry: schemas.PrecomputedEntry | None) -> helpers.LangLauncher | None:
    """Return `entry`'s launcher if it holds the exhaustive ranking (SOLVE/ASSISTED data).

    Args:
        entry (schemas.PrecomputedEntry | None): A loaded language/word-length entry.

    Returns:
        helpers.LangLauncher | None: The launcher, or `None` if absent or PLAY-only.
    """
    if entry is None or entry.lang_launcher is None or not entry.lang_launcher.words_information:
        return None
    return entry.lang_launcher


def build_client_view(app_sources: schemas.AppSources) -> schemas.AppSourcesClientView:
    """Build the client-safe view directly from the already-loaded `app_sources`.

    Used by `GET /get_app_sources` instead of a fresh `init_app_sources(client=True)`
    call, which re-globs the data folder and re-parses every language's word
    list from scratch on every single request - real, if not hot-path,
    redundant work for state that's already resident in memory. Each already-known
    combination is refreshed on-demand first (see `refresh_lang_launcher_if_stale`),
    so a build completed by a different worker still becomes visible without
    a restart - only a brand new *language* (a `.txt` file dropped in while
    the app is running) needs a restart to be discovered, same as before.

    Args:
        app_sources (schemas.AppSources): Shared, mutable application sources.

    Returns:
        schemas.AppSourcesClientView: JSON-serializable view (string
        placeholders throughout, no live objects).
    """
    # `list()` snapshots: precompute builds and refreshes running in other
    # threads may add an entry while this iterates.
    for lang, lang_source in list(app_sources.langs.items()):
        for word_length_str in list(lang_source.pre_computed):
            _ = refresh_lang_launcher_if_stale(app_sources, lang, int(word_length_str))

    # Built explicitly, not via LangSourceClient.model_validate(lang_source):
    # `pre_computed` entries hold real `LangLauncher` instances here, and
    # Pydantic has no built-in way to coerce those into the client's `str`
    # placeholder field on its own - `init_lang_app_data`'s own client=True
    # branch sidesteps this the same way, by building the placeholder string
    # itself rather than leaning on validation to do it. `.name`, not the
    # full path, for the same reason `init_lang_app_data`'s client branch
    # uses `lang_file.name` - the server's absolute filesystem layout isn't
    # something a client response should expose.
    client_langs = {}
    for lang, lang_source in list(app_sources.langs.items()):
        client_pre_computed = {
            word_length_str: schemas.PrecomputedEntryClient(
                path=entry.path.name,
                length=entry.length,
                lang_launcher=str(entry.lang_launcher)
                if entry.lang_launcher is not None
                else "None",
                has_exhaustive_data=entry.has_exhaustive_data,
            )
            for word_length_str, entry in list(lang_source.pre_computed.items())
        }
        client_langs[lang] = schemas.LangSourceClient(
            path=lang_source.path.name,
            word_lengths=_allowed(app_sources.config, lang_source.word_lengths),
            pre_computed=client_pre_computed,
        )

    return schemas.AppSourcesClientView(langs=client_langs, game_modes=app_sources.game_modes)
