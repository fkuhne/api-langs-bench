"""The saved runs, summed up for the web UI: a line for each run, and each set of runs compared
(spec/decisions/0040).

A set is a full run; or, for runs made before full runs had a name, those of one day, one commit
and one machine. Runs of two sets are never put together, so no two machines are compared
(spec/decisions/0008).
"""

import json
import statistics
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from bench.backends import BACKENDS, IN_PROCESS
from bench.ceiling import ceiling, served
from bench.resources import MIB
from bench.workload import WORKLOADS

# A run the machine slept through for this long, in seconds, is left out, as in the runner's tables.
ASLEEP_S = 1
# What's plotted and tabled of each run.
MEASURES = ("p50", "p99", "first", "late_p99", "stop", "cpu_ms", "memory_mib")

type Row = dict[str, Any]


def _at(record: Any, *path: str) -> Any:
    """What `record` holds at `path`; None where an older run doesn't have it."""
    for name in path:
        if not isinstance(record, dict):
            return None
        record = record.get(name)
    return record


def set_of(record: dict[str, Any]) -> str:
    """The set a run belongs to."""
    if campaign := _at(record, "campaign", "id"):
        return str(campaign)
    machine = _at(record, "machine", "description") or _at(record, "machine", "docker", "os")
    commit = str(_at(record, "repository", "commit") or "")[:7]
    return " · ".join((record["started_at"][:10], commit, str(machine)))


def row(record: dict[str, Any]) -> Row:
    """One run, in the few numbers the pages show."""
    results, workload = record["results"], record["workload"]
    due_ms = workload.get("due_ms")
    whole = bool(results.get("complete", True))
    used = _at(record, "resources", "backend" if record.get("backend") else "upstream")
    memory = _at(used, "memory_bytes", "max")
    return {
        "id": record["id"],
        "set": set_of(record),
        "started_at": record["started_at"],
        "machine": _at(record, "machine", "description"),
        "pass": record.get("pass", 1),
        "backend": _at(record, "backend", "service"),
        "upstream": _at(record, "upstream", "name") or IN_PROCESS,
        "workload": workload["name"],
        "rate": workload.get("rate_per_s"),
        "rate_from": record.get("rate_from"),
        "due_ms": due_ms,
        "requests": results["requests"],
        "good": results["statuses"].get("200", 0),
        "kept": bool(results.get("rate_kept", True)),
        "whole": whole,
        "served": due_ms is not None
        and served(
            results | {"rate_kept": results.get("rate_kept", True), "complete": whole}, due_ms
        ),
        "stopped": bool(_at(record, "backend", "stopped")),
        "asleep": (record.get("asleep_s") or 0) >= ASLEEP_S,
        "timer_ms": _at(record, "machine", "timers", "median_late_ms"),
        "p50": _at(results, "latency_ms", "p50"),
        "p99": _at(results, "latency_ms", "p99"),
        "first": _at(results, "first_byte_ms", "p50"),
        "late_p99": _at(record, "stream", "timed", "lateness_ms", "p99"),
        "stop": _at(record, "stream", "leaves", "stop_ms", "p50"),
        "cpu_ms": _at(used, "cpu", "ms_per_request"),
        "memory_mib": None if memory is None else round(memory / MIB, 1),
    }


class Results:
    """The runs in a folder. Each file is read once, since a run is never edited."""

    def __init__(self, runs_dir: Path) -> None:
        self._dir = runs_dir
        self._rows: dict[str, Row] = {}

    def refresh(self) -> None:
        """Reads the files that are new, and leaves out those that aren't runs."""
        for path in sorted(self._dir.glob("*.json")):
            if path.stem in self._rows or path.stem.endswith("-footprint"):
                continue
            self._rows[path.stem] = row(json.loads(path.read_text(encoding="utf-8")))

    def rows(self) -> list[Row]:
        """Every run, the newest first."""
        return sorted(self._rows.values(), key=lambda run: str(run["id"]), reverse=True)

    def run(self, run_id: str) -> dict[str, Any] | None:
        """One run's file, without oha's own output; None if there's no such run."""
        if run_id not in self._rows:
            return None
        text = (self._dir / f"{run_id}.json").read_text(encoding="utf-8")
        record: dict[str, Any] = json.loads(text)
        record.pop("oha", None)
        return record

    def sets(self) -> list[dict[str, Any]]:
        """Every set, the newest first, with how many runs it has."""
        found: dict[str, dict[str, Any]] = {}
        for run in self.rows():
            one = found.setdefault(
                run["set"], {"id": run["set"], "machine": run["machine"], "runs": 0}
            )
            one["runs"] += 1
        return list(found.values())

    def compared(self, set_id: str) -> list[dict[str, Any]]:
        """One set's panels: see `compare`."""
        return compare(run for run in self._rows.values() if run["set"] == set_id)


def compare(rows: Iterable[Row]) -> list[dict[str, Any]]:
    """A panel for each upstream and workload: its targets, the backends in their order and then
    the upstream alone, each with its points and its ceiling."""
    groups: dict[tuple[str, str], dict[str | None, list[Row]]] = {}
    for run in rows:
        if not run["asleep"]:
            group = groups.setdefault((run["upstream"], run["workload"]), {})
            group.setdefault(run["backend"], []).append(run)
    order = [workload.name for workload in WORKLOADS]
    places = sorted(groups, key=lambda key: (key[0], (*order, key[1]).index(key[1])))
    return [
        {
            "upstream": upstream,
            "workload": workload,
            "due_ms": next(iter(groups[upstream, workload].values()))[0]["due_ms"],
            "targets": [
                {"backend": name, "points": _points(runs), "ceiling": _ceiling(runs)}
                for name, runs in sorted(
                    groups[upstream, workload].items(), key=lambda item: _rank(item[0])
                )
            ],
        }
        for upstream, workload in places
    ]


def _rank(backend: str | None) -> int:
    return len(BACKENDS) if backend is None else BACKENDS.index(backend)


def _points(runs: Sequence[Row]) -> list[dict[str, Any]]:
    """A target's numbers at each rate that isn't a search's, lowest first: each the median of its
    passes. `served` counts the passes that served the rate."""
    rates: dict[int | None, list[Row]] = {}
    for run in runs:
        if run["rate_from"] != "search":
            rates.setdefault(run["rate"], []).append(run)
    return [
        {
            "rate": rate,
            "runs": len(rates[rate]),
            "served": sum(run["served"] for run in rates[rate]),
            "sound": all(run["kept"] and run["whole"] for run in rates[rate]),
            "stopped": sum(run["stopped"] for run in rates[rate]),
            **{measure: _median(rates[rate], measure) for measure in MEASURES},
        }
        for rate in sorted(rates, key=lambda rate: rate or 0)
    ]


def _median(runs: Sequence[Row], measure: str) -> float | None:
    known = [run[measure] for run in runs if run[measure] is not None]
    return round(statistics.median(known), 3) if known else None


def _ceiling(runs: Sequence[Row]) -> dict[str, Any] | None:
    """The ceiling a target's passes found: in words, and as a number when every pass found one.
    None when no ceiling was searched for."""
    passes: dict[int, dict[int, bool]] = {}
    for run in runs:
        if run["rate_from"] in ("workload", "search") and run["rate"] is not None:
            passes.setdefault(run["pass"], {})[run["rate"]] = run["served"]
    if not passes:
        return None
    found = [ceiling(tried) for tried in passes.values()]
    if any(point.kind != "found" for point in found):
        return {"rate": None, "text": ", ".join(str(point) for point in found)}
    middle = round(statistics.median(point.rate for point in found))
    return {"rate": middle, "text": f"{middle}"}
