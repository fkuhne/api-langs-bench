"""The report's tables, from saved runs: how many requests each backend serves, what it adds to an
answer, what it costs, and what it needs before any load (spec/plan.md, step 6.2).

They come from the last full run, or from the sets it's given, which must be of one machine.
"""

import argparse
import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from bench.footprint import table as footprint_table
from bench.results import Results, Row, compare

RUNS_DIR = Path("/runs")
# How late a machine's timers may wake, at the median, for its times to be the report's
# (spec/decisions/0044).
TIMER_LIMIT_MS = 1.0

type Panel = dict[str, Any]
type Point = dict[str, Any]


class ReportError(Exception):
    """The runs asked for can't make one report."""


def _cell(value: float | None, places: int = 1) -> str:
    return "none" if value is None else f"{value:,.{places}f}"


def _added(value: float | None, alone: float | None) -> float | None:
    return None if value is None or alone is None else value - alone


def _lines(head: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    return "\n".join(f"| {' | '.join(cells)} |" for cells in (head, ["---"] * len(head), *rows))


def _backends(panel: Panel) -> list[Panel]:
    return [target for target in panel["targets"] if target["backend"] is not None]


def _point(target: Panel | None, rate: int | None) -> Point | None:
    points = target["points"] if target else []
    return next((point for point in points if point["rate"] == rate), None)


def upstream_limit(panel: Panel) -> int | None:
    """The lowest rate the upstream alone didn't serve in every pass; None when it served them all,
    or wasn't measured alone. From there on, a backend's numbers are the upstream's limit, not its
    own."""
    alone = next((target for target in panel["targets"] if target["backend"] is None), None)
    points = alone["points"] if alone else []
    return min((point["rate"] for point in points if point["served"] < point["runs"]), default=None)


def within(panel: Panel) -> Panel:
    """The panel without the rates the upstream alone didn't serve."""
    limit = upstream_limit(panel)
    if limit is None:
        return panel
    return panel | {
        "targets": [
            target | {"points": [point for point in target["points"] if point["rate"] < limit]}
            for target in panel["targets"]
        ]
    }


def common_rate(panel: Panel) -> int | None:
    """The highest rate that every backend served in every pass: where their times compare. None
    when there isn't one."""
    each = [
        {point["rate"] for point in target["points"] if point["served"] == point["runs"]}
        for target in _backends(panel)
    ]
    return max(set.intersection(*each), default=None) if each else None


def _served(panel: Panel, limit: int | None) -> str:
    """The highest rate each backend served: its ceiling, when one was searched for. One at the
    upstream's own `limit`, or past it, says so."""

    def highest(target: Panel) -> str:
        if found := target["ceiling"]:
            reached = limit is not None and (found["rate"] is None or found["rate"] >= limit)
            return f"{found['text']}{', past what the upstream serves alone' if reached else ''}"
        sent = [point for point in target["points"] if point["rate"] is not None]
        good = [point["rate"] for point in sent if point["served"] == point["runs"]]
        missed = [point["rate"] for point in sent if point["served"] < point["runs"]]
        if not good:
            return f"below {min(missed)}" if missed else "none"
        above = [rate for rate in missed if rate > max(good)]
        return f"{max(good)}, not {min(above)}" if above else f"{max(good)} or more"

    rows = [[f"`{target['backend']}`", highest(target)] for target in _backends(panel)]
    return _lines(["Backend", "Highest rate served, a second"], rows)


def _times(panel: Panel, rate: int) -> str:
    """What each backend adds to the upstream's own times, at one rate. From the in-process fake
    there's no upstream alone, so the times are the answer's own."""
    alone = _point(
        next((target for target in panel["targets"] if target["backend"] is None), None), rate
    )
    rows = []
    for target in _backends(panel):
        point = _point(target, rate) or {}
        times = [point.get(name) for name in ("first", "p50", "p99")]
        if alone:
            times = [
                _added(time, alone[name])
                for time, name in zip(times, ("first", "p50", "p99"), strict=True)
            ]
        cells = [*times, point.get("late_p99"), point.get("stop")]
        rows.append([f"`{target['backend']}`", *(_cell(cell) for cell in cells)])
    word = "Added to" if alone else "To"
    head = [
        "Backend",
        f"{word} the first byte, p50, ms",
        f"{word} the whole answer, p50, ms",
        f"{word} the whole answer, p99, ms",
        "A token's lateness, p99, ms",
        "Stops after a client leaves, p50, ms",
    ]
    return _lines(head, rows)


def _costs(panel: Panel) -> str:
    """The CPU a request takes and the highest memory, at every rate a backend served."""
    rows = []
    for target in _backends(panel):
        for point in target["points"]:
            if point["served"] == point["runs"]:
                rows.append(
                    [
                        f"`{target['backend']}`",
                        f"{point['rate']:,}/s",
                        _cell(point["cpu_ms"], 2),
                        _cell(point["memory_mib"]),
                    ]
                )
    return _lines(["Backend", "At", "CPU a request, ms", "Highest memory, MiB"], rows)


def chosen(results: Results, sets: Sequence[str]) -> list[Row]:
    """The runs of the sets asked for, or of the last set."""
    results.refresh()
    known = {found["id"]: found for found in results.sets()}
    if not known:
        raise ReportError("there are no runs")
    asked = list(sets) or [next(iter(known))]
    if unknown := [name for name in asked if name not in known]:
        raise ReportError(f"no such set of runs: {', '.join(unknown)}")
    if len({known[name]["machine"] for name in asked}) > 1:
        raise ReportError("the sets are of different machines, whose numbers aren't compared")
    return [run for run in results.rows() if run["set"] in asked]


def timers(runs: Sequence[Row]) -> str:
    """How late the machine's timers woke before each run, and whether its times can be the
    report's."""
    late = [run["timer_ms"] for run in runs if run["timer_ms"] is not None]
    if not late:
        return "The runs don't say how late the machine's timers woke."
    over = sum(ms > TIMER_LIMIT_MS for ms in late)
    verdict = (
        f"**{over} of the {len(late)} runs are past {TIMER_LIMIT_MS:g} ms, so their times aren't "
        "for the report.**"
        if over
        else f"Every run is within {TIMER_LIMIT_MS:g} ms."
    )
    return (
        f"Before each run, the machine's timers woke {min(late):.2f} to {max(late):.2f} ms late at "
        f"the median. {verdict}"
    )


def report(runs: Sequence[Row], footprint: dict[str, Any] | None) -> str:
    """The report's tables, in Markdown."""
    parts = [timers(runs)]
    for whole in compare(runs):
        panel, limit = within(whole), upstream_limit(whole)
        parts.append(f"## `{panel['workload']}`, from `{panel['upstream']}`")
        if limit is not None:
            parts.append(
                f"Rates of {limit:,} a second and more are left out: the upstream alone didn't "
                "serve them."
            )
        parts += ["**How much it serves**", _served(panel, limit)]
        rate = common_rate(panel)
        if rate is None:
            parts.append("No rate was served by every backend, so their times aren't compared.")
        else:
            parts += [f"**What it adds,** at {rate:,} a second", _times(panel, rate)]
        parts += ["**What it costs,** at each rate it served", _costs(panel)]
    if footprint:
        parts += [
            f"## Before any load, from `{footprint['id']}`",
            footprint_table(footprint["backends"]),
        ]
    return "\n\n".join(parts)


def _footprint(runs_dir: Path, machine: str | None) -> dict[str, Any] | None:
    """The machine's last footprint; None if it has none."""
    for path in sorted(runs_dir.glob("*-footprint.json"), reverse=True):
        record: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        if record["machine"]["description"] == machine:
            return record
    return None


def main(
    arguments: Sequence[str] | None = None,
    runs_dir: Path = RUNS_DIR,
    out: Callable[[str], None] = print,
) -> int:
    """Prints the tables."""
    parser = argparse.ArgumentParser(prog="report", description=__doc__.splitlines()[0])
    parser.add_argument(
        "--set",
        action="append",
        default=[],
        dest="sets",
        help="a full run's id, such as 20261228T005707Z; may be given more than once "
        "(default: the last one)",
    )
    asked = parser.parse_args(arguments)
    results = Results(runs_dir)
    try:
        runs = chosen(results, asked.sets)
    except ReportError as error:
        out(f"report: {error}")
        return 1
    out(report(runs, _footprint(runs_dir, runs[0]["machine"])))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
