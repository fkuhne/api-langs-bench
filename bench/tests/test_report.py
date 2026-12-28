"""The report's tables, from saved runs."""

import json
from pathlib import Path
from typing import Any

import pytest

from bench.report import common_rate, main, report
from bench.results import compare, row
from tests.test_results import record

FAKE_SERVER = {"name": "fake-server"}


def at(
    run_id: str, service: str | None, rate: int, p50: float | None, **changes: Any
) -> dict[str, Any]:
    """A run of `stream-20` through the fake server; of the fake server alone without a service."""
    made = record(run_id)
    made["results"]["latency_ms"] = {"p50": p50, "p99": p50 and p50 + 10}
    made["workload"]["rate_per_s"] = rate
    made["rate_from"] = "--rate"
    made["backend"] = {"service": service, "stopped": None} if service else None
    made["stream"]["leaves"] = {"stop_ms": {"p50": 1.5}}
    made["resources"]["upstream"] = made["resources"]["backend"]
    return made | {"upstream": FAKE_SERVER} | changes


RUNS = [
    at("a", "go-gin", 100, 242.0),
    at("b", "go-gin", 1000, 243.0),
    at("c", "python-fastapi", 100, 244.5),
    at("d", "python-fastapi", 1000, 900.0),
    at("e", None, 100, 241.0),
]


@pytest.fixture
def runs(tmp_path: Path) -> Path:
    for run in RUNS:
        (tmp_path / f"{run['id']}.json").write_text(json.dumps(run))
    return tmp_path


def printed(runs_dir: Path, *arguments: str) -> tuple[int, str]:
    lines: list[str] = []
    code = main(arguments, runs_dir, lines.append)
    return code, "\n".join(lines)


def test_it_compares_at_the_highest_rate_every_backend_served(runs: Path) -> None:
    code, text = printed(runs)

    assert code == 0
    assert "## `stream-20`, from `fake-server`" in text
    assert "| `python-fastapi` | 100, not 1000 |" in text
    assert "| `go-gin` | 1000 or more |" in text
    assert "**What it adds,** at 100 a second" in text
    # 242.0 less the fake server's own 241.0; its first byte and its p99 come with the same.
    assert "| `go-gin` | 0.0 | 1.0 | 1.0 | 9.0 | 1.5 |" in text
    assert "| `go-gin` | 1,000/s | 0.50 | 20.0 |" in text
    assert "| `python-fastapi` | 1,000/s" not in text


def test_the_in_process_fake_has_no_upstream_to_take_away() -> None:
    from_fake = at("a", "go-gin", 100, 242.0, upstream={"name": "fake"})
    text = report(rows(from_fake), None)

    assert "To the whole answer, p50, ms" in text
    assert "| `go-gin` | 51.0 | 242.0 | 252.0 | 9.0 | 1.5 |" in text


def test_a_searched_ceiling_is_the_highest_rate() -> None:
    searched = [
        at("a", "go-gin", 100, 241.0, rate_from="workload"),
        at("b", "go-gin", 104, 400.0, rate_from="search"),
    ]

    assert "| `go-gin` | 100 |" in report(rows(*searched), None)


def test_a_rate_the_upstream_alone_didnt_serve_is_left_out() -> None:
    slow = [at("a", "go-gin", 1000, 3000.0), at("b", None, 1000, 10000.0)]
    text = report(rows(at("c", "go-gin", 100, 241.0), *slow), None)

    assert "Rates of 1,000 a second and more are left out" in text
    assert "| `go-gin` | 100 or more |" in text


def test_a_ceiling_past_the_upstreams_says_so() -> None:
    searched = [
        at("a", "go-gin", 1000, 241.0, rate_from="workload"),
        at("b", "go-gin", 1040, 400.0, rate_from="search"),
        at("c", None, 900, 10000.0),
    ]
    text = report(rows(*searched), None)

    assert "| `go-gin` | 1000, past what the upstream serves alone |" in text


def test_without_a_rate_in_common_no_times_are_compared() -> None:
    late = at("a", "python-fastapi", 100, None)
    late["results"]["rate_kept"] = False
    found = rows(late, at("b", "go-gin", 100, 241.0))
    text = report(found, None)

    assert common_rate(compare(found)[0]) is None
    assert "| `python-fastapi` | below 100 |" in text
    assert "No rate was served by every backend" in text


def test_a_rate_a_backend_never_got_leaves_none() -> None:
    assert common_rate({"targets": []}) is None


def test_it_says_whether_the_machines_timers_were_on_time() -> None:
    on_time, late, unknown = (at(name, "go-gin", 100, 241.0) for name in "abc")
    late["machine"] = {"description": "A Mac", "timers": {"median_late_ms": 3.4}}
    unknown["machine"] = {"description": "A Mac"}

    assert "0.20 to 0.20 ms late" in report(rows(on_time), None)
    assert "Every run is within 1 ms." in report(rows(on_time, unknown), None)
    assert "**1 of the 2 runs are past 1 ms" in report(rows(on_time, late), None)
    assert "don't say how late" in report(rows(unknown), None)


def test_it_adds_the_same_machines_footprint(runs: Path) -> None:
    for run_id, machine in (("1-footprint", "A Mac"), ("2-footprint", "Another")):
        made = {
            "id": run_id,
            "machine": {"description": machine},
            "backends": [
                {
                    "service": "go-gin",
                    "ready_ms": [80.0],
                    "docker_ms": [50.0],
                    "idle_memory_bytes": [2 << 20],
                    "image_unpacked_bytes": 50 << 20,
                }
            ],
        }
        (runs / f"{run_id}.json").write_text(json.dumps(made))

    _, text = printed(runs)

    assert "## Before any load, from `1-footprint`" in text


def test_it_refuses_what_cant_make_one_report(runs: Path, tmp_path: Path) -> None:
    other = at("z", "go-gin", 100, 241.0, campaign={"id": "other"})
    other["machine"] = {"description": "Another"}
    (runs / "z.json").write_text(json.dumps(other))

    assert printed(runs, "--set", "none") == (1, "report: no such set of runs: none")
    code, text = printed(runs, "--set", "other", "--set", "20261228T010000Z")
    assert (code, "different machines" in text) == (1, True)
    (tmp_path / "empty").mkdir()
    assert printed(tmp_path / "empty") == (1, "report: there are no runs")


def rows(*records: dict[str, Any]) -> list[dict[str, Any]]:
    return [row(one) for one in records]
