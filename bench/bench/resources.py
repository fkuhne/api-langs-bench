"""What a container uses during a run: its memory, read ten times a second, and its CPU, from the
kernel's own counters (spec/decisions/0034)."""

import http.client
import statistics
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from bench.docker_api import DockerApi, DockerError

READS_PER_S = 10
NS_PER_S = 1_000_000_000
MIB = 1 << 20


@dataclass(frozen=True)
class Reading:
    """One container at one moment. The CPU counters run from its start."""

    # Memory as `docker stats` counts it: without the file cache the kernel would drop first.
    memory: int
    # What that memory is: the process's own; files' pages in use; sockets' buffers; and the
    # rest, the kernel's own structures.
    anon: int
    file: int
    sock: int
    cpu_ns: int
    cpu_user_ns: int
    cpu_system_ns: int
    # The 100 ms periods in which the container ran under its CPU limit; those in which it used
    # its share up and was held back; and for how long, over all its threads.
    periods: int
    throttled_periods: int
    throttled_ns: int
    # When it was read, on the monotonic clock, in seconds.
    at_s: float = 0.0

    @property
    def kinds(self) -> dict[str, int]:
        """The memory, by kind."""
        rest = self.memory - self.anon - self.file - self.sock
        return {"anon": self.anon, "file": self.file, "sock": self.sock, "rest": rest}


def reading(stats: Mapping[str, Any], at_s: float = 0.0) -> Reading | None:
    """One answer of Docker's, on cgroup v2, read at `at_s`. None once the container has stopped."""
    memory = stats["memory_stats"]
    if "usage" not in memory:
        return None
    kinds, cpu = memory["stats"], stats["cpu_stats"]
    throttled = cpu["throttling_data"]
    return Reading(
        memory=memory["usage"] - kinds["inactive_file"],
        anon=kinds["anon"],
        file=kinds["file"] - kinds["inactive_file"],
        sock=kinds["sock"],
        cpu_ns=cpu["cpu_usage"]["total_usage"],
        cpu_user_ns=cpu["cpu_usage"]["usage_in_usermode"],
        cpu_system_ns=cpu["cpu_usage"]["usage_in_kernelmode"],
        periods=throttled["periods"],
        throttled_periods=throttled["throttled_periods"],
        throttled_ns=throttled["throttled_time"],
        at_s=at_s,
    )


def read(container: str) -> Reading | None:
    """The container now, or None once it has stopped."""
    return reading(DockerApi().stats(container), time.monotonic())


def ticks() -> tuple[int, ...]:
    """The whole machine's CPU time so far, in ticks, by kind: Docker's VM's, where it has one."""
    first = Path("/proc/stat").read_text().splitlines()[0]
    return tuple(int(count) for count in first.split()[1:])


@dataclass
class Watched:
    """What a watch saw: each container's readings in turn, by the name it was given, and the
    machine's ticks at both ends."""

    readings: dict[str, list[Reading]]
    ticks: tuple[tuple[int, ...], tuple[int, ...]] = ((), ())


@contextmanager
def watch(
    containers: Mapping[str, str],
    read: Callable[[str], Reading | None] = read,
    ticks: Callable[[], tuple[int, ...]] = ticks,
    period_s: float = 1 / READS_PER_S,
) -> Iterator[Watched]:
    """Reads each container when the block starts, every `period_s` in it, and when it ends. What
    it saw is whole once the block has ended."""
    seen = Watched({name: [] for name in containers})
    ended = threading.Event()

    def take() -> None:
        for name, container in containers.items():
            if (now := read(container)) is not None:
                seen.readings[name].append(now)

    def keep_reading() -> None:
        due = time.monotonic() + period_s
        while not ended.wait(max(0.0, due - time.monotonic())):
            # One reading missed under load is no reason to lose a run: `reads` tells.
            with suppress(OSError, http.client.HTTPException, DockerError):
                take()
            due = max(due + period_s, time.monotonic())

    # The first reading fails loudly, so a socket that isn't there is no silent gap in every run.
    before = ticks()
    take()
    reader = threading.Thread(target=keep_reading, daemon=True)
    reader.start()
    try:
        yield seen
    finally:
        ended.set()
        reader.join()
    take()
    seen.ticks = (before, ticks())


def described(readings: Sequence[Reading], answers: int) -> dict[str, Any] | None:
    """One container's use over a run, as a run's file records it: None with fewer than two
    readings to compare. `answers` is how many it gave, for the CPU time of each. One killed
    during the run is measured over the time it lived: from its first reading to its last."""
    if len(readings) < 2:
        return None
    first, last = readings[0], readings[-1]
    highest = max(readings, key=lambda now: now.memory)
    seconds = last.at_s - first.at_s
    cpu_s = (last.cpu_ns - first.cpu_ns) / NS_PER_S
    periods = last.periods - first.periods
    return {
        "reads": len(readings),
        "seconds": round(seconds, 1),
        "memory_bytes": {
            "first": first.memory,
            "median": round(statistics.median(now.memory for now in readings)),
            "max": highest.memory,
            "max_by_kind": highest.kinds,
        },
        "cpu": {
            "seconds": round(cpu_s, 3),
            "user_s": round((last.cpu_user_ns - first.cpu_user_ns) / NS_PER_S, 3),
            "system_s": round((last.cpu_system_ns - first.cpu_system_ns) / NS_PER_S, 3),
            # 1 is one CPU busy throughout.
            "cpus": round(cpu_s / seconds, 3) if seconds else None,
            "ms_per_request": round(cpu_s * 1000 / answers, 4) if answers else None,
            "periods": periods,
            "throttled_periods": last.throttled_periods - first.throttled_periods,
            "throttled_s": round((last.throttled_ns - first.throttled_ns) / NS_PER_S, 3),
        },
    }


# Where /proc/stat's first line counts the time nothing ran, waits for a disk included, and the
# time a VM's host kept from it. The first eight add up to all of it; the rest are in them already.
IDLE, IO_WAIT, STEAL, KINDS = 3, 4, 7, 8


def machine(before: Sequence[int], after: Sequence[int]) -> dict[str, float] | None:
    """How busy the whole machine's CPUs were between two readings of its ticks, from 0 to 1, and
    how much of them its host kept from it: None when no tick passed."""
    spent = [end - start for start, end in zip(before, after, strict=True)][:KINDS]
    total = sum(spent)
    if total == 0:
        return None
    idle = spent[IDLE] + spent[IO_WAIT]
    return {
        "busy": round((total - idle - spent[STEAL]) / total, 3),
        "steal": round(spent[STEAL] / total, 3),
    }
