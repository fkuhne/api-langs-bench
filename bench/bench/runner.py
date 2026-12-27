"""The runner: each workload sent to each backend in turn, from each upstream, in passes, each run
saved once (spec/decisions/0018, spec/decisions/0020, spec/decisions/0026, spec/decisions/0028).

    docker compose run --rm runner [--upstream NAME]... [--workload NAME]... [--backend NAME]...
                                   [--rate N]... [--passes N]
    docker compose run --rm runner --resume
"""

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from bench import oha, repository, resources
from bench import probe as stream_probe
from bench.backends import (
    BACKENDS,
    FAKE_SERVER,
    IN_PROCESS,
    LLAMA_CPP,
    NO_HEALTHCHECKS,
    upstream_settings,
    upstream_url,
    url,
)
from bench.campaign import Campaign, ResumeError, last
from bench.ceiling import Ceiling, ceiling, next_rate, served
from bench.compose import PROJECT_DIR, Compose
from bench.pace import PROBE_GAP_MS, PROBE_SLEEPS, Tolerance
from bench.pace import probe as timer_probe
from bench.resources import MIB
from bench.workload import LLAMA_20, WORKLOADS, Load, Workload

# Where the runner's service mounts the repository's `runs/`.
RUNS_DIR = Path("/runs")
# The version of a run's file. It changes when a field's meaning does. 3 names the upstream; 4 adds
# the cores (spec/decisions/0027); 5 adds the files a container may open (spec/decisions/0029),
# the workload in the name, where the rate came from, whether a container stopped, how the load
# generator's connections take their ports, and how long the machine slept (spec/decisions/0028);
# 6 adds Go's memory limit (spec/decisions/0030); 7 adds what the probe saw of the streams
# (spec/decisions/0031); 8 counts a token as joined by a gap under 1 ms (spec/decisions/0032); 9
# adds the memory and CPU used (spec/decisions/0034); 10 names the full run each run is part of
# (spec/decisions/0035).
SCHEMA = 10
# How many times every backend is run at every rate, unless `--passes` says.
PASSES = 3
# The owner's description of the host, which Docker can't see from inside a VM.
MACHINE_SETTING = "BENCH_MACHINE"
# How long oha may take beyond the time it sends for, in seconds, before the run is given up.
GRACE_S = 2 * oha.REQUEST_TIMEOUT_S
# How far the wall clock may run ahead of the monotonic clock during a run, in seconds, before
# the machine is taken to have slept: a sleep pauses Docker's VM, and a run it spans measures the
# pause. Such a run is made again, at most this many times in all, and left out of the tables.
ASLEEP_S = 1
TRIES = 3

# Every upstream a run can have, and those run unless `--upstream` says: llama.cpp needs its
# model, so it's run only when asked (spec/decisions/0026).
UPSTREAMS = (IN_PROCESS, FAKE_SERVER, LLAMA_CPP)
DEFAULT_UPSTREAMS = (IN_PROCESS, FAKE_SERVER)
# Where a run's rate came from: one of its workload's own, one the ceiling's search chose, or one
# asked for with `--rate`, when no ceiling is searched (spec/decisions/0028).
FROM_WORKLOAD, FROM_SEARCH, FROM_OPTION = "workload", "search", "--rate"
# Each workload sent at fixed rates, by its name, and the order of every workload's tables.
WORKLOAD_NAMES = {workload.name: workload for workload in WORKLOADS}
ORDER = (*WORKLOAD_NAMES, LLAMA_20.name)
# What each upstream's tables are headed with.
TITLES = {
    IN_PROCESS: "From each backend's in-process fake",
    FAKE_SERVER: "Through the fake server",
    LLAMA_CPP: "Through llama.cpp",
}


@dataclass(frozen=True)
class Target:
    """What a run's load is sent to: a backend answering from an upstream, or, with no backend,
    the upstream alone."""

    backend: str | None
    upstream: str

    @property
    def name(self) -> str:
        """The target, for a run's name and a table's row."""
        return f"{self.backend}-{self.upstream}" if self.backend else f"{self.upstream}-alone"

    def url(self, path: str) -> str:
        return url(self.backend, path) if self.backend else upstream_url(self.upstream, path)


class LoadError(RuntimeError):
    """The load generator ended in error, before it printed any results."""

    def __init__(self, command: Sequence[str], errors: str) -> None:
        super().__init__(f"`{' '.join(command)}` failed: {errors}")
        self.errors = errors.strip()


def _load(command: Sequence[str], timeout_s: int) -> str:
    # The command is always one of oha's own, built by `bench.oha`.
    result = subprocess.run(  # noqa: S603
        command, capture_output=True, text=True, check=False, timeout=timeout_s
    )
    if result.returncode != 0:
        raise LoadError(command, result.stderr)
    return result.stdout


def _network() -> dict[str, Any]:
    """How this process's TCP connections take their ports: whether a new one may reuse one still
    in TIME-WAIT, and the range they're taken from (spec/decisions/0028)."""
    ipv4 = Path("/proc/sys/net/ipv4")
    low, high = (int(port) for port in (ipv4 / "ip_local_port_range").read_text().split())
    return {"tcp_tw_reuse": int((ipv4 / "tcp_tw_reuse").read_text()), "local_ports": [low, high]}


def _size(to: str, load: Load) -> int:
    """The size of one answer's body, asked for once."""
    request = urllib.request.Request(  # noqa: S310
        to,
        data=json.dumps(load.body).encode(),
        headers={"Content-Type": "application/json"},
        method=load.method,
    )
    # The address is always one of the runner's own targets, on Compose's network.
    with urllib.request.urlopen(request, timeout=oha.REQUEST_TIMEOUT_S) as response:  # noqa: S310
        return len(response.read())


@dataclass(frozen=True)
class Runner:
    """Runs a workload against one target at a time, and saves what it measured."""

    compose: Compose
    runs_dir: Path = RUNS_DIR
    # The host, in the owner's words.
    machine: str | None = None
    load: Callable[[Sequence[str], int], str] = _load
    size: Callable[[str, Load], int] = _size
    now: Callable[[], datetime] = lambda: datetime.now(UTC)
    probe: Callable[[], list[float]] = timer_probe
    # The probe that times each event of a sample of streams, beside oha's (spec/decisions/0031).
    streams: Callable[..., list[stream_probe.Stream]] = stream_probe.sample
    # What reads the containers' memory and CPU while the load is sent (spec/decisions/0034).
    watch: Callable[[Mapping[str, str]], AbstractContextManager[resources.Watched]] = (
        resources.watch
    )
    repository: Callable[[], dict[str, Any]] = lambda: repository.describe(PROJECT_DIR)
    # The cores this process, and so the load generator it starts, may run on.
    cores: Callable[[], list[int]] = lambda: sorted(os.sched_getaffinity(0))
    # How the load generator's connections take their ports.
    network: Callable[[], dict[str, Any]] = _network
    # The wall clock and the monotonic clock, in seconds. A sleep stops only the second.
    clocks: Callable[[], tuple[float, float]] = lambda: (time.time(), time.monotonic())

    def run(
        self,
        target: Target,
        workload: Load,
        run_pass: int = 1,
        rate_from: str = FROM_WORKLOAD,
        campaign: Campaign | None = None,
    ) -> Path:
        """One run: `workload` against `target`, no other backend running. The backend and the
        fake server each start in a new container, with the settings the workload asks."""
        self.compose.stop(*(other for other in BACKENDS if other != target.backend))
        if target.upstream == FAKE_SERVER:
            self.compose.start(FAKE_SERVER, workload.environment | NO_HEALTHCHECKS, fresh=True)
        elif target.upstream == LLAMA_CPP:
            # Kept running from one run to the next: its model takes seconds to load.
            self.compose.start(LLAMA_CPP, {})
        if target.backend:
            settings = workload.environment | upstream_settings(target.upstream) | NO_HEALTHCHECKS
            self.compose.start(target.backend, settings, fresh=True)
            sent = workload
        else:
            sent = workload.alone()
        # Read while they run: a backend past its memory limit may not outlive the load.
        backend: dict[str, Any] | None = None
        if target.backend:
            backend = {
                "service": target.backend,
                "image": self.compose.image(target.backend),
                # As Docker holds the container to them: 0 is no limit, a None cpuset any core,
                # and None open files what Docker's daemon gives (R5).
                "limits": self.compose.limits(target.backend),
            }
        upstream: dict[str, Any] = {
            "name": target.upstream,
            # The in-process fake is part of the backend's own image, and its limits.
            "image": None if target.upstream == IN_PROCESS else self.compose.image(target.upstream),
            "limits": None
            if target.upstream == IN_PROCESS
            else self.compose.limits(target.upstream),
        }
        watched = {"backend": self.compose.container(target.backend)} if target.backend else {}
        if target.upstream != IN_PROCESS:
            watched["upstream"] = self.compose.container(target.upstream)
        timers = Tolerance.of(self.probe())
        wall, steady = self.clocks()
        started = self.now()
        to = target.url(sent.path)
        # Both fakes answer the same request with the same bytes every time, so one answer's
        # size says whether every other one was whole. A real model's answers vary.
        answer_bytes = self.size(to, sent) if isinstance(sent, Workload) else None
        warmup = self._try(sent, to, warmup=True)
        # In a streamed run, the probe sends some of the rate, and oha the rest, together. Through
        # the fake server, some of the probe's streams leave (spec/decisions/0031).
        probed = _probed(sent)
        leaving = probed is not None and target.upstream == FAKE_SERVER
        oha_load = probed.at(probed.rate - stream_probe.RATE) if probed else sent
        command = oha.command(oha_load, to)
        with self.watch(watched) as used, ThreadPoolExecutor(max_workers=1) as pool:
            sampling = (
                pool.submit(
                    self.streams,
                    to,
                    probed.body,
                    upstream=target.backend is None,
                    seconds=probed.duration_s,
                    leave=leaving,
                )
                if probed
                else None
            )
            measured = self._try(oha_load, to)
            sampled = sampling.result() if sampling else None
        wall_end, steady_end = self.clocks()
        # None while it ran to the end; otherwise its exit code, and whether its memory limit
        # killed it.
        if backend:
            backend["stopped"] = self.compose.stopped(backend["service"])
        upstream["stopped"] = (
            None if target.upstream == IN_PROCESS else self.compose.stopped(target.upstream)
        )
        # oha may end in error when its target stops: its name no longer resolves. Otherwise
        # an error is the runner's own, and ends it.
        for sending in (warmup, measured):
            if isinstance(sending, LoadError) and not (
                (backend and backend["stopped"]) or upstream["stopped"]
            ):
                raise sending
        results = _results(measured)
        # Every answer the target gave while it was watched: to oha, and to the probe.
        answers = sum(results.statuses.values())
        answers += sum(stream.status is not None for stream in sampled or ())
        record = {
            "schema": SCHEMA,
            "id": f"{started:%Y%m%dT%H%M%SZ}-{target.name}-{sent.label}",
            "started_at": f"{started:%Y-%m-%dT%H:%M:%SZ}",
            # The full run this one is part of, which `--resume` finds it by.
            "campaign": campaign.described() if campaign else None,
            "pass": run_pass,
            "rate_from": rate_from,
            # How long the machine slept during the run, as far as the clocks tell.
            "asleep_s": round(max(0.0, (wall_end - wall) - (steady_end - steady)), 1),
            "target": target.name,
            # None when the load goes straight to the upstream.
            "backend": backend,
            "upstream": upstream,
            "workload": sent.described(),
            "load_generator": {
                "name": "oha",
                "version": self.load([oha.OHA, "--version"], GRACE_S).strip().removeprefix("oha "),
                "command": command,
                "cores": self.cores(),
                "network": self.network(),
            },
            "repository": self.repository(),
            "machine": machine(self.compose, self.machine, timers),
            "warmup": {"requests": 0 if isinstance(warmup, LoadError) else warmup.requests},
            # What oha sent: the rate, less the probe's share in a streamed run.
            "results": results.described(oha_load, answer_bytes),
            "oha": results.raw,
            "stream": None
            if probed is None or sampled is None
            else stream_probe.summary(
                sampled,
                first_token_ms=probed.settings.first_token_ms,
                token_gap_ms=probed.settings.token_gap_ms,
                seen=self._closes(started) if leaving else None,
            ),
            "resources": {
                role: resources.described(used.readings[role], answers) if role in watched else None
                for role in ("backend", "upstream")
            }
            | {"machine": resources.machine(*used.ticks)},
        }
        return save(record, self.runs_dir)

    def conditions(self, record: Mapping[str, Any]) -> dict[str, Any]:
        """What a run of the same target would have now, in the fields of `record` that a full
        run's runs must share: its images, its limits, its cores and its machine. The backends and
        the fake server must be running, as Compose starts them for the runner."""
        docker = machine(self.compose, self.machine, Tolerance.of([0.0]))["docker"]
        now: dict[str, Any] = {
            "machine.description": self.machine,
            "machine.docker": docker,
            "load_generator.cores": self.cores(),
        }
        if record["backend"]:
            service = record["backend"]["service"]
            now["backend.image"] = self.compose.image(service)
            now["backend.limits"] = self.compose.limits(service)
        upstream = record["upstream"]["name"]
        if upstream == LLAMA_CPP:
            self.compose.start(LLAMA_CPP, {})
        if upstream != IN_PROCESS:
            now["upstream.image"] = self.compose.image(upstream)
            now["upstream.limits"] = self.compose.limits(upstream)
        return now

    def _closes(self, started: datetime) -> dict[str, stream_probe.Close]:
        """The fake server's lines for the probe's streams closed early: every line its container
        wrote since the run started, which is all of them, since it was started for the run."""
        since = f"{started:%Y-%m-%dT%H:%M:%SZ}"
        return stream_probe.closes(self.compose.logs(FAKE_SERVER, since=since))

    def restore(self) -> None:
        """Every backend and the fake server running again, with the settings `.env` gives."""
        for service in (*BACKENDS, FAKE_SERVER):
            self.compose.start(service, {})

    def _send(self, load: Load, to: str, *, warmup: bool = False) -> str:
        limit = oha.time_limit_s(load, warmup=warmup) + GRACE_S
        return self.load(oha.command(load, to, warmup=warmup), limit)

    def _try(self, load: Load, to: str, *, warmup: bool = False) -> oha.Results | LoadError:
        """What oha measured, or how it failed."""
        try:
            return oha.parse(self._send(load, to, warmup=warmup))
        except LoadError as error:
            return error


def machine(compose: Compose, description: str | None, timers: Tolerance) -> dict[str, Any]:
    """The machine, as a file of results records it: the owner's words, what Docker says of it, and
    how late its sleeps woke just before (spec/decisions/0015)."""
    docker = compose.docker_info()
    return {
        "description": description,
        "docker": {
            "version": docker["ServerVersion"],
            "os": docker["OperatingSystem"],
            "kernel": docker["KernelVersion"],
            "architecture": docker["Architecture"],
            "cpus": docker["NCPU"],
            "memory_bytes": docker["MemTotal"],
        },
        "compose": compose.version(),
        "timers": {
            "sleeps": PROBE_SLEEPS,
            "gap_ms": PROBE_GAP_MS,
            "median_late_ms": round(timers.median_ms, 3),
            "p99_late_ms": round(timers.p99_ms, 3),
        },
    }


def _probed(load: Load) -> Workload | None:
    """The load the probe rides on: a streamed workload at a rate high enough to share."""
    if isinstance(load, Workload) and load.streams and load.rate >= stream_probe.MIN_RATE:
        return load
    return None


def _results(sending: oha.Results | LoadError) -> oha.Results:
    return oha.failed(sending.errors) if isinstance(sending, LoadError) else sending


def save(record: dict[str, Any], runs_dir: Path) -> Path:
    """Writes a run's file, once: it fails if the file is already there."""
    path = runs_dir / f"{record['id']}.json"
    with path.open("x", encoding="utf-8") as file:
        json.dump(record, file, indent=2, ensure_ascii=False)
        file.write("\n")
    return path


def _load_of(workload: dict[str, Any]) -> str:
    """A recorded workload's load, for a line or a row: its rate, or its requests in turn."""
    if "rate_per_s" in workload:
        return f"{workload['rate_per_s']}/s"
    return f"{workload['requests']}, one at a time"


def summary(path: Path) -> str:
    """One line on a saved run."""
    record = json.loads(path.read_text(encoding="utf-8"))
    results = record["results"]
    latency = results["latency_ms"]
    kept = "" if results["rate_kept"] else ", THE LOAD WASN'T KEPT"
    kept += "" if results["complete"] else ", NOT EVERY ANSWER WAS WHOLE"
    for role, container in (("BACKEND", record["backend"]), ("UPSTREAM", record["upstream"])):
        if container and container.get("stopped"):
            stopped = container["stopped"]
            memory = ", out of memory" if stopped["out_of_memory"] else ""
            kept += f", THE {role} STOPPED (exit {stopped['exit_code']}{memory})"
    if "failed" in record["oha"]:
        kept += f", OHA FAILED ({record['oha']['failed']})"
    if not _awake(record):
        kept += f", THE MACHINE SLEPT FOR {record['asleep_s']} s"
    return (
        f"{record['target']}, {record['workload']['name']} at {_load_of(record['workload'])}: "
        f"{results['requests']} requests of {results['requests_due']} due{kept}; "
        f"statuses {results['statuses']}, errors {results['errors']}; "
        f"latency p50 {latency['p50']} ms, p95 {latency['p95']}, p99 {latency['p99']}; "
        f"first byte p50 {results['first_byte_ms']['p50']}{_probed_line(record.get('stream'))}"
        f"{_used_line(record)}; "
        f"saved as runs/{path.name}"
    )


def _probed_line(stream: dict[str, Any] | None) -> str:
    """What the probe saw, for a run's line; nothing when it didn't ride on the run."""
    if stream is None:
        return ""
    timed = stream["timed"]
    line = (
        f"; the probe's {timed['streams']} whole streams of {stream['streams']}: gaps p50 "
        f"{timed['gap_ms']['p50']} ms, p99 {timed['gap_ms']['p99']}, joined {timed['joined']}"
    )
    leaves = stream["leaves"]
    if leaves:
        line += (
            f"; {leaves['seen']} of {leaves['left']} leaves seen, after p50 "
            f"{leaves['stop_ms']['p50']} ms, p99 {leaves['stop_ms']['p99']}"
        )
    return line


def _used(record: dict[str, Any]) -> dict[str, Any] | None:
    """What a run's target used: the backend, or the upstream alone. None when it wasn't read, as
    in runs before schema 9."""
    used: dict[str, Any] | None = record.get("resources", {}).get(
        "backend" if record["backend"] else "upstream"
    )
    return used


def _held_back(cpu: dict[str, Any]) -> float | None:
    """The share of its periods in which the CPU limit held a container back, in percent: None
    without a limit, when the kernel counts no periods."""
    return cpu["throttled_periods"] / cpu["periods"] * 100 if cpu["periods"] else None


def _used_line(record: dict[str, Any]) -> str:
    """What the target used, for a run's line; nothing when it wasn't read."""
    used = _used(record)
    if used is None:
        return ""
    cpu, held = used["cpu"], _held_back(used["cpu"])
    return (
        f"; used {cpu['cpus']} CPUs, {cpu['ms_per_request']} ms a request"
        f"{'' if held is None else f', held back in {held:.1f}% of periods'}"
        f", and up to {used['memory_bytes']['max'] / MIB:.1f} MiB"
    )


def _spread(values: Sequence[float | None], *, signed: bool = False, places: int = 1) -> str:
    """The median of a number over the passes, and its range."""
    known = [value for value in values if value is not None]
    show = f"{{:{'+' if signed else ''}.{places}f}}"
    if not known:
        return "none"
    if len(known) == 1:
        return show.format(known[0])
    middle, low, high = (show.format(v) for v in (statistics.median(known), min(known), max(known)))
    return f"{middle} ({low} to {high})"


def _added(run: dict[str, Any], alone: dict[str, Any] | None, time: str) -> float | None:
    """What the backend added to a run's p50 over its upstream's own, in the same pass: None
    unless both runs kept their load, got every answer whole, and gave the time
    (spec/decisions/0026)."""
    if alone is None or not (_sound(run["results"]) and _sound(alone["results"])):
        return None
    ours, theirs = run["results"][time]["p50"], alone["results"][time]["p50"]
    return None if ours is None or theirs is None else ours - theirs


def _awake(record: dict[str, Any]) -> bool:
    """Whether the machine stayed awake through the run. Runs before schema 5 don't say."""
    return bool(record.get("asleep_s", 0) < ASLEEP_S)


def _sound(results: dict[str, Any]) -> bool:
    """A run whose numbers describe whole answers at the load asked for."""
    return bool(results["rate_kept"] and results["complete"])


def _order(key: tuple[str | None, str, int]) -> tuple[int, int]:
    """The upstream alone first, then the backends in their order; each by its load."""
    backend, _, load = key
    return (BACKENDS.index(backend) + 1 if backend else 0, load)


def _table(upstream: str, name: str, records: Sequence[dict[str, Any]]) -> str:
    """One upstream's runs of one workload as a Markdown table, under its title."""
    groups: dict[tuple[str | None, str, int], list[dict[str, Any]]] = {}
    alone: dict[tuple[int, int], dict[str, Any]] = {}
    for record in records:
        if record.get("rate_from") == FROM_SEARCH:
            continue
        workload = record["workload"]
        load = workload.get("rate_per_s", workload.get("requests", 0))
        backend = record["backend"]["service"] if record["backend"] else None
        groups.setdefault((backend, _load_of(workload), load), []).append(record)
        if backend is None:
            alone[(record["pass"], load)] = record
    lines = [
        f"**{TITLES[upstream]}: `{name}`**",
        "",
        "| Target | Load | Runs | p50, ms | p99, ms | First token p50, ms "
        "| Added p50, ms | Added first token, ms | Requests | Not 200 | Kept the load "
        "| All answers whole |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for (backend, shown, load), runs in sorted(groups.items(), key=lambda group: _order(group[0])):
        results = [run["results"] for run in runs]
        requests = sum(result["requests"] for result in results)
        good = sum(result["statuses"].get("200", 0) for result in results)
        kept = sum(result["rate_kept"] for result in results)
        whole = sum(result["complete"] for result in results)
        added = {
            time: _spread(
                [_added(run, alone.get((run["pass"], load)), time) for run in runs], signed=True
            )
            if backend and alone
            else "n/a"
            for time in ("latency_ms", "first_byte_ms")
        }
        lines.append(
            f"| `{backend or upstream + ' alone'}` | {shown} | {len(runs)} "
            f"| {_spread([result['latency_ms']['p50'] for result in results])} "
            f"| {_spread([result['latency_ms']['p99'] for result in results])} "
            f"| {_spread([result['first_byte_ms']['p50'] for result in results])} "
            f"| {added['latency_ms']} | {added['first_byte_ms']} "
            f"| {requests} | {requests - good} | {kept} of {len(runs)} | {whole} of {len(runs)} |"
        )
    # The runs of a search: at a rate, with a due time, not at rates asked for.
    probed = {key: [run for run in runs if run.get("stream")] for key, runs in groups.items()}
    if any(probed.values()):
        lines += ["", "What the probe saw of each target's streams:", ""]
        lines += _streams(upstream, probed)
    used = {key: [use for run in runs if (use := _used(run))] for key, runs in groups.items()}
    if any(used.values()):
        lines += ["", "What each target used:", "", *_resources(upstream, used)]
    searched = [
        record
        for record in records
        if record.get("rate_from") in (FROM_WORKLOAD, FROM_SEARCH)
        and "due_ms" in record["workload"]
    ]
    if searched:
        lines += ["", "Each target's ceiling:", "", *_ceilings(searched)]
    return "\n".join(lines)


def _streams(
    upstream: str, groups: dict[tuple[str | None, str, int], list[dict[str, Any]]]
) -> list[str]:
    """The probe's numbers as a Markdown table: for each target and load, each over the passes
    as a median and a range (spec/decisions/0031)."""
    lines = [
        "| Target | Load | Runs | Gap p50, ms | Gap p99, ms | Gap p99.9, ms | Late p50, ms "
        "| Late p99, ms | Joined, % | Leave seen p50, ms | Leave seen p99, ms | Not stopped "
        "| Most tokens past the client's last |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for (backend, shown, _), runs in sorted(groups.items(), key=lambda group: _order(group[0])):
        if not runs:
            continue
        timed = [run["stream"]["timed"] for run in runs]
        leaves = [run["stream"]["leaves"] for run in runs if run["stream"]["leaves"]]
        joined = [None if t["joined"] is None else t["joined"] * 100 for t in timed]
        after = [leave["tokens_after"]["max"] for leave in leaves]
        known = [value for value in after if value is not None]
        lines.append(
            f"| `{backend or upstream + ' alone'}` | {shown} | {len(runs)} "
            f"| {_spread([t['gap_ms']['p50'] for t in timed])} "
            f"| {_spread([t['gap_ms']['p99'] for t in timed])} "
            f"| {_spread([t['gap_ms']['p99.9'] for t in timed])} "
            f"| {_spread([t['lateness_ms']['p50'] for t in timed])} "
            f"| {_spread([t['lateness_ms']['p99'] for t in timed])} "
            f"| {_spread(joined)} "
            f"| {_spread([leave['stop_ms']['p50'] for leave in leaves]) if leaves else 'n/a'} "
            f"| {_spread([leave['stop_ms']['p99'] for leave in leaves]) if leaves else 'n/a'} "
            f"| {sum(leave['not_stopped'] for leave in leaves) if leaves else 'n/a'} "
            f"| {max(known) if known else 'n/a'} |"
        )
    return lines


def _resources(
    upstream: str, groups: dict[tuple[str | None, str, int], list[dict[str, Any]]]
) -> list[str]:
    """Each target's CPU and memory at each load as a Markdown table, each over the passes as a
    median and a range (spec/decisions/0034)."""
    lines = [
        "| Target | Load | Runs | CPUs used | CPU a request, ms | Held back, % of periods "
        "| Memory, median, MiB | Memory, highest, MiB | Of it, the process's own "
        "| Sockets' buffers |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for (backend, shown, _), runs in sorted(groups.items(), key=lambda group: _order(group[0])):
        if not runs:
            continue
        cpu = [run["cpu"] for run in runs]
        memory = [run["memory_bytes"] for run in runs]
        lines.append(
            f"| `{backend or upstream + ' alone'}` | {shown} | {len(runs)} "
            f"| {_spread([c['cpus'] for c in cpu], places=2)} "
            f"| {_spread([c['ms_per_request'] for c in cpu], places=3)} "
            f"| {_spread([_held_back(c) for c in cpu])} "
            f"| {_spread([m['median'] / MIB for m in memory])} "
            f"| {_spread([m['max'] / MIB for m in memory])} "
            f"| {_spread([m['max_by_kind']['anon'] / MIB for m in memory])} "
            f"| {_spread([m['max_by_kind']['sock'] / MIB for m in memory])} |"
        )
    return lines


def _ceilings(records: Sequence[dict[str, Any]]) -> list[str]:
    """The ceilings these runs found, as a Markdown table: for each target, the ceiling over the
    passes, as a median and a range; the answers due open at it; its p50 and p99 there; and how
    many runs it took (spec/decisions/0028)."""
    tried: dict[str | None, dict[int, dict[int, dict[str, Any]]]] = {}
    for record in records:
        backend = record["backend"]["service"] if record["backend"] else None
        by_pass = tried.setdefault(backend, {}).setdefault(record["pass"], {})
        by_pass[record["workload"]["rate_per_s"]] = record
    lines = [
        "| Target | Ceiling, requests a second | Answers open at it | p50 there, ms "
        "| p99 there, ms | Runs |",
        "|---|---|---|---|---|---|",
    ]
    for backend in sorted(tried, key=lambda name: BACKENDS.index(name) + 1 if name else 0):
        passes = tried[backend]
        found: list[Ceiling] = []
        there: list[dict[str, Any]] = []
        for runs in passes.values():
            due_ms = next(iter(runs.values()))["workload"]["due_ms"]
            kept = {rate: served(run["results"], due_ms) for rate, run in runs.items()}
            found.append(ceiling(kept))
            if found[-1].kind != "below":
                there.append(runs[found[-1].rate]["results"])
        rates = [point.rate for point in found if point.kind != "below"]
        due_s = next(iter(next(iter(passes.values())).values()))["workload"]["due_ms"] / 1000
        lines.append(
            f"| `{backend or 'the upstream alone'}` | {_rates(found)} "
            f"| {_whole([rate * due_s for rate in rates])} "
            f"| {_spread([result['latency_ms']['p50'] for result in there])} "
            f"| {_spread([result['latency_ms']['p99'] for result in there])} "
            f"| {sum(len(runs) for runs in passes.values())} |"
        )
    return lines


def _rates(found: Sequence[Ceiling]) -> str:
    """Ceilings over the passes: their median and range when each was found; otherwise each
    pass's, in turn."""
    if all(point.kind == "found" for point in found):
        return _whole([point.rate for point in found])
    return ", ".join(str(point) for point in found)


def _whole(values: Sequence[float]) -> str:
    """Counts over the passes, as whole numbers: their median, and their range."""
    if not values:
        return "none"
    shown = [round(value) for value in (statistics.median(values), min(values), max(values))]
    middle, low, high = shown
    return f"{middle}" if len(values) == 1 else f"{middle} ({low} to {high})"


def _place(group: tuple[str, str]) -> tuple[int, int, str]:
    """Each upstream's tables in turn, each workload's in the order the runner sends them."""
    upstream, workload = group
    known = workload in ORDER
    return (UPSTREAMS.index(upstream), ORDER.index(workload) if known else len(ORDER), workload)


def table(paths: Sequence[Path]) -> str:
    """These runs as Markdown tables, one for each upstream and workload. Each row is a target at
    a load: its latency's p50 and p99 and its first token's p50 over the passes, as a median and a
    range; what the backend added over its upstream alone; the errors; the runs that kept their
    load; and those whose every answer was whole."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for path in paths:
        record = json.loads(path.read_text(encoding="utf-8"))
        if not _awake(record):
            continue
        group = (record["upstream"]["name"], record["workload"]["name"])
        groups.setdefault(group, []).append(record)
    return "\n\n".join(
        _table(upstream, workload, groups[(upstream, workload)])
        for upstream, workload in sorted(groups, key=_place)
    )


def once(
    runner: Runner,
    campaign: Campaign,
    target: Target,
    load: Load,
    run_pass: int,
    rate_from: str,
    out: Callable[[str], object],
) -> list[Path]:
    """One run of the full run `campaign`: the one it has saved, or a new one. Made again while
    the machine sleeps through it, `TRIES` times at most, so there may be more than one."""
    rate = load.rate if isinstance(load, Workload) else None
    paths = list(campaign.saved.get((run_pass, target.name, load.name, rate), ()))
    while not paths or (
        len(paths) < TRIES and not _awake(json.loads(paths[-1].read_text(encoding="utf-8")))
    ):
        paths.append(runner.run(target, load, run_pass, rate_from, campaign))
        out(f"pass {run_pass}, {summary(paths[-1])}")
    return paths


def measure(
    runner: Runner,
    campaign: Campaign,
    target: Target,
    workload: Workload,
    run_pass: int,
    out: Callable[[str], object],
) -> list[Path]:
    """`workload` against `target` at each rate `campaign` names, lowest first. When it names
    none, at the workload's own, then at each rate the ceiling's search chooses, until it finds the
    ceiling (spec/decisions/0028)."""
    rates = campaign.options["rate"]
    paths: list[Path] = []
    tried: dict[int, bool] = {}

    def at(rate: int, rate_from: str) -> None:
        paths.extend(once(runner, campaign, target, workload.at(rate), run_pass, rate_from, out))
        record = json.loads(paths[-1].read_text(encoding="utf-8"))
        tried[rate] = served(record["results"], workload.due_ms)

    for each in sorted(rates or workload.rates):
        at(each, FROM_OPTION if rates else FROM_WORKLOAD)
    if rates:
        return paths
    while (chosen := next_rate(tried)) is not None:
        at(chosen, FROM_SEARCH)
    found = ceiling(tried)
    out(f"pass {run_pass}, {target.name}, {workload.name}: ceiling {found} requests a second")
    return paths


def main(
    arguments: Sequence[str] | None = None,
    runner: Runner | None = None,
    out: Callable[[str], object] = print,
) -> int:
    parser = argparse.ArgumentParser(prog="runner", description=__doc__.splitlines()[0])
    parser.add_argument(
        "--upstream",
        action="append",
        choices=UPSTREAMS,
        help=f"an upstream to run from; may be given more than once (default: {DEFAULT_UPSTREAMS})",
    )
    parser.add_argument(
        "--workload",
        action="append",
        choices=list(WORKLOAD_NAMES),
        help="a workload to send from the fakes; may be given more than once (default: every "
        f"one: {', '.join(WORKLOAD_NAMES)}). Through llama.cpp, {LLAMA_20.name} alone",
    )
    parser.add_argument(
        "--backend",
        action="append",
        choices=BACKENDS,
        help="a backend to run against; may be given more than once (default: every backend)",
    )
    parser.add_argument(
        "--rate",
        action="append",
        type=int,
        help="a rate, in requests a second, instead of each workload's own and its ceiling's "
        "search; may be given more than once",
    )
    parser.add_argument(
        "--passes",
        type=int,
        help=f"how many times to run every backend at every rate (default: {PASSES})",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="go on with the last full run from where it stopped, with the options it was asked "
        "with. It takes no other option",
    )
    asked = vars(parser.parse_args(arguments))
    resume = asked.pop("resume")
    if resume and any(value is not None for value in asked.values()):
        parser.error("--resume takes no other option: it uses those of the run it resumes")
    runner = runner or Runner(Compose(), machine=os.environ.get(MACHINE_SETTING) or None)
    if resume:
        try:
            campaign = last(runner.runs_dir, SCHEMA, runner.conditions)
        except ResumeError as error:
            out(str(error))
            return 1
        out(f"resuming {campaign.id}: {sum(map(len, campaign.saved.values()))} runs saved so far")
    else:
        # What was asked, spelled out, so a later default can't change a run that's resumed.
        chosen = {
            "upstream": list(dict.fromkeys(asked["upstream"] or DEFAULT_UPSTREAMS)),
            "workload": list(dict.fromkeys(asked["workload"] or WORKLOAD_NAMES)),
            "backend": list(dict.fromkeys(asked["backend"] or BACKENDS)),
            "rate": asked["rate"],
            "passes": PASSES if asked["passes"] is None else asked["passes"],
        }
        campaign = Campaign(f"{runner.now():%Y%m%dT%H%M%SZ}", chosen)
    options = campaign.options
    workloads = [WORKLOAD_NAMES[name] for name in options["workload"]]
    paths: list[Path] = []
    code = 0
    try:
        for run_pass in range(1, options["passes"] + 1):
            for upstream in options["upstream"]:
                targets = [Target(backend, upstream) for backend in options["backend"]]
                if upstream != IN_PROCESS:
                    # The upstream alone, which the backends' added time is worked out against.
                    targets.append(Target(None, upstream))
                # The order rotates, so no target always runs first.
                turn = (run_pass - 1) % len(targets)
                order = targets[turn:] + targets[:turn]
                if upstream == LLAMA_CPP:
                    for target in order:
                        paths += once(
                            runner, campaign, target, LLAMA_20, run_pass, FROM_WORKLOAD, out
                        )
                    continue
                for workload in workloads:
                    for target in order:
                        paths += measure(runner, campaign, target, workload, run_pass, out)
    except KeyboardInterrupt:
        out("stopped: `docker compose run --rm runner --resume` goes on from here")
        # What a shell gives for Ctrl-C.
        code = 130
    finally:
        runner.restore()
        if paths:
            out("")
            out(table(paths))
    return code


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
