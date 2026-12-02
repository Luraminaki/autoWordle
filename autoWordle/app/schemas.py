#!/usr/bin/env python3
"""Core Pydantic domain models: app configuration, app sources, and session metadata.

These are the models `autoWordle.app.models` itself depends on, independent of
any web transport. HTTP request/response contracts for the FastAPI routes live
in the companion `webapp.api_schemas` module instead.

Hot-path, high-cardinality internal structures (word/pattern tuples, pattern
compendia, candidate pools in `modules.computing`) are deliberately kept as
plain tuples/dicts/sets rather than modeled here: they never cross a
serialization boundary individually and wrapping them in Pydantic would add
per-item validation overhead for millions of entries with no contract benefit.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import logging
import pathlib
from typing import TYPE_CHECKING, Any, ClassVar, Literal, Self, override

from pydantic import BaseModel, ConfigDict, Field, model_validator
from pydantic_settings import (
    BaseSettings,
    DotEnvSettingsSource,
    SettingsConfigDict,
)

from autoWordle.app import paths
from autoWordle.modules import statics
from autoWordle.modules.helpers import LangLauncher

if TYPE_CHECKING:
    from pydantic_settings import (
        PydanticBaseSettingsSource,
    )

logger = logging.getLogger(__name__)


class _DotEnvSource(DotEnvSettingsSource):
    """The `.env` source, minus `AUTOWORDLE_APP_ROOT` (not a config key, see `paths`)."""

    @override
    def __call__(self) -> dict[str, Any]:
        """Read the `.env` file's `AUTOWORDLE_*` lines, dropping the app root one.

        Returns:
            dict[str, Any]: The values, by lowercase key.
        """
        data = super().__call__()
        if data.pop(_APP_ROOT_KEY, None) is not None:
            logger.warning("%s has no effect in %s: ignored", paths.APP_ROOT_ENV_VAR, self.env_file)
        return data


#: What `AUTOWORDLE_APP_ROOT` reads as once its prefix is stripped.
_APP_ROOT_KEY = paths.APP_ROOT_ENV_VAR.removeprefix(paths.ENV_PREFIX).lower()


class AppConfig(BaseSettings):
    """The app's settings: `config.json`, overridden by `.env`, overridden by the environment.

    Every key can be set as `AUTOWORDLE_<KEY>` (any case) in the environment or
    in the `.env` file next to `config.json`. Priority, highest first: the
    environment, `.env`, `config.json`, then the defaults below (see
    `load_config`). Environment values are text: `null` means `None`, and a
    list is written in JSON (`[5, 6]`).

    Deliberately has no `version` field - that's not user-configurable, it's
    a fact about which code is installed, so it's read from package metadata
    instead (`paths.get_app_version`) rather than duplicated here.
    """

    # `extra="forbid"`: a misspelled key in `config.json`, or a misspelled
    # `AUTOWORDLE_*` line in `.env`, would otherwise be silently ignored, leaving
    # its setting at the default without any warning. Other variables (the
    # environment's, or a `.env` line without the prefix) are not ours: ignored.
    model_config: ClassVar[SettingsConfigDict] = SettingsConfigDict(
        env_prefix=paths.ENV_PREFIX,
        case_sensitive=False,
        extra="forbid",
        env_parse_none_str="null",
        env_file_encoding="utf-8",
        dotenv_filtering="match_prefix",
    )

    service_id: str
    logging_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
    data_folder: str
    # Keys are matched case-insensitively: `config.json` can keep `MAX_SESSIONS`.
    max_sessions: int = Field(gt=0)
    session_ttl_seconds: int = Field(gt=0)
    # Defaulted (not required) so existing config.json files keep working
    # unchanged - these are new knobs, not a breaking change to the schema.
    default_rate_limit_per_minute: int = Field(gt=0, default=60)
    precompute_rate_limit_per_minute: int = Field(gt=0, default=5)
    # Word lengths a `LangLauncher` is always built for (in each language whose
    # word list has words of that length), on top of any already precomputed
    # (`*_info.csv`-marked) lengths discovered on disk.
    # Without this, a fresh install with no precomputed sidecars yet would
    # never build a `LangLauncher` for any language at all - not even for
    # GAME_MODE_PLAY, which needs nothing but the plain word list.
    default_word_lengths: tuple[int, ...] | list[int] = Field(default_factory=lambda: [5])
    # Word lengths the API accepts (sessions, precompute): the solver's memory
    # and time grow fast with the length, so an unbounded one could exhaust the
    # server. Capped by what the solver's pattern codes can represent at all.
    min_word_length: int = Field(default=4, gt=0, le=statics.MAX_SUPPORTED_WORD_LENGTH)
    max_word_length: int = Field(default=8, gt=0, le=statics.MAX_SUPPORTED_WORD_LENGTH)
    # Back the solver with a precomputed per-language SQLite pattern compendium
    # (`autoWordle.legacy`) instead of computing patterns on the fly with numpy.
    use_compendium: bool = False
    # Request header holding the real client address, set by the reverse proxy
    # in front of the app; `None` (the default) to use the TCP peer address.
    # Render puts Cloudflare in front of every web service, and Cloudflare sets
    # `CF-Connecting-IP` itself (rejecting requests that send their own), unlike
    # `X-Forwarded-For`, whose entries a client can forge. Only safe behind a
    # proxy that sets it: anywhere else a client could pick its own address.
    client_ip_header: str | None = None
    # Most solver rankings running at once (each takes ~10-15 MB); `None` for one
    # per CPU this process may use. A container can report the host's CPUs.
    max_concurrent_rankings: int | None = Field(default=None, ge=1)

    @classmethod
    @override
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: "PydanticBaseSettingsSource",
        env_settings: "PydanticBaseSettingsSource",
        dotenv_settings: "PydanticBaseSettingsSource",
        file_secret_settings: "PydanticBaseSettingsSource",
    ) -> tuple["PydanticBaseSettingsSource", ...]:
        """Order the sources: environment, then `.env`, then `config.json` (the init values).

        Args:
            settings_cls (type[BaseSettings]): This class.
            init_settings (PydanticBaseSettingsSource): The values passed in (`config.json`'s).
            env_settings (PydanticBaseSettingsSource): The process environment.
            dotenv_settings (PydanticBaseSettingsSource): The `.env` file given as `_env_file`.
            file_secret_settings (PydanticBaseSettingsSource): Secret files (none configured).

        Returns:
            tuple[PydanticBaseSettingsSource, ...]: The sources, highest priority first.
        """
        env_file = (
            dotenv_settings.env_file if isinstance(dotenv_settings, DotEnvSettingsSource) else None
        )
        dotenv = _DotEnvSource(settings_cls, env_file=env_file)
        # The secrets source stays last; it reads nothing, no `secrets_dir` being set.
        return env_settings, dotenv, init_settings, file_secret_settings

    @model_validator(mode="after")
    def _check_word_lengths(self) -> Self:
        """Check the word length range is ordered and holds the default lengths.

        Returns:
            Self: The validated config.

        Raises:
            ValueError: If `min_word_length > max_word_length`, or a default
                word length falls outside that range.
        """
        if self.min_word_length > self.max_word_length:
            raise ValueError(
                f"min_word_length ({self.min_word_length}) must not exceed "
                + f"max_word_length ({self.max_word_length})"
            )
        outside = [length for length in self.default_word_lengths if not self.allows(length)]
        if outside:
            raise ValueError(f"default_word_lengths {outside} outside the allowed word lengths")
        return self

    def allows(self, word_length: int) -> bool:
        """Tell whether `word_length` is within the configured range.

        Args:
            word_length (int): Word length to check.

        Returns:
            bool: `True` if `min_word_length <= word_length <= max_word_length`.
        """
        return self.min_word_length <= word_length <= self.max_word_length


def load_config(app_root: pathlib.Path) -> AppConfig:
    """Load the app's settings from `app_root`: `config.json`, `.env` and the environment.

    Args:
        app_root (pathlib.Path): Directory holding `config.json` and, optionally, `.env`.

    Returns:
        AppConfig: The validated settings (see `AppConfig` for the priority order).

    Raises:
        FileNotFoundError: If `app_root` has no `config.json`.
    """
    values: dict[str, Any] = paths.load_json_config(app_root / paths.CONFIG_FILE)
    # `_env_file` is `BaseSettings`' documented argument for the `.env` path; passed
    # in the mapping because the type checker only sees the fields in the signature.
    values["_env_file"] = app_root / paths.DOTENV_FILE
    return AppConfig(**values)


class PrecomputedEntry(BaseModel):
    """A single word-length's precomputed solver data for one language.

    Only ever built via `init_app_sources(client=False)`, where
    `lang_launcher` is always a real `LangLauncher` (or `None`) - never a
    string placeholder, unlike `PrecomputedEntryClient`.
    """

    model_config: ClassVar[ConfigDict] = ConfigDict(arbitrary_types_allowed=True)

    path: pathlib.Path
    length: int
    lang_launcher: LangLauncher | None = None
    has_exhaustive_data: bool = False


class LangSource(BaseModel):
    """One language's word list plus any precomputed solver data."""

    model_config: ClassVar[ConfigDict] = ConfigDict(arbitrary_types_allowed=True)

    path: pathlib.Path
    # Every length the word list has at least one word of (loaded or not): a
    # PLAY launcher is loaded on demand for one inside the allowed range.
    word_lengths: list[int] = Field(default_factory=list)
    pre_computed: dict[str, PrecomputedEntry] = Field(default_factory=dict)


class AppSources(BaseModel):
    """Full in-process application state assembled at startup."""

    model_config: ClassVar[ConfigDict] = ConfigDict(arbitrary_types_allowed=True)

    config: AppConfig
    langs: dict[str, LangSource]
    game_modes: dict[str, str]


class PrecomputedEntryClient(BaseModel):
    """Client-safe (JSON-serializable) view of `PrecomputedEntry`."""

    path: str
    length: int
    lang_launcher: str
    has_exhaustive_data: bool = False


class LangSourceClient(BaseModel):
    """Client-safe (JSON-serializable) view of `LangSource`."""

    path: str
    # The lengths the setup screen offers: those the word list has words of,
    # inside the server's `min_word_length`..`max_word_length`.
    word_lengths: list[int] = Field(default_factory=list)
    pre_computed: dict[str, PrecomputedEntryClient] = Field(default_factory=dict)


class AppSourcesClientView(BaseModel):
    """Client-safe (JSON-serializable) view of `AppSources`, returned by `/get_app_sources`.

    No `config`: the frontend doesn't read it, and it holds server settings
    (data folder, rate limits, the trusted proxy header) a client has no use for.
    """

    langs: dict[str, LangSourceClient]
    game_modes: dict[str, str]


# ------------------------------------------------------------------ session state


class GameSessionMeta(BaseModel):
    """JSON-serializable metadata for a single game session.

    The live, mutable solving state (`modules.wordle.Wordle` instance) is kept
    out of this model and stored alongside it on `models.GameSession` instead,
    since it holds large sets/tuples that must not be copied or re-validated
    on every mutation.

    `lang`/`word_length` identify which `LangLauncher` the session's `Wordle`
    instance was built against - needed by `app.session_store` to look up the
    right (already-loaded) `LangLauncher` from `AppSources` when rehydrating a
    session from storage, since that live object itself is never persisted.
    """

    session_uuid: str
    lang: str
    word_length: int = Field(gt=0)
    game_mode: statics.GameMode
    max_tries: int = Field(gt=0)
    current_tries: int = 0
    guesses: list[str] = Field(default_factory=list)
    patterns: list[str] = Field(default_factory=list)
    created_timestamp: int
    last_active_timestamp: int


class GuessStats(BaseModel):
    """Elimination/solver statistics computed for one guess.

    Returned by `models.get_guess_stats`; shaped into the
    `webapp.api_schemas.GuessStatsResponse` HTTP response by the route handler.
    """

    # Candidates remaining; `pool_words` lists only the best of them
    # (`display.HINT_CANDIDATES_SHOWN`), as `elimination_suggestions` lists only
    # the best of each group (`display.HINT_SUGGESTIONS_SHOWN`), whose sizes are in
    # `elimination_counts`: the answer carries what the hints panel shows.
    pool_size: int = 0
    pool_words: list[dict[str, float]] = Field(default_factory=list)
    pool_letters: list[str] = Field(default_factory=list)
    pool_letters_dupes: dict[str, int] = Field(default_factory=dict)
    elimination_suggestions: dict[int, list[dict[str, float]]] = Field(default_factory=dict)
    elimination_counts: dict[int, int] = Field(default_factory=dict)
    # The single highest-entropy next guess (`wordle.Wordle.best_guesses[0]`) -
    # pool-only while the pool is still large, full-dictionary-vs-current-pool
    # once it's small enough to be worth the extra cost (see
    # `wordle.FULL_SCAN_POOL_THRESHOLD`). Distinct from `elimination_suggestions`,
    # which buckets candidates by unknown-letter coverage for a human to choose
    # between - this is "just tell me the best move" instead.
    best_guess: dict[str, float] | None = None
    information: float = 0.0
