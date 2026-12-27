"""A full run: the runs one command makes, and how `--resume` picks up the last one where it
stopped (spec/decisions/0035).

Each run's file names its full run and the options it was asked with, so the files alone say what's
done. A full run's work follows from its options and from its runs' results, the ceilings' search
included, so going through it again, with each saved run in place of a new one, leads to the first
run that's missing.
"""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# A run's place in its full run: its pass, its target, its workload, and its rate, None when it
# has none.
type Place = tuple[int, str, str, int | None]


class ResumeError(RuntimeError):
    """The last full run can't be resumed."""


@dataclass(frozen=True)
class Campaign:
    """One full run: its ID, the options it was asked with, and the runs it has saved."""

    id: str
    options: Mapping[str, Any]
    # Every run saved, by its place, in the order they were made: more than one where the machine
    # slept through the first.
    saved: Mapping[Place, tuple[Path, ...]] = field(default_factory=dict)

    def described(self) -> dict[str, Any]:
        """The full run, as each of its runs' files names it."""
        return {"id": self.id, "options": dict(self.options)}


def place(record: Mapping[str, Any]) -> Place:
    """A saved run's place in its full run."""
    workload = record["workload"]
    return (record["pass"], record["target"], workload["name"], workload.get("rate_per_s"))


def _records(runs_dir: Path) -> list[tuple[Path, dict[str, Any]]]:
    """Every run saved as part of a full run, oldest first."""
    found = []
    for path in sorted(runs_dir.glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        if record.get("campaign"):
            found.append((path, record))
    return found


def last(
    runs_dir: Path, schema: int, conditions: Callable[[Mapping[str, Any]], Mapping[str, Any]]
) -> Campaign:
    """The last full run in `runs_dir`, with the runs it has saved.

    `conditions` gives, for one of its runs, what a run made now would have in the same fields. It
    fails if any differs: the runs still missing would measure something else."""
    records = _records(runs_dir)
    if not records:
        raise ResumeError("no full run to resume: none of the saved runs belongs to one")
    newest = max(record["campaign"]["id"] for _, record in records)
    mine = [(path, record) for path, record in records if record["campaign"]["id"] == newest]
    saved: dict[Place, tuple[Path, ...]] = {}
    checked: set[tuple[str | None, str]] = set()
    for path, record in mine:
        if record["schema"] != schema:
            raise ResumeError(
                f"{newest} was made with schema {record['schema']}, and the runner writes {schema}"
            )
        # One run of each target is enough: the earlier resumes checked the rest.
        backend = record["backend"]["service"] if record["backend"] else None
        if (backend, record["upstream"]["name"]) not in checked:
            checked.add((backend, record["upstream"]["name"]))
            for name, now in conditions(record).items():
                then = _at(record, name)
                if now != then:
                    raise ResumeError(
                        f"{newest} can't be resumed: {name} was {then!r}, and is now {now!r}"
                    )
        saved[place(record)] = (*saved.get(place(record), ()), path)
    return Campaign(newest, mine[0][1]["campaign"]["options"], saved)


def _at(record: Mapping[str, Any], name: str) -> Any:
    """The field of `record` that `name` leads to, such as `backend.image`."""
    value: Any = record
    for key in name.split("."):
        value = value[key]
    return value
