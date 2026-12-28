"""The saved runs, summed up for the web UI."""

import json
from pathlib import Path
from typing import Any

from bench.results import Results, compare, row


def record(run_id: str, **changes: Any) -> dict[str, Any]:
    """A run's file, with only what the pages read."""
    made: dict[str, Any] = {
        "id": run_id,
        "started_at": "2026-12-28T01:00:00Z",
        "campaign": {"id": "20261228T010000Z", "options": {}},
        "pass": 1,
        "rate_from": "workload",
        "asleep_s": 0.0,
        "backend": {"service": "go-gin", "stopped": None},
        "upstream": {"name": "fake"},
        "workload": {"name": "stream-20", "rate_per_s": 100, "due_ms": 240},
        "machine": {"description": "A Mac", "timers": {"median_late_ms": 0.2}},
        "repository": {"commit": "0123456789"},
        "results": {
            "requests": 3000,
            "statuses": {"200": 2999, "503": 1},
            "rate_kept": True,
            "complete": True,
            "latency_ms": {"p50": 241.0, "p99": 250.0},
            "first_byte_ms": {"p50": 51.0},
        },
        "stream": {
            "timed": {"lateness_ms": {"p99": 9.0}},
            "leaves": {"stop_ms": {"p50": 1.5}},
        },
        "resources": {
            "backend": {"cpu": {"ms_per_request": 0.5}, "memory_bytes": {"max": 20 << 20}}
        },
        "oha": {"big": 1},
    }
    return made | changes


def test_a_run_is_summed_up() -> None:
    assert row(record("a")) == {
        "id": "a",
        "set": "20261228T010000Z",
        "started_at": "2026-12-28T01:00:00Z",
        "machine": "A Mac",
        "pass": 1,
        "backend": "go-gin",
        "upstream": "fake",
        "workload": "stream-20",
        "rate": 100,
        "rate_from": "workload",
        "due_ms": 240,
        "requests": 3000,
        "good": 2999,
        "kept": True,
        "whole": True,
        "served": True,
        "stopped": False,
        "asleep": False,
        "timer_ms": 0.2,
        "p50": 241.0,
        "p99": 250.0,
        "first": 51.0,
        "late_p99": 9.0,
        "stop": 1.5,
        "cpu_ms": 0.5,
        "memory_mib": 20.0,
    }


def test_an_older_run_lacks_what_it_didnt_record() -> None:
    old = record("a", stream=None)
    for name in ("campaign", "resources", "upstream", "asleep_s"):
        del old[name]

    found = row(old)

    assert found["set"] == "2026-12-28 · 0123456 · A Mac"
    assert (found["upstream"], found["asleep"]) == ("fake", False)
    assert (found["cpu_ms"], found["memory_mib"], found["late_p99"]) == (None, None, None)


def save(folder: Path, *records: dict[str, Any]) -> None:
    for each in records:
        (folder / f"{each['id']}.json").write_text(json.dumps(each), encoding="utf-8")


def test_the_folder_is_read_once_and_its_other_files_left_out(tmp_path: Path) -> None:
    save(tmp_path, record("a"), record("b", campaign={"id": "z"}))
    save(tmp_path, {"id": "20261228T005037Z-footprint"})
    results = Results(tmp_path)
    results.refresh()
    save(tmp_path, record("c"))

    assert [run["id"] for run in results.rows()] == ["b", "a"]
    results.refresh()
    assert [run["id"] for run in results.rows()] == ["c", "b", "a"]
    assert results.sets() == [
        {"id": "20261228T010000Z", "machine": "A Mac", "runs": 2},
        {"id": "z", "machine": "A Mac", "runs": 1},
    ]
    found = results.run("a")
    assert found is not None
    assert "oha" not in found
    assert found["results"]["requests"] == 3000
    assert results.run("../secret") is None
    assert len(results.compared("z")) == 1
    assert results.compared("none") == []


def at(rate: int, p50: float, run_pass: int = 1, **changes: Any) -> dict[str, Any]:
    made = record(f"{changes.get('rate_from')}-{rate}-{run_pass}", **changes)
    made["pass"] = run_pass
    made["workload"] = made["workload"] | {"rate_per_s": rate}
    made["results"] = made["results"] | {"latency_ms": {"p50": p50, "p99": p50 + 9}}
    return row(made)


def test_the_points_are_the_passes_medians_without_the_searchs() -> None:
    [panel] = compare(
        [
            at(200, 300),
            at(100, 241),
            at(100, 243, 2),
            at(100, 999, 3, asleep_s=5.0),
            at(150, 242, rate_from="search"),
        ]
    )

    assert (panel["upstream"], panel["workload"], panel["due_ms"]) == ("fake", "stream-20", 240)
    [target] = panel["targets"]
    assert [(p["rate"], p["runs"], p["served"], p["p50"]) for p in target["points"]] == [
        (100, 2, 2, 242.0),
        (200, 1, 0, 300),
    ]


def test_a_ceiling_is_a_number_once_every_pass_finds_one() -> None:
    def ceiling(*rows: dict[str, Any]) -> Any:
        return compare(rows)[0]["targets"][0]["ceiling"]

    first = (at(100, 241), at(105, 300, rate_from="search"))

    assert ceiling(*first) == {"rate": 100, "text": "100"}
    assert ceiling(*first, at(100, 300, 2)) == {"rate": None, "text": "100, below 100"}
    assert ceiling(at(100, 241, rate_from="--rate")) is None


def test_the_backends_come_in_their_order_then_the_upstream_alone() -> None:
    alone = record("b", backend=None, upstream={"name": "fake-server"})
    alone["resources"] = {"backend": None, "upstream": {"cpu": {"ms_per_request": 0.1}}}
    gin = record("a", upstream={"name": "fake-server"})
    python = gin | {"id": "c", "backend": {"service": "python-fastapi"}}
    whole = gin | {"id": "d", "workload": {"name": "whole-20", "rate_per_s": 1, "due_ms": 240}}
    llama = gin | {"id": "e", "workload": {"name": "llama-20"}, "upstream": {"name": "llama-cpp"}}

    panels = compare([row(each) for each in (llama, whole, alone, gin, python)])

    assert [(panel["upstream"], panel["workload"]) for panel in panels] == [
        ("fake-server", "stream-20"),
        ("fake-server", "whole-20"),
        ("llama-cpp", "llama-20"),
    ]
    assert [target["backend"] for target in panels[0]["targets"]] == [
        "python-fastapi",
        "go-gin",
        None,
    ]
    [one] = panels[2]["targets"]
    assert (one["points"][0]["rate"], one["ceiling"]) == (None, None)
