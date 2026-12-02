#!/usr/bin/env python3
"""Shared SQLite connection/query helpers for the small, per-purpose stores in this package.

`session_store.SessionStore`, `precompute_store.PrecomputeJobStore`, and
`legacy.compendium_cache.CacheDB` each open their own long-lived,
`check_same_thread=False` connection guarded by a `threading.Lock` - this
module holds the pieces of that pattern that were duplicated (and, for
pragma order, had drifted) across them.

Connections are opened in autocommit mode (`isolation_level=None`), where
`with connection:` commits nothing and rolls nothing back: every statement is
its own transaction. A read-modify-write spanning several statements must run
inside `transaction` instead.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import contextlib
import sqlite3
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator


def open_connection(db_path: str, *, wal: bool = True) -> sqlite3.Connection:
    """Open a `check_same_thread=False` connection with this project's standard pragmas.

    `busy_timeout` is set *before* `journal_mode`/`synchronous` deliberately:
    those can themselves hit "database is locked" if another connection to
    the same file is momentarily busy (e.g. a second process opening the
    same store around the same time), and without `busy_timeout` set yet,
    that first contended call fails immediately instead of retrying.
    `legacy.compendium_cache.CacheDB` originally hit and fixed exactly this;
    `session_store`/`precompute_store` had drifted out of sync with that fix
    (setting `busy_timeout` last instead of first) until this was factored
    out into one place both can't drift from again.

    Args:
        db_path (str): Path to the SQLite file.
        wal (bool): Whether to enable WAL mode + `synchronous=NORMAL` (the
            default, appropriate for a long-lived read/write connection).
            Pass `False` to skip both and set up durability/speed pragmas
            for a different use case instead (e.g. a one-time bulk-build
            connection).

    Returns:
        sqlite3.Connection: The opened connection with these pragmas applied
        - callers still create their own tables/further pragmas.
    """
    db = sqlite3.connect(db_path, timeout=5.0, isolation_level=None, check_same_thread=False)
    _ = db.execute("PRAGMA busy_timeout=5000")

    if wal:
        _ = db.execute("PRAGMA journal_mode=WAL")
        _ = db.execute("PRAGMA synchronous=NORMAL")

    return db


@contextlib.contextmanager
def transaction(db: sqlite3.Connection) -> "Generator[sqlite3.Connection]":
    """Run the block inside one `BEGIN IMMEDIATE` ... `COMMIT` transaction, rolled back on error.

    `IMMEDIATE` takes the write lock up front, so a read-then-write block can't
    be interleaved with another connection's write between its read and its
    write (a `DEFERRED` transaction would only fail with "database is locked"
    when upgrading). Callers still hold their store's `threading.Lock`: the
    connection is shared between threads.

    Args:
        db (sqlite3.Connection): An autocommit connection (see `open_connection`).

    Yields:
        sqlite3.Connection: `db`, inside the open transaction.
    """
    _ = db.execute("BEGIN IMMEDIATE")
    try:
        yield db
    except BaseException:  # undo the block's partial writes whatever stopped it, then re-raise
        _ = db.execute("ROLLBACK")
        raise
    _ = db.execute("COMMIT")


def add_missing_column(db: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    """Add `column` to `table` unless it already has it: a schema migration for an older file.

    Args:
        db (sqlite3.Connection): Connection to migrate.
        table (str): Table name - a fixed constant at each call site, not user input.
        column (str): Column name - same constraint as `table`.
        definition (str): Column type and constraints, e.g. `"TEXT NOT NULL DEFAULT ''"`.
    """
    columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        _ = db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def delete_older_than(
    db: sqlite3.Connection,
    table: str,
    timestamp_column: str,
    threshold_seconds: float,
    *,
    extra_condition: tuple[str, tuple[object, ...]] = ("", ()),
) -> int:
    """Delete every row of `table` whose `timestamp_column` is at least `threshold_seconds` old.

    Shared by `session_store.SessionStore.delete_expired` and
    `precompute_store.PrecomputeJobStore.prune_finished` - both were the same
    "DELETE ... WHERE (now - timestamp) >= threshold" shape, previously
    duplicated rather than factored out. Caller must already hold that
    store's own lock; a single DELETE is atomic on its own.

    Args:
        db (sqlite3.Connection): Connection to run the DELETE against.
        table (str): Table name - not user input, always a fixed constant at each call site.
        timestamp_column (str): Column holding the timestamp to compare (a
            `time.time()` value) - same constraint as `table`.
        threshold_seconds (float): Age threshold, in seconds.
        extra_condition (tuple[str, tuple[object, ...]]): An additional
            ` AND ...`-style SQL condition (a fixed constant, not user input,
            e.g. `precompute_store`'s status filter) and its parameters.

    Returns:
        int: Number of rows deleted.
    """
    extra_where, extra_params = extra_condition
    cursor = db.execute(
        f"DELETE FROM {table} WHERE (? - {timestamp_column}) >= ?{extra_where}",
        (time.time(), threshold_seconds, *extra_params),
    )
    return cursor.rowcount
