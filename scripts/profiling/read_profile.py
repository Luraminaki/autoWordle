#!/usr/bin/env python3
"""Tool to read and print profiling statistics from a cProfile output file.

Quick command examples (run from the repository root):

1. Default review bundle + console summary::

    python -m scripts.profiling.read_profile scripts/benchmarks/testouille_wordle.prof

2. Top cumulative time hotspots::

    python -m scripts.profiling.read_profile PROF --sort cumtime --limit 30

3. Top self-time hotspots (usually best for optimization)::

    python -m scripts.profiling.read_profile PROF --sort tottime --limit 30

4. Focus only on specific functions::

    python -m scripts.profiling.read_profile PROF --include compute_pattern narrow_pool

5. Exclude import/bootstrap noise::

    python -m scripts.profiling.read_profile PROF --exclude "<frozen importlib"

6. Export the bundle to a specific folder::

    python -m scripts.profiling.read_profile PROF --export-dir profile_reports/latest

@author: Luraminaki
@rules: https://en.wikipedia.org/wiki/Wordle
"""

import argparse
import logging
import pathlib
import pstats
import time
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

#: Sort keys accepted by `--sort`.
SORT_KEYS = ("cumtime", "tottime", "ncalls")
#: Profile read when none is given, in the working directory.
DEFAULT_PROFILE = "main_launcher.prof"
#: Folder of the default report bundle, in the working directory.
DEFAULT_REPORT_DIR = "profile_reports"
#: Callers and callees listed per function in the context section.
CONTEXT_FANOUT = 5
#: Bounds of the number of files listed in the hotspot section.
MIN_FILE_ROWS = 10
#: See `MIN_FILE_ROWS`.
MAX_FILE_ROWS = 50
#: Exit status when the profile file does not exist.
EXIT_NO_PROFILE = 1

#: A pstats function key: `(filename, line, function name)`.
type FunctionKey = tuple[str, int, str]
#: A pstats entry: `(primitive calls, calls, self time, cumulative time, callers)`.
type StatsEntry = tuple[int, int, float, float, dict[FunctionKey, Any]]


@dataclass(frozen=True)
class ProfileRow:
    """Normalized pstats row."""

    filename: str
    line_no: int
    func_name: str
    primitive_calls: int
    total_calls: int
    total_time: float
    cumulative_time: float

    @property
    def key(self) -> str:
        """Unique identifier for this row: `filename:line_no::func_name`."""
        return f"{self.filename}:{self.line_no}::{self.func_name}"


@dataclass(frozen=True)
class RowFilters:
    """Which rows to keep (see `_parse_args` for each option's meaning)."""

    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    min_cumtime: float = 0.0


@dataclass(frozen=True)
class ReportOptions:
    """What to report and where (see `_parse_args` for each option's meaning)."""

    profile_file: pathlib.Path
    filters: RowFilters
    sort_stats: str = "cumtime"
    limit: int = 40
    context: int = 10
    export_dir: pathlib.Path | None = None
    default_report: bool = True

    @property
    def file_rows(self) -> int:
        """Files listed in the hotspot section: `limit`, kept within its bounds."""
        return max(MIN_FILE_ROWS, min(self.limit, MAX_FILE_ROWS))


def _stats_entries(stats: pstats.Stats) -> dict[FunctionKey, StatsEntry]:
    """Read the raw per-function table pstats keeps (not part of its typed API).

    Args:
        stats (pstats.Stats): Loaded statistics.

    Returns:
        dict[FunctionKey, StatsEntry]: Its entries.
    """
    return getattr(stats, "stats", {})


def _build_rows(stats: pstats.Stats) -> list[ProfileRow]:
    """Turn the statistics into rows.

    Args:
        stats (pstats.Stats): Loaded statistics.

    Returns:
        list[ProfileRow]: One row per profiled function.
    """
    return [
        ProfileRow(
            filename=filename,
            line_no=line_no,
            func_name=func_name,
            primitive_calls=primitive_calls,
            total_calls=total_calls,
            total_time=total_time,
            cumulative_time=cumulative_time,
        )
        for (filename, line_no, func_name), (
            primitive_calls,
            total_calls,
            total_time,
            cumulative_time,
            _callers,
        ) in _stats_entries(stats).items()
    ]


def _apply_filters(rows: list[ProfileRow], filters: RowFilters) -> list[ProfileRow]:
    """Keep the rows matching the include/exclude tokens and the time threshold.

    Args:
        rows (list[ProfileRow]): All rows.
        filters (RowFilters): The filters.

    Returns:
        list[ProfileRow]: The rows kept.
    """
    return [
        row
        for row in rows
        if (not filters.include or any(token in row.key for token in filters.include))
        and not any(token in row.key for token in filters.exclude)
        and row.cumulative_time >= filters.min_cumtime
    ]


def _sort_rows(rows: list[ProfileRow], sort_by: str) -> list[ProfileRow]:
    """Order rows by a metric, highest first.

    Args:
        rows (list[ProfileRow]): Rows to order.
        sort_by (str): One of `SORT_KEYS`.

    Returns:
        list[ProfileRow]: The ordered rows.
    """
    if sort_by == "tottime":
        return sorted(rows, key=lambda row: row.total_time, reverse=True)
    if sort_by == "ncalls":
        return sorted(rows, key=lambda row: row.total_calls, reverse=True)
    return sorted(rows, key=lambda row: row.cumulative_time, reverse=True)


def _format_rows(rows: list[ProfileRow], limit: int) -> str:
    """Format the top functions table.

    Args:
        rows (list[ProfileRow]): Ordered rows.
        limit (int): Rows shown.

    Returns:
        str: The table.
    """
    lines = ["\nTop functions", "cumtime(s)  tottime(s)  ncalls       pcalls       location"]
    lines.extend(
        f"{row.cumulative_time:10.4f}  {row.total_time:10.4f}  "
        + f"{row.total_calls:11d}  {row.primitive_calls:11d}  {row.key}"
        for row in rows[:limit]
    )
    return "\n".join(lines)


def _format_file_hotspots(rows: list[ProfileRow], limit: int) -> str:
    """Format the per-file totals table.

    Args:
        rows (list[ProfileRow]): Rows to total by file.
        limit (int): Files shown.

    Returns:
        str: The table, files with the highest cumulative time first.
    """
    totals: dict[str, tuple[float, float, int]] = defaultdict(lambda: (0.0, 0.0, 0))
    for row in rows:
        cum, tot, calls = totals[row.filename]
        totals[row.filename] = (
            cum + row.cumulative_time,
            tot + row.total_time,
            calls + row.total_calls,
        )

    by_file = sorted(totals.items(), key=lambda item: item[1][0], reverse=True)
    lines = ["\nTop files", "cumtime(s)  tottime(s)  ncalls       file"]
    lines.extend(
        f"{cum:10.4f}  {tot:10.4f}  {calls:11d}  {filename}"
        for filename, (cum, tot, calls) in by_file[:limit]
    )
    return "\n".join(lines)


def _spell(key: FunctionKey) -> str:
    """Spell a function key the way `ProfileRow.key` does.

    Args:
        key (FunctionKey): `(filename, line, function name)`.

    Returns:
        str: `filename:line::function`.
    """
    return f"{key[0]}:{key[1]}::{key[2]}"


def _callees_by_caller(
    entries: dict[FunctionKey, StatsEntry],
) -> dict[FunctionKey, list[tuple[FunctionKey, float]]]:
    """Invert pstats' caller lists into callee lists.

    Args:
        entries (dict[FunctionKey, StatsEntry]): The raw statistics.

    Returns:
        dict[FunctionKey, list[tuple[FunctionKey, float]]]: For each caller, its callees with
        the caller's cumulative time.
    """
    callees: dict[FunctionKey, list[tuple[FunctionKey, float]]] = defaultdict(list)
    for callee_key, (_, _, _, _, callers) in entries.items():
        for caller_key in callers:
            caller_entry = entries.get(caller_key)
            callees[caller_key].append((callee_key, caller_entry[3] if caller_entry else 0.0))
    return callees


def _format_context(stats: pstats.Stats, rows: list[ProfileRow], limit: int) -> str:
    """Format the callers and callees of the top functions.

    Args:
        stats (pstats.Stats): Loaded statistics.
        rows (list[ProfileRow]): Ordered rows.
        limit (int): Functions shown.

    Returns:
        str: The section, empty when `limit` is not positive.
    """
    if limit <= 0:
        return ""

    entries = _stats_entries(stats)
    callees_by_caller = _callees_by_caller(entries)
    lines = ["\nCaller/Callee context"]
    for row in rows[:limit]:
        key = (row.filename, row.line_no, row.func_name)
        callers = [_spell(caller) for caller in entries.get(key, (0, 0, 0.0, 0.0, {}))[4]]
        callees = sorted(callees_by_caller.get(key, []), key=lambda item: item[1], reverse=True)
        callee_names = [_spell(callee) for callee, _ in callees[:CONTEXT_FANOUT]]
        lines.extend(
            [
                f"\n{row.key}",
                f"  callers: {', '.join(callers[:CONTEXT_FANOUT]) or '<none>'}",
                f"  callees: {', '.join(callee_names) or '<none>'}",
            ]
        )
    return "\n".join(lines)


def _format_header(profile_file: pathlib.Path, stats: pstats.Stats, rows_count: int) -> str:
    """Format the summary header.

    Args:
        profile_file (pathlib.Path): The profile read.
        stats (pstats.Stats): Its statistics.
        rows_count (int): Rows left after the filters.

    Returns:
        str: The header.
    """
    total_calls = int(getattr(stats, "total_calls", 0))
    primitive_calls = int(getattr(stats, "prim_calls", 0))
    total_time = float(getattr(stats, "total_tt", 0.0))
    return (
        f"Profile file: {profile_file.as_posix()}\n"
        + f"Total calls: {total_calls} | Primitive calls: {primitive_calls} | "
        + f"Total time: {total_time:.4f}s\n"
        + f"Rows after filters: {rows_count}"
    )


def _write_default_reports(
    export_dir: pathlib.Path,
    header: str,
    stats: pstats.Stats,
    rows: list[ProfileRow],
    options: ReportOptions,
) -> None:
    """Write the report bundle: a summary and one file per ordering.

    Args:
        export_dir (pathlib.Path): Folder written to (created if missing).
        header (str): The summary header.
        stats (pstats.Stats): Loaded statistics.
        rows (list[ProfileRow]): Filtered rows.
        options (ReportOptions): Limits of each section.
    """
    export_dir.mkdir(parents=True, exist_ok=True)
    by_key = {sort_key: _sort_rows(rows, sort_key) for sort_key in SORT_KEYS}
    top_files = _format_file_hotspots(by_key["cumtime"], options.file_rows)

    reports = {
        "00_summary.txt": [
            header,
            _format_rows(by_key["cumtime"], options.limit),
            top_files,
            _format_context(stats, by_key["cumtime"], min(options.context, options.limit)),
        ],
        "01_top_cumtime.txt": [header, _format_rows(by_key["cumtime"], options.limit)],
        "02_top_tottime.txt": [header, _format_rows(by_key["tottime"], options.limit)],
        "03_top_ncalls.txt": [header, _format_rows(by_key["ncalls"], options.limit)],
        "04_top_files.txt": [header, top_files],
    }
    for filename, sections in reports.items():
        _ = (export_dir / filename).write_text("\n\n".join(sections) + "\n", encoding="utf-8")

    print(f"\nReport bundle written to: {export_dir.as_posix()}")


def _parse_args(argv: list[str] | None = None) -> ReportOptions:
    """Read the command line.

    Args:
        argv (list[str] | None): Arguments (default: `sys.argv[1:]`).

    Returns:
        ReportOptions: The options.
    """
    parser = argparse.ArgumentParser(description="Read and summarize cProfile statistics")
    _ = parser.add_argument(
        "profile_file", nargs="?", default=DEFAULT_PROFILE, help="path to cProfile output (.prof)"
    )
    _ = parser.add_argument(
        "--sort",
        dest="sort_stats",
        choices=SORT_KEYS,
        default="cumtime",
        help="top functions order",
    )
    _ = parser.add_argument("--limit", type=int, default=40, help="number of rows to print")
    _ = parser.add_argument(
        "--include", nargs="*", default=[], help="only keep rows containing one of these tokens"
    )
    _ = parser.add_argument(
        "--exclude", nargs="*", default=[], help="drop rows containing any of these tokens"
    )
    _ = parser.add_argument(
        "--min-cumtime", type=float, default=0.0, help="minimum cumulative time (seconds)"
    )
    _ = parser.add_argument("--context", type=int, default=10, help="caller/callee context rows")
    _ = parser.add_argument(
        "--export-dir",
        default="",
        help=f"report bundle folder (default: {DEFAULT_REPORT_DIR}/<profile name>)",
    )
    _ = parser.add_argument(
        "--no-default-report", action="store_true", help="don't write the report bundle"
    )
    args = parser.parse_args(argv)
    return ReportOptions(
        profile_file=pathlib.Path(args.profile_file),
        filters=RowFilters(
            include=tuple(args.include),
            exclude=tuple(args.exclude),
            min_cumtime=args.min_cumtime,
        ),
        sort_stats=args.sort_stats,
        limit=args.limit,
        context=args.context,
        export_dir=pathlib.Path(args.export_dir) if args.export_dir else None,
        default_report=not args.no_default_report,
    )


def report(options: ReportOptions) -> int:
    """Print actionable profiling statistics and write the report bundle.

    Args:
        options (ReportOptions): What to report.

    Returns:
        int: The process exit status: 0, or `EXIT_NO_PROFILE` if the profile is missing.
    """
    if not options.profile_file.is_file():
        logger.error("Profile file '%s' does not exist.", options.profile_file)
        return EXIT_NO_PROFILE

    stats = pstats.Stats(options.profile_file.as_posix())
    _ = stats.strip_dirs()
    rows = _sort_rows(_apply_filters(_build_rows(stats), options.filters), options.sort_stats)
    header = _format_header(options.profile_file, stats, len(rows))

    print(header)
    print(_format_rows(rows, options.limit))
    print(_format_file_hotspots(rows, options.file_rows))
    print(_format_context(stats, rows, min(options.context, options.limit)))

    if options.default_report:
        export_dir = options.export_dir or (
            pathlib.Path.cwd() / DEFAULT_REPORT_DIR / options.profile_file.stem
        )
        _write_default_reports(export_dir, header, stats, rows, options)

    logger.info("Profile statistics printed successfully.")
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run the tool from the command line, timing it.

    Logs go to the console only: a log file would land in whatever directory
    the tool is run from (the repository root, usually).

    Args:
        argv (list[str] | None): Arguments (default: `sys.argv[1:]`).

    Returns:
        int: The process exit status.
    """
    tic = time.perf_counter()
    status = report(_parse_args(argv))
    logger.info("Elapsed time: %.3f s", time.perf_counter() - tic)
    return status


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="[%(asctime)s] [%(process)s] [%(name)s] [%(levelname)s]: "
        + "%(funcName)s -- %(message)s",
    )
    raise SystemExit(main())
