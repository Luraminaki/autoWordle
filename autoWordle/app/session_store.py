#!/usr/bin/env python3
"""SQLite-backed persistent store for game sessions.

Replaces a process-local `dict`: sessions survive app restarts (as long as
the data folder does), and (thanks to WAL mode + a shared file, the same approach already
proven in `legacy.compendium_cache`) work correctly if the app ever runs
behind multiple `uvicorn` workers, since every read/write goes through
SQLite rather than an in-memory cache only one worker would see.

Every operation is a full read-through/write-through round trip (no
in-memory caching layer) - deliberately, so a different worker process
always sees the latest state. Session counts are small (`MAX_SESSIONS`) and
reads/writes happen at most once per guess, so this is not a hot path the way
`compendium_cache` is.

Each row carries a `version`, bumped by every `save`: a request saves only if
the row is still at the version it loaded, so two overlapping requests on the
same session can't both apply their change (the loser gets `False` back).

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import dataclasses
import json
import logging
import time
from threading import Lock
from typing import TYPE_CHECKING, TypedDict

from autoWordle.app import models, schemas, sources
from autoWordle.modules import computing, sqlite_utils, statics, word_codec, wordle

if TYPE_CHECKING:
    import _thread
    import pathlib
    import sqlite3

logger = logging.getLogger(__name__)


_CREATE_TABLE = """
    CREATE TABLE IF NOT EXISTS sessions (
        session_uuid TEXT PRIMARY KEY,
        lang TEXT NOT NULL,
        word_length INTEGER NOT NULL,
        game_mode TEXT NOT NULL,
        max_tries INTEGER NOT NULL,
        current_tries INTEGER NOT NULL,
        guesses TEXT NOT NULL,
        patterns TEXT NOT NULL,
        created_timestamp INTEGER NOT NULL,
        last_active_timestamp INTEGER NOT NULL,
        word INTEGER NOT NULL,
        pool_words TEXT NOT NULL,
        information REAL NOT NULL,
        letter_extractor TEXT NOT NULL,
        version INTEGER NOT NULL DEFAULT 0
    )
"""

_INSERT = """
    INSERT INTO sessions (session_uuid, lang, word_length, game_mode, max_tries, current_tries,
                          guesses, patterns, created_timestamp, last_active_timestamp,
                          word, pool_words, information, letter_extractor, version)
    VALUES (:session_uuid, :lang, :word_length, :game_mode, :max_tries, :current_tries,
            :guesses, :patterns, :created_timestamp, :last_active_timestamp,
            :word, :pool_words, :information, :letter_extractor, :version)
"""

# Only the row still at the version the caller loaded is updated (see the module docstring).
_UPDATE = """
    UPDATE sessions SET game_mode = :game_mode, max_tries = :max_tries,
        current_tries = :current_tries, guesses = :guesses, patterns = :patterns,
        last_active_timestamp = :last_active_timestamp, word = :word, pool_words = :pool_words,
        information = :information, letter_extractor = :letter_extractor,
        version = version + 1
    WHERE session_uuid = :session_uuid AND version = :version
"""

# Least recently active first; rowid breaks ties between equal (whole-second) timestamps.
_DELETE_LEAST_ACTIVE = """
    DELETE FROM sessions WHERE session_uuid IN (
        SELECT session_uuid FROM sessions
        ORDER BY last_active_timestamp ASC, rowid ASC LIMIT ?
    )
"""


class SessionRow(TypedDict):
    """One `sessions` row, by column name: what `_build_row` writes and `load` reads."""

    session_uuid: str
    lang: str
    word_length: int
    game_mode: str
    max_tries: int
    current_tries: int
    guesses: str  # JSON list of words
    patterns: str  # JSON list of emoji patterns
    created_timestamp: int
    last_active_timestamp: int
    word: int  # packed target word (`word_codec.tord_to_int`)
    pool_words: str  # JSON list of packed candidates
    information: float
    letter_extractor: str  # JSON of `computing.LetterExtractor`
    version: int


#: Every column, in `SessionRow`'s order: `load` selects them by name, not with `*`.
_COLUMNS = tuple(SessionRow.__annotations__)


class SessionStore:
    """A SQLite-backed store of `models.GameSession` objects, keyed by `session_uuid`."""

    def __init__(self, db_path: "str | pathlib.Path", app_sources: schemas.AppSources) -> None:
        """Open (creating or migrating if needed) the session database.

        Args:
            db_path (str | pathlib.Path): Path to the SQLite file.
            app_sources (schemas.AppSources): Assembled application sources, used to look up the
                live `LangLauncher` a stored session belongs to by
                `lang`/`word_length` when rehydrating it.
        """
        self.app_sources: schemas.AppSources = app_sources
        self.lock: _thread.LockType = Lock()
        self.db: sqlite3.Connection = sqlite_utils.open_connection(str(db_path))

        with self.lock, sqlite_utils.transaction(self.db):
            _ = self.db.execute(_CREATE_TABLE)
            # A database created before the lost-update guard has no `version` column yet.
            sqlite_utils.add_missing_column(
                self.db, "sessions", "version", "INTEGER NOT NULL DEFAULT 0"
            )

    @staticmethod
    def _build_row(session: models.GameSession) -> SessionRow:
        """Build the named SQL parameters for `session` - shared by `insert`/`save`.

        Args:
            session (models.GameSession): Session to serialize.

        Returns:
            SessionRow: One entry per `sessions` column.
        """
        game = session.game
        meta = session.meta

        return {
            "session_uuid": meta.session_uuid,
            "lang": meta.lang,
            "word_length": meta.word_length,
            "game_mode": meta.game_mode.value,
            "max_tries": meta.max_tries,
            "current_tries": meta.current_tries,
            "guesses": json.dumps(meta.guesses),
            "patterns": json.dumps(meta.patterns),
            "created_timestamp": meta.created_timestamp,
            "last_active_timestamp": meta.last_active_timestamp,
            "word": word_codec.tord_to_int(game.word),
            "pool_words": json.dumps([word_codec.tord_to_int(word) for word in game.pool_words]),
            "information": game.information,
            "letter_extractor": json.dumps(dataclasses.asdict(game.letter_extractor)),
            "version": session.version,
        }

    def insert(self, session: models.GameSession, max_sessions: int) -> int:
        """Persist a *new* session, first evicting the least recently active ones if full.

        Counting, evicting and inserting run in one transaction under the
        store's lock, so concurrent creations can never push the count past
        `max_sessions`, nor evict more sessions than needed.

        Args:
            session (models.GameSession): Session to persist.
            max_sessions (int): Maximum number of stored sessions.

        Returns:
            int: Number of sessions evicted to make room (0 when there was room).
        """
        with self.lock, sqlite_utils.transaction(self.db):
            current_count: int = self.db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            evicted = 0
            if current_count >= max_sessions:
                evicted = self.db.execute(
                    _DELETE_LEAST_ACTIVE, (current_count - max_sessions + 1,)
                ).rowcount
            _ = self.db.execute(_INSERT, self._build_row(session))

        if evicted:
            logger.info("Store full: evicted %d least recently active session(s)", evicted)
        return evicted

    def save(self, session: models.GameSession) -> bool:
        """Persist an existing session's changes, unless another request saved it meanwhile.

        On success, `session.version` is advanced to match the stored row, so
        the same object can be saved again.

        Args:
            session (models.GameSession): Session to persist, as loaded (then mutated).

        Returns:
            bool: `True` if saved; `False` if the stored row is no longer at
            `session.version` (a concurrent save won, or the session was
            deleted or evicted), in which case nothing is written.
        """
        with self.lock:
            saved = self.db.execute(_UPDATE, self._build_row(session)).rowcount == 1

        if saved:
            session.version += 1
        else:
            logger.info(
                "Session %s changed or vanished since it was loaded - not saved",
                models.redact_uuid(session.meta.session_uuid),
            )
        return saved

    def load(self, session_uuid: str) -> models.GameSession | None:
        """Load a live session by `session_uuid`.

        A session idle for the configured TTL is expired even before
        `delete_expired` removes it (that only runs when a game is created or
        the active games are counted), by the same `>=` rule.

        Args:
            session_uuid (str): Session to load.

        Returns:
            models.GameSession | None: The session, or `None` if it doesn't
            exist, has expired, or its language/word length is no longer available.
        """
        with self.lock:
            row = self.db.execute(
                f"SELECT {', '.join(_COLUMNS)} FROM sessions "
                + "WHERE session_uuid = ? AND (? - last_active_timestamp) < ?",
                (session_uuid, time.time(), self.app_sources.config.session_ttl_seconds),
            ).fetchone()

        if row is None:
            return None

        record = SessionRow(**dict(zip(_COLUMNS, row, strict=True)))
        lang_launcher = sources.refresh_lang_launcher_if_stale(
            self.app_sources, record["lang"], record["word_length"]
        )
        if lang_launcher is None:
            logger.warning(
                "Session %s refers to an unavailable language/word_length (%s/%d)",
                models.redact_uuid(session_uuid),
                record["lang"],
                record["word_length"],
            )
            return None

        meta = schemas.GameSessionMeta(
            session_uuid=record["session_uuid"],
            lang=record["lang"],
            word_length=record["word_length"],
            game_mode=statics.GameMode(record["game_mode"]),
            max_tries=record["max_tries"],
            current_tries=record["current_tries"],
            guesses=json.loads(record["guesses"]),
            patterns=json.loads(record["patterns"]),
            created_timestamp=record["created_timestamp"],
            last_active_timestamp=record["last_active_timestamp"],
        )
        game = wordle.Wordle(lang_launcher, state=self._game_state(record))
        return models.GameSession(meta=meta, game=game, version=record["version"])

    @staticmethod
    def _game_state(record: SessionRow) -> wordle.GameState:
        """Decode the stored solver state of a session row.

        Args:
            record (SessionRow): One `sessions` row, by column name.

        Returns:
            wordle.GameState: The game's target word, candidate pool, remaining
            information and letter knowledge.
        """
        word_length: int = record["word_length"]
        # JSON object keys are always strings; `letter_extractor`'s inner
        # dicts are keyed by shifted-ordinal ints, so they need converting back.
        raw_extractor: dict[str, dict[str, int]] = json.loads(record["letter_extractor"])
        return wordle.GameState(
            word=word_codec.tord_from_int(record["word"], word_length),
            pool_words={
                word_codec.tord_from_int(packed, word_length)
                for packed in json.loads(record["pool_words"])
            },
            information=record["information"],
            letter_extractor=computing.LetterExtractor(
                incl={int(letter): count for letter, count in raw_extractor["incl"].items()},
                excl={int(letter): count for letter, count in raw_extractor["excl"].items()},
            ),
        )

    def delete(self, session_uuid: str) -> None:
        """Delete a session by `session_uuid`. A no-op if it doesn't exist.

        Args:
            session_uuid (str): Session to delete.
        """
        with self.lock:
            _ = self.db.execute("DELETE FROM sessions WHERE session_uuid = ?", (session_uuid,))

    def count(self) -> int:
        """Report how many sessions are currently stored.

        Returns:
            int: Number of stored sessions.
        """
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]

    def delete_expired(self, ttl_seconds: int) -> int:
        """Delete every session inactive for at least `ttl_seconds`.

        Args:
            ttl_seconds (int): Inactivity threshold, in seconds.

        Returns:
            int: Number of sessions deleted.
        """
        with self.lock:
            return sqlite_utils.delete_older_than(
                self.db, "sessions", "last_active_timestamp", ttl_seconds
            )

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self.lock:
            self.db.close()
