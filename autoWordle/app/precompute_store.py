#!/usr/bin/env python3
"""SQLite-backed store of precompute job state: progress, ETA, and a queue.

Mirrors `session_store.py`'s exact pattern (WAL mode, a shared
`check_same_thread=False` connection guarded by a `threading.Lock`, a
read-through/write-through table, no in-memory caching layer) for the same
reason: this app can run multiple `uvicorn` workers, so an in-memory dict
wouldn't be visible across them.

The table does triple duty:
- **Progress/ETA storage**, updated periodically through the build's
  `progress_callback` (see `solver.ProgressReporter`) - what the SSE endpoint
  reads from.
- **Mutual exclusion**, via the `PRIMARY KEY (lang, word_length)` plus the
  "is anything else already running" check in `request()` - never build the
  same `(lang, word_length)` twice, and cap global concurrency at 1 (two
  heavy numpy builds would just fight over the same cores).
- **A queue**, via `status='queued'` rows ordered by `created_timestamp` -
  `mark_done`/`mark_failed` atomically claim the next one, so there is no
  separate dispatcher thread/process: whichever job finishes hands off to
  the next.

Progress and the final `mark_*` only apply to the row its `ClaimedJob` still
owns: a build presumed dead and reclaimed (or restarted) can't overwrite its
successor's progress, flip its FAILED row to DONE, or hand the queue on a
second time - two builds would then run at once.

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import logging
import time
from threading import Lock
from typing import TYPE_CHECKING

from autoWordle.app.precompute_records import (
    ClaimedJob,
    PrecomputeJobStatus,
    PrecomputeRequestResult,
)
from autoWordle.modules import sqlite_utils, statics

if TYPE_CHECKING:
    import _thread
    import pathlib
    import sqlite3

logger = logging.getLogger(__name__)

# A 'running' row untouched for longer than this is assumed abandoned (the
# worker that owned it crashed/restarted) and can be reclaimed by a fresh
# request - 6x the compute loop's own progress-heartbeat interval
# (`solver.PROGRESS_INTERVAL_SECONDS`, 5s), a generous margin against a
# slow-but-still-alive build being mistaken for abandoned.
STALE_TIMEOUT_SECONDS = 30.0

# A DONE/FAILED row untouched for longer than this is prunable - generous
# margin over any realistic SSE-client polling delay, so no client can lose
# its terminal status update, while still keeping precompute_jobs.sqlite from
# accumulating rows forever across an app's lifetime. Public: precompute_views.py's
# `/precompute` route calls prune_finished with this value, mirroring how
# create_game_session calls SessionStore.delete_expired.
FINISHED_RETENTION_SECONDS = 3600.0

#: Error recorded on a running job whose worker went silent (see `reclaim_stale_running`).
STALLED_BUILD_ERROR = "Build appears to have stalled (worker unresponsive) and was marked failed."


#: Matches the row a `ClaimedJob` still owns: running, under its `run_id` (see `ClaimedJob.key`).
_OWNED_ROW = (
    "WHERE lang = ? AND word_length = ? AND run_id = ? "
    + f"AND status = '{statics.PrecomputeStatus.RUNNING.value}'"
)


class PrecomputeJobStore:
    """A SQLite-backed store of precompute job state, keyed by `(lang, word_length)`."""

    def __init__(self, db_path: "str | pathlib.Path") -> None:
        """Open (creating if needed) the job database.

        Args:
            db_path (str | pathlib.Path): Path to the SQLite file.
        """
        self.db_path: str = str(db_path)
        self.lock: _thread.LockType = Lock()
        self.db: sqlite3.Connection = sqlite_utils.open_connection(self.db_path)

        with self.lock:
            _ = self.db.execute("""
                    CREATE TABLE IF NOT EXISTS precompute_jobs (
                        lang TEXT NOT NULL,
                        word_length INTEGER NOT NULL,
                        status TEXT NOT NULL,
                        fraction_done REAL NOT NULL DEFAULT 0.0,
                        eta_seconds REAL NOT NULL DEFAULT 0.0,
                        error TEXT NOT NULL DEFAULT '',
                        created_timestamp REAL NOT NULL,
                        updated_timestamp REAL NOT NULL,
                        run_id TEXT NOT NULL DEFAULT '',
                        PRIMARY KEY (lang, word_length)
                    )
                """)
            # A database from before ownership tokens: its running rows (no owner) go stale.
            sqlite_utils.add_missing_column(
                self.db, "precompute_jobs", "run_id", "TEXT NOT NULL DEFAULT ''"
            )

    # ---------------------------------------------------------------- internal helpers
    # None of these take `self.lock` (not reentrant): their public caller holds it, and
    # runs every read-then-write inside one `sqlite_utils.transaction` so another
    # worker's connection can't interleave between the two.

    def _is_stale(self, updated_timestamp: float, now: float) -> bool:
        """Tell whether a running job's heartbeat is older than `STALE_TIMEOUT_SECONDS`.

        Args:
            updated_timestamp (float): The job's last heartbeat (`time.time()`).
            now (float): The current time.

        Returns:
            bool: `True` if the job is presumed abandoned.
        """
        return (now - updated_timestamp) > STALE_TIMEOUT_SECONDS

    def _live_running(self, now: float) -> set[tuple[str, int]]:
        """List the running jobs that aren't stale.

        Args:
            now (float): The current time.

        Returns:
            set[tuple[str, int]]: Their `(lang, word_length)`.
        """
        rows = self.db.execute(
            "SELECT lang, word_length, updated_timestamp FROM precompute_jobs WHERE status = ?",
            (statics.PrecomputeStatus.RUNNING.value,),
        ).fetchall()
        return {
            (lang, word_length)
            for lang, word_length, updated_timestamp in rows
            if not self._is_stale(updated_timestamp, now)
        }

    def _queue_position(self, created_timestamp: float, lang: str, word_length: int) -> int:
        """1-indexed position among queued jobs, ordered by `(created_timestamp, rowid)`.

        `rowid` breaks ties: on a coarse clock (~15.6 ms on Windows) two requests in
        one tick would otherwise share a position, maybe not `_claim_next_queued`'s order.

        Args:
            created_timestamp (float): When the job was queued.
            lang (str): The job's language.
            word_length (int): The job's word length.

        Returns:
            int: The job's position, 1 for the next one to run.
        """
        count_ahead = self.db.execute(
            "SELECT COUNT(*) FROM precompute_jobs WHERE status = ? AND "
            + "(created_timestamp < ? OR (created_timestamp = ? AND rowid < ("
            + "SELECT rowid FROM precompute_jobs WHERE lang = ? AND word_length = ?)))",
            (
                statics.PrecomputeStatus.QUEUED.value,
                created_timestamp,
                created_timestamp,
                lang,
                word_length,
            ),
        ).fetchone()[0]
        return count_ahead + 1

    def _claim_next_queued(self) -> ClaimedJob | None:
        """Claim the oldest queued job, if any and if no live build holds the slot.

        Atomic only inside the caller's `sqlite_utils.transaction`, like every
        read-then-write helper here.

        Returns:
            ClaimedJob | None: The claimed job, or `None` if nothing is queued,
            a live build still runs, or another connection claimed it first.
        """
        if self._live_running(time.time()):
            return None
        row = self.db.execute(
            "SELECT lang, word_length FROM precompute_jobs WHERE status = ? "
            + "ORDER BY created_timestamp ASC, rowid ASC LIMIT 1",
            (statics.PrecomputeStatus.QUEUED.value,),
        ).fetchone()
        if row is None:
            return None

        job = ClaimedJob.new(*row)
        cursor = self.db.execute(
            "UPDATE precompute_jobs SET status = ?, run_id = ?, updated_timestamp = ? "
            + "WHERE lang = ? AND word_length = ? AND status = ?",
            (
                statics.PrecomputeStatus.RUNNING.value,
                job.run_id,
                time.time(),
                job.lang,
                job.word_length,
                statics.PrecomputeStatus.QUEUED.value,
            ),
        )
        if cursor.rowcount == 0:
            return None

        return job

    def _finish(
        self, job: ClaimedJob, assignments: str, values: tuple[object, ...]
    ) -> ClaimedJob | None:
        """End `job` with `assignments` if it still owns its row, then hand the queue on.

        Args:
            job (ClaimedJob): The finishing job.
            assignments (str): The `SET` clause's assignments (a fixed constant, not user input).
            values (tuple[object, ...]): Their parameters.

        Returns:
            ClaimedJob | None: The job the caller should run next, or `None`
            if the queue is empty, or if `job` lost its row (reclaimed as stale
            or restarted meanwhile): the queue is then someone else's to hand on.
        """
        with self.lock, sqlite_utils.transaction(self.db):
            ended = self.db.execute(
                f"UPDATE precompute_jobs SET {assignments}, updated_timestamp = ? {_OWNED_ROW}",
                (*values, time.time(), *job.key()),
            ).rowcount
            if ended != 1:
                logger.warning(
                    "Build %s/%d no longer owns its job (reclaimed meanwhile): result dropped",
                    job.lang,
                    job.word_length,
                )
                return None
            return self._claim_next_queued()

    # ---------------------------------------------------------------- public API

    def request(self, lang: str, word_length: int) -> PrecomputeRequestResult:
        """Request a build for `(lang, word_length)`, enqueuing or resuming as needed.

        Args:
            lang (str): Language stem.
            word_length (int): Word length.

        Returns:
            PrecomputeRequestResult: Current status/queue position, and the
            `ClaimedJob` to run if this caller must run the build - without it,
            this combination is already queued or running: subscribe to its
            progress instead. A stale running row of it restarts under a new
            `run_id`, which locks the presumed-dead build out.
        """
        with self.lock, sqlite_utils.transaction(self.db):
            now = time.time()

            row = self.db.execute(
                "SELECT status, created_timestamp, updated_timestamp FROM precompute_jobs "
                + "WHERE lang = ? AND word_length = ?",
                (lang, word_length),
            ).fetchone()

            if row is not None:
                status, created_timestamp, updated_timestamp = row
                is_reclaimable = status in (
                    statics.PrecomputeStatus.DONE.value,
                    statics.PrecomputeStatus.FAILED.value,
                ) or (
                    status == statics.PrecomputeStatus.RUNNING.value
                    and self._is_stale(updated_timestamp, now)
                )

                if not is_reclaimable:
                    position = (
                        self._queue_position(created_timestamp, lang, word_length)
                        if status == statics.PrecomputeStatus.QUEUED.value
                        else None
                    )
                    return PrecomputeRequestResult(
                        status=statics.PrecomputeStatus(status), position=position
                    )

            can_run_now = self._live_running(now) <= {(lang, word_length)}
            job = ClaimedJob.new(lang, word_length) if can_run_now else None
            new_status = (
                statics.PrecomputeStatus.RUNNING if can_run_now else statics.PrecomputeStatus.QUEUED
            )

            _ = self.db.execute(
                """
                INSERT INTO precompute_jobs (lang, word_length, status, fraction_done, eta_seconds,
                                             error, created_timestamp, updated_timestamp, run_id)
                VALUES (?, ?, ?, 0.0, 0.0, '', ?, ?, ?)
                ON CONFLICT(lang, word_length) DO UPDATE SET
                    status = excluded.status, fraction_done = 0.0, eta_seconds = 0.0, error = '',
                    created_timestamp = excluded.created_timestamp,
                    updated_timestamp = excluded.updated_timestamp, run_id = excluded.run_id
            """,
                (lang, word_length, new_status.value, now, now, job.run_id if job else ""),
            )

            position = (
                self._queue_position(now, lang, word_length)
                if new_status == statics.PrecomputeStatus.QUEUED
                else None
            )
            return PrecomputeRequestResult(status=new_status, position=position, job=job)

    def update_progress(self, job: ClaimedJob, fraction_done: float, eta_seconds: float) -> None:
        """Update a running job's progress/ETA - also refreshes its staleness heartbeat.

        Ignored once `job` lost its row (see the module docstring).

        Args:
            job (ClaimedJob): The running job.
            fraction_done (float): Completion fraction, `0.0`-`1.0`.
            eta_seconds (float): Estimated seconds remaining.
        """
        with self.lock:
            _ = self.db.execute(
                "UPDATE precompute_jobs SET fraction_done = ?, eta_seconds = ?, "
                + f"updated_timestamp = ? {_OWNED_ROW}",
                (fraction_done, eta_seconds, time.time(), *job.key()),
            )

    def mark_done(self, job: ClaimedJob) -> ClaimedJob | None:
        """Mark a job done, then claim the next queued job if any.

        Args:
            job (ClaimedJob): The job that finished.

        Returns:
            ClaimedJob | None: See `_finish`.
        """
        return self._finish(
            job, "status = ?, fraction_done = 1.0", (statics.PrecomputeStatus.DONE.value,)
        )

    def mark_failed(self, job: ClaimedJob, error: str) -> ClaimedJob | None:
        """Mark a job failed, then claim the next queued job if any.

        Args:
            job (ClaimedJob): The job that failed.
            error (str): Error description.

        Returns:
            ClaimedJob | None: See `_finish`.
        """
        return self._finish(
            job, "status = ?, error = ?", (statics.PrecomputeStatus.FAILED.value, error)
        )

    def get_status(self, lang: str, word_length: int) -> PrecomputeJobStatus | None:
        """Look up a job's current status.

        Args:
            lang (str): Language stem.
            word_length (int): Word length.

        Returns:
            PrecomputeJobStatus | None: Current state, or `None` if no job
            has ever been requested for this combination.
        """
        with self.lock:
            row = self.db.execute(
                "SELECT status, fraction_done, eta_seconds, error, created_timestamp "
                + "FROM precompute_jobs "
                + "WHERE lang = ? AND word_length = ?",
                (lang, word_length),
            ).fetchone()

            if row is None:
                return None

            status, fraction_done, eta_seconds, error, created_timestamp = row
            position = (
                self._queue_position(created_timestamp, lang, word_length)
                if status == statics.PrecomputeStatus.QUEUED.value
                else None
            )

        return PrecomputeJobStatus(
            lang=lang,
            word_length=word_length,
            status=statics.PrecomputeStatus(status),
            fraction_done=fraction_done,
            eta_seconds=eta_seconds,
            error=error,
            position=position,
        )

    def get_running_job(self) -> PrecomputeJobStatus | None:
        """Look up whichever job is currently running, if any.

        Lets a queued caller's SSE stream show live progress (the server hasn't hung).

        Returns:
            PrecomputeJobStatus | None: The running job's status, or `None` if
            nothing runs (a stale 'running' row is abandoned, not progress).
        """
        now = time.time()

        with self.lock:
            row = self.db.execute(
                "SELECT lang, word_length, fraction_done, eta_seconds, updated_timestamp "
                + "FROM precompute_jobs "
                # Freshest first: a stale row left by a dead worker can sit next to the live one.
                + "WHERE status = ? ORDER BY updated_timestamp DESC LIMIT 1",
                (statics.PrecomputeStatus.RUNNING.value,),
            ).fetchone()

            if row is None:
                return None

            lang, word_length, fraction_done, eta_seconds, updated_timestamp = row
            if self._is_stale(updated_timestamp, now):
                return None

        return PrecomputeJobStatus(
            lang=lang,
            word_length=word_length,
            status=statics.PrecomputeStatus.RUNNING,
            fraction_done=fraction_done,
            eta_seconds=eta_seconds,
            error="",
            position=None,
        )

    def reclaim_stale_running(self) -> ClaimedJob | None:
        """Mark every stale RUNNING row failed, and promote the next queued job if any.

        A worker that crashes mid-build never reaches `precompute_jobs.run_precompute_job`'s
        except block: without this, its row stays 'running' (frozen progress) and
        everything queued behind it waits forever.

        This store can't *run* the promoted job (it is only SQLite state): the
        caller schedules `precompute_jobs.run_precompute_job` for what this
        returns. Both the `/precompute` route and the `/precompute_progress` SSE
        loop call this, so any open client restarts a stuck queue within one
        stale-check cycle.

        Returns:
            ClaimedJob | None: The job just promoted to running, which the caller
            must schedule; `None` if nothing was stale, nothing was queued, or
            a live build still holds the slot.
        """
        now = time.time()

        with self.lock, sqlite_utils.transaction(self.db):
            # Every stale row at once: crashed workers can leave more than one behind.
            reclaimed = self.db.execute(
                "UPDATE precompute_jobs SET status = ?, error = ?, updated_timestamp = ? "
                + "WHERE status = ? AND (? - updated_timestamp) > ?",
                (
                    statics.PrecomputeStatus.FAILED.value,
                    STALLED_BUILD_ERROR,
                    now,
                    statics.PrecomputeStatus.RUNNING.value,
                    now,
                    STALE_TIMEOUT_SECONDS,
                ),
            ).rowcount
            # Only the caller that actually failed a stale job hands the queue on.
            if reclaimed == 0:
                return None

            return self._claim_next_queued()

    def prune_finished(self, retention_seconds: float) -> int:
        """Delete DONE/FAILED rows whose last update is older than `retention_seconds`.

        Like `session_store.SessionStore.delete_expired`, called by the route
        rather than from `request()` (`self.lock` isn't reentrant): every
        `/precompute` call lazily drops the rows no client will read again.

        Args:
            retention_seconds (float): Age threshold, in seconds.

        Returns:
            int: Number of rows deleted.
        """
        with self.lock:
            return sqlite_utils.delete_older_than(
                self.db,
                "precompute_jobs",
                "updated_timestamp",
                retention_seconds,
                extra_condition=(
                    " AND status IN (?, ?)",
                    (statics.PrecomputeStatus.DONE.value, statics.PrecomputeStatus.FAILED.value),
                ),
            )

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self.lock:
            self.db.close()
