"""What each backend takes before any load: the time it needs to start, its memory when idle, and
the size of its image (spec/decisions/0034).

    docker compose run --rm footprint [--backend NAME]... [--starts N]
"""

import argparse
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bench import repository
from bench.backends import (
    BACKENDS,
    FAKE_SERVER,
    IN_PROCESS,
    NO_HEALTHCHECKS,
    PORT,
    upstream_settings,
)
from bench.compose import PROJECT_DIR, WAIT_TIMEOUT_S, Compose
from bench.docker_api import DockerApi
from bench.pace import Tolerance
from bench.pace import probe as timer_probe
from bench.resources import MIB, Reading, reading
from bench.runner import MACHINE_SETTING, RUNS_DIR, machine, save

SCHEMA = "footprint-1"
STARTS = 10
# The last starts of each backend whose idle memory is read, and how long after it's ready.
IDLE_READS = 3
IDLE_AFTER_S = 5
# How often a starting backend is asked whether it's ready, in seconds, and how long it may take
# to answer once.
ASK_EVERY_S = 0.002
ASK_TIMEOUT_S = 1
READY = "/api/health/ready"


class NotReadyError(RuntimeError):
    """A backend started, and never said it was ready."""


def _ready(url: str) -> bool:
    try:
        # The address is always one of Docker's own containers.
        with urllib.request.urlopen(url, timeout=ASK_TIMEOUT_S) as answer:  # noqa: S310
            return bool(answer.status == 200)
    except urllib.error.HTTPError as refused:
        refused.close()
        return False
    except OSError:
        return False


@dataclass(frozen=True)
class Start:
    """One start, in milliseconds from asking Docker for it: when Docker answered, which is its own
    work, the same for every backend; and when the backend first said it was ready."""

    docker_ms: float
    ready_ms: float


@dataclass(frozen=True)
class Footprint:
    """Starts one backend at a time, and measures it before any load."""

    compose: Compose
    docker: DockerApi
    ready: Callable[[str], bool] = _ready
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], object] = time.sleep

    def of(self, service: str, starts: int) -> dict[str, Any]:
        """`service`'s footprint, over `starts` starts, each in a new container."""
        timed: list[Start] = []
        idle: list[Reading] = []
        for turn in range(1, starts + 1):
            self.compose.create(service, upstream_settings(IN_PROCESS) | NO_HEALTHCHECKS)
            container = self.compose.container(service)
            timed.append(self._start(service, container))
            if turn > starts - IDLE_READS:
                self.sleep(IDLE_AFTER_S)
                if (now := reading(self.docker.stats(container))) is not None:
                    idle.append(now)
        # The last container still runs: Compose tells the limits of a running one only.
        measured = {
            "service": service,
            "image": self.compose.image(service),
            "image_unpacked_bytes": self.docker.unpacked_bytes(container),
            "limits": self.compose.limits(service),
            "ready_ms": [round(start.ready_ms, 1) for start in timed],
            "docker_ms": [round(start.docker_ms, 1) for start in timed],
            "idle_memory_bytes": [now.memory for now in idle],
            "idle_by_kind": [now.kinds for now in idle],
        }
        self.compose.stop(service)
        return measured

    def _start(self, service: str, container: str) -> Start:
        begun = self.clock()
        self.docker.start(container)
        answered = self.clock()
        url = f"http://{self.docker.address(container)}:{PORT}{READY}"
        while not self.ready(url):
            if self.clock() - begun > WAIT_TIMEOUT_S:
                raise NotReadyError(f"{service} wasn't ready in {WAIT_TIMEOUT_S} s")
            self.sleep(ASK_EVERY_S)
        return Start((answered - begun) * 1000, (self.clock() - begun) * 1000)


def _spread(values: Sequence[float]) -> str:
    if not values:
        return "none"
    return f"{statistics.median(values):.1f} ({min(values):.1f} to {max(values):.1f})"


def _own(backend: dict[str, Any]) -> list[float]:
    """Each start's time past Docker's answer: Docker's own part varies more than a fast
    backend's whole start."""
    both = zip(backend["ready_ms"], backend["docker_ms"], strict=True)
    return [ready - docker for ready, docker in both]


def table(backends: Sequence[dict[str, Any]]) -> str:
    """The backends' footprints as a Markdown table, each number a median and a range."""
    lines = [
        "| Backend | Starts | Ready after, ms | Of it, after Docker's answer, ms "
        "| Idle memory, MiB | Image, unpacked, MiB |",
        "|---|---|---|---|---|---|",
    ]
    lines += [
        f"| `{backend['service']}` | {len(backend['ready_ms'])} | {_spread(backend['ready_ms'])} "
        f"| {_spread(_own(backend))} "
        f"| {_spread([size / MIB for size in backend['idle_memory_bytes']])} "
        f"| {backend['image_unpacked_bytes'] / MIB:.1f} |"
        for backend in backends
    ]
    return "\n".join(lines)


def main(
    arguments: Sequence[str] | None = None,
    footprint: Footprint | None = None,
    runs_dir: Path = RUNS_DIR,
    out: Callable[[str], object] = print,
    probe: Callable[[], list[float]] = timer_probe,
    describe: Callable[[], dict[str, Any]] = lambda: repository.describe(PROJECT_DIR),
) -> int:
    parser = argparse.ArgumentParser(prog="footprint", description=__doc__.splitlines()[0])
    parser.add_argument(
        "--backend",
        action="append",
        choices=BACKENDS,
        help="a backend to measure; may be given more than once (default: every backend)",
    )
    parser.add_argument(
        "--starts",
        type=int,
        default=STARTS,
        help=f"how many times to start each backend (default: {STARTS})",
    )
    options = parser.parse_args(arguments)
    footprint = footprint or Footprint(Compose(), DockerApi())
    compose = footprint.compose
    started = datetime.now(UTC)
    compose.stop(*BACKENDS, FAKE_SERVER)
    timers = Tolerance.of(probe())
    measured = []
    try:
        for service in dict.fromkeys(options.backend or BACKENDS):
            measured.append(footprint.of(service, options.starts))
            out(json.dumps(measured[-1]))
    finally:
        for service in (*BACKENDS, FAKE_SERVER):
            compose.start(service, {})
    path = save(
        {
            "schema": SCHEMA,
            "id": f"{started:%Y%m%dT%H%M%SZ}-footprint",
            "started_at": f"{started:%Y-%m-%dT%H:%M:%SZ}",
            "backends": measured,
            "idle_after_s": IDLE_AFTER_S,
            "repository": describe(),
            "machine": machine(compose, os.environ.get(MACHINE_SETTING) or None, timers),
        },
        runs_dir,
    )
    out(f"\n{table(measured)}\n\nsaved as runs/{path.name}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
