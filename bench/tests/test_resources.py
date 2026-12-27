"""What a container used, from Docker's readings (spec/decisions/0034)."""

import time
from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import pytest

from bench import resources
from bench.docker_api import DockerApi, DockerError
from bench.resources import Reading, described, machine, reading, ticks, watch

# One answer of Docker's for a running container, cut down, with round numbers.
STATS: dict[str, Any] = {
    "memory_stats": {
        "usage": 1000,
        "stats": {"anon": 500, "file": 300, "inactive_file": 200, "sock": 50, "slab": 90},
        "limit": 536870912,
    },
    "cpu_stats": {
        "cpu_usage": {
            "total_usage": 30,
            "usage_in_kernelmode": 10,
            "usage_in_usermode": 20,
        },
        "throttling_data": {"periods": 4, "throttled_periods": 1, "throttled_time": 7},
    },
}
STOPPED = {"memory_stats": {}, "cpu_stats": {"cpu_usage": {"total_usage": 0}}}
S = 1_000_000_000


def at(
    memory: int, cpu_s: float = 0, periods: int = 0, throttled: int = 0, at_s: float = 0
) -> Reading:
    cpu = round(cpu_s * S)
    return Reading(memory, memory, 0, 0, cpu, cpu, 0, periods, throttled, throttled * S, at_s)


def test_memory_is_counted_as_docker_stats_does_and_split_by_kind() -> None:
    now = reading(STATS)

    assert now == Reading(800, 500, 100, 50, 30, 20, 10, 4, 1, 7)
    assert now.kinds == {"anon": 500, "file": 100, "sock": 50, "rest": 150}


def test_a_stopped_container_has_no_reading() -> None:
    assert reading(STOPPED) is None


def test_a_reading_comes_from_dockers_api(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(DockerApi, "stats", lambda self, container: STATS)

    now = resources.read("f198")

    assert now is not None
    assert now.at_s > 0
    assert replace(now, at_s=0) == reading(STATS)


def test_a_watch_reads_at_both_ends_and_in_between() -> None:
    asked: list[str] = []

    def read(container: str) -> Reading:
        asked.append(container)
        return at(len(asked))

    with watch({"backend": "f1", "upstream": "f2"}, read, lambda: (1, 2), 0.001) as seen:
        time.sleep(0.05)

    assert seen.readings["backend"][0] == at(1)
    assert len(seen.readings["backend"]) == len(seen.readings["upstream"]) > 2
    assert asked[-2:] == ["f1", "f2"]
    assert seen.ticks == ((1, 2), (1, 2))


def test_a_reading_missed_or_a_container_stopped_ends_no_run() -> None:
    answers: list[Reading | Exception | None] = [at(1), DockerError("busy"), OSError("timeout")]

    def read(container: str) -> Reading | None:
        answer = answers.pop(0) if answers else None
        if isinstance(answer, Exception):
            raise answer
        return answer

    with watch({"backend": "f1"}, read, lambda: (1,), 0.001) as seen:
        time.sleep(0.05)

    assert seen.readings == {"backend": [at(1)]}


def test_a_watch_that_cannot_read_at_all_fails_at_once() -> None:
    def read(container: str) -> Reading:
        raise FileNotFoundError("no socket")

    with pytest.raises(FileNotFoundError), watch({"backend": "f1"}, read, lambda: (1,)):
        pytest.fail("the block ran")


def test_a_runs_use_is_the_counters_difference_and_the_highest_memory() -> None:
    readings = [at(100, 1, 10, 0, 70), at(400, 5, 150, 3, 90), at(200, 16, 310, 30, 100)]

    assert described(readings, 3000) == {
        "reads": 3,
        "seconds": 30,
        "memory_bytes": {
            "first": 100,
            "median": 200,
            "max": 400,
            "max_by_kind": {"anon": 400, "file": 0, "sock": 0, "rest": 0},
        },
        "cpu": {
            "seconds": 15.0,
            "user_s": 15.0,
            "system_s": 0.0,
            "cpus": 0.5,
            "ms_per_request": 5.0,
            "periods": 300,
            "throttled_periods": 30,
            "throttled_s": 30.0,
        },
    }


@pytest.mark.parametrize("readings", [[], [at(1)]])
def test_one_reading_tells_no_use(readings: Sequence[Reading]) -> None:
    assert described(readings, 3000) is None


def test_no_answer_and_no_time_have_no_cost() -> None:
    use = described([at(1), at(1, 1)], 0)

    assert use is not None
    assert (use["cpu"]["ms_per_request"], use["cpu"]["cpus"]) == (None, None)


def test_the_machines_ticks_say_how_busy_it_was() -> None:
    before = (10, 0, 0, 100, 0, 0, 0, 0, 0, 0)
    after = (40, 0, 10, 140, 10, 0, 0, 10, 30, 0)

    # 100 ticks: 40 of work, 50 idle or waiting for a disk, and 10 the host kept.
    assert machine(before, after) == {"busy": 0.4, "steal": 0.1}
    assert machine(before, before) is None
    assert len(ticks()) >= 8
