"""The runner, with stand-ins for Docker and oha (spec/decisions/0018, spec/decisions/0026,
spec/decisions/0028)."""

import http.server
import json
import subprocess
import sys
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from bench import oha, resources
from bench import probe as stream_probe
from bench.backends import NO_HEALTHCHECKS
from bench.ceiling import served
from bench.compose import LIMITS_FORMAT, Compose
from bench.runner import (
    LoadError,
    Runner,
    Target,
    _load,
    _network,
    _size,
    main,
    save,
    summary,
    table,
)
from bench.workload import LLAMA_20, STREAM_20, WHOLE_20
from tests.test_oha import OUTPUT

INFO = {
    "ServerVersion": "29.5.2",
    "OperatingSystem": "Ubuntu 24.04.4 LTS",
    "KernelVersion": "6.8.0",
    "Architecture": "aarch64",
    "NCPU": 4,
    "MemTotal": 5_000_000_000,
    "Name": "left out",
}

# Docker's account of each kind of container's limits, cut down.
BACKEND = {
    "NanoCpus": 1_000_000_000,
    "Memory": 536870912,
    "CpusetCpus": "2,3",
    "Ulimits": [{"Name": "nofile", "Hard": 65536, "Soft": 65536}],
}
HELPER = {"NanoCpus": 0, "Memory": 0, "CpusetCpus": "0,1", "Ulimits": None}
# The settings a Go backend's runtime reads, as Compose gives them, cut down.
GO_ENV = ["PATH=/usr/bin", "GOMEMLIMIT=460MiB"]
# How the load generator's connections take their ports, as the runner's service sets it.
NETWORK = {"tcp_tw_reuse": 1, "local_ports": [1024, 65535]}
BACKEND_LIMITS = {
    "cpus": 1.0,
    "memory_bytes": 536870912,
    "cpuset": "2,3",
    "open_files": {"soft": 65536, "hard": 65536},
    "go_memory_limit": "460MiB",
}


MS = 1_000_000
# The fake server's log in a run through it: the probe's stream probe-1 seen 0.4 ms after it left,
# with one more token made, and a line of oha's, with no label.
FAKE_SERVER_LOG = (
    'fake-server-1  | {"msg":"listening"}\n'
    'fake-server-1  | {"msg":"closed early","label":"probe-1","tokens_sent":4,'
    '"monotonic_ns":1070400000}\n'
    'fake-server-1  | {"msg":"closed early","label":"","tokens_sent":9,"monotonic_ns":1}\n'
)


def probed(label: str, sent_ms: float, *at_ms: float) -> stream_probe.Stream:
    """A whole stream the probe timed: its tokens, each in a read of its own, and its end."""
    tokens = tuple((round(at * MS), read) for read, at in enumerate(at_ms, 1))
    return stream_probe.Stream(label, False, round(sent_ms * MS), 200, tokens, tokens[-1][0])


class Sampler:
    """Stands in for the probe: records each call, and answers with two whole streams, and a
    third, probe-1, that left at 1,070 ms when asked to leave."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any], bool, float, bool]] = []

    def __call__(
        self, url: str, body: dict[str, Any], *, upstream: bool, seconds: float, leave: bool
    ) -> list[stream_probe.Stream]:
        self.calls.append((url, body, upstream, seconds, leave))
        streams = [probed("probe-0", 0, 51, 61, 71), probed("probe-2", 200, 252, 262, 272)]
        if leave:
            tokens = ((1050 * MS, 1), (1060 * MS, 2), (1070 * MS, 3))
            left = stream_probe.Stream("probe-1", True, 1000 * MS, 200, tokens, left=1070 * MS)
            streams.append(left)
        return streams


# The target's first reading and its last: 27.018 s of CPU between them, held back in 30 of 300
# periods, and 80 MiB at the most.
FIRST = resources.Reading(50 << 20, 40 << 20, 6 << 20, 1 << 20, 0, 0, 0, 10, 0, 0)
LAST = resources.Reading(
    80 << 20,
    60 << 20,
    6 << 20,
    9 << 20,
    27_018 * MS,
    20_000 * MS,
    7_018 * MS,
    310,
    30,
    900 * MS,
    30,
)


@contextmanager
def watching(containers: Mapping[str, str]) -> Iterator[resources.Watched]:
    """Stands in for the watch: every container it's given has the same two readings, 30 s
    apart, on a machine half busy."""
    readings = {name: [FIRST, LAST] for name in containers}
    ticks = ((0,) * 10, (100, 0, 0, 100, 0, 0, 0, 0, 0, 0))
    yield resources.Watched(readings, ticks)


class Docker:
    """Answers each Docker command the runner makes, and records them with their settings."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, str]]] = []
        # The services whose containers the kernel kills during the load, for their memory.
        self.killed: tuple[str, ...] = ()

    def __call__(
        self, command: Sequence[str], environment: Mapping[str, str]
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append((list(command), dict(environment)))
        out = ""
        if "inspect" in command and "{{json .State}}" in command:
            killed = command[-1].startswith(self.killed)
            out = json.dumps(
                {"Running": False, "ExitCode": 137, "OOMKilled": True}
                if killed
                else {"Running": True, "ExitCode": 0, "OOMKilled": False}
            )
        elif "inspect" in command:
            # The backends on their cores, with their limits; the helpers on theirs, without.
            helper = command[-1].startswith(("fake-server", "llama-cpp"))
            go = command[-1].startswith("go-")
            out = json.dumps(
                {"HostConfig": HELPER if helper else BACKEND, "Env": GO_ENV if go else None}
            )
        elif "--quiet" in command:
            out = f"{command[-1]}-f198ed0e450c\n"
        elif "images" in command:
            out = json.dumps([{"ID": "sha256:0b89"}])
        elif "info" in command:
            out = json.dumps(INFO)
        elif "version" in command:
            out = "5.1.4\n"
        elif "logs" in command:
            out = FAKE_SERVER_LOG
        return subprocess.CompletedProcess(command, 0, out, "")

    def did(self, verb: str) -> list[list[str]]:
        """The arguments after `verb`, for each command with it."""
        return [call[call.index(verb) + 1 :] for call, _ in self.calls if verb in call]


class Oha:
    """Answers each oha command with the same output, and records them."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], int]] = []

    def __call__(self, command: Sequence[str], timeout_s: int) -> str:
        self.calls.append((list(command), timeout_s))
        return "oha 1.16.0\n" if "--version" in command else json.dumps(OUTPUT)


class Capacity(Oha):
    """oha against a target that serves every rate up to `limit` requests a second, its median
    stream 1.3 ms late, and falls behind above it, 660 ms late: every answer whole, either way."""

    def __init__(self, limit: int) -> None:
        super().__init__()
        self.limit = limit

    def __call__(self, command: Sequence[str], timeout_s: int) -> str:
        self.calls.append((list(command), timeout_s))
        if "--version" in command:
            return "oha 1.16.0\n"
        sent = int(command[command.index("-q") + 1])
        requests = sent * STREAM_20.duration_s
        # The target's whole load: oha's, and the probe's beside it in a streamed run.
        rate = sent + (stream_probe.RATE if command[-1].endswith("/stream") else 0)
        return json.dumps(
            OUTPUT
            | {
                "summary": OUTPUT["summary"] | {"totalData": requests * 865},
                "latencyPercentiles": OUTPUT["latencyPercentiles"]
                | {"p50": 0.2413 if rate <= self.limit else 0.9},
                "statusCodeDistribution": {"200": requests},
                "errorDistribution": {},
            }
        )


@pytest.fixture
def docker() -> Docker:
    return Docker()


@pytest.fixture
def load() -> Oha:
    return Oha()


@pytest.fixture
def sampler() -> Sampler:
    return Sampler()


@pytest.fixture
def runner(docker: Docker, load: Oha, sampler: Sampler, tmp_path: Path) -> Runner:
    return Runner(
        compose=Compose(Path("/repo"), run=docker, environment={}),
        runs_dir=tmp_path,
        machine="A test machine",
        load=load,
        size=lambda to, load: 865,
        now=lambda: datetime(2026, 11, 9, 21, 30, 5, tzinfo=UTC),
        probe=lambda: [1.0, 2.0, 3.0],
        repository=lambda: {"commit": "0ed94a9", "dirty": False},
        cores=lambda: [0, 1],
        network=lambda: NETWORK,
        clocks=lambda: (1000.0, 50.0),
        streams=sampler,
        watch=watching,
    )


GIN = Target("go-gin", "fake")
GIN_VIA_SERVER = Target("go-gin", "fake-server")
SERVER_ALONE = Target(None, "fake-server")
GIN_VIA_LLAMA = Target("go-gin", "llama-cpp")
LLAMA_ALONE = Target(None, "llama-cpp")


def ups(docker: Docker) -> list[tuple[str, bool, dict[str, str]]]:
    """Each service started: its name, whether in a new container, and its settings."""
    return [
        (call[-1], "--force-recreate" in call, env) for call, env in docker.calls if "up" in call
    ]


def test_a_run_measures_one_backend_alone_with_the_workloads_settings(
    runner: Runner, docker: Docker
) -> None:
    runner.run(GIN, STREAM_20)

    assert docker.did("stop") == [["python-fastapi", "go-nethttp"]]
    assert ups(docker) == [("go-gin", True, STREAM_20.settings.environment() | NO_HEALTHCHECKS)]


def test_through_the_fake_server_both_start_anew_with_the_same_settings(
    runner: Runner, docker: Docker
) -> None:
    runner.run(GIN_VIA_SERVER, STREAM_20)

    fake = STREAM_20.settings.environment() | NO_HEALTHCHECKS
    assert ups(docker) == [
        ("fake-server", True, fake),
        (
            "go-gin",
            True,
            fake
            | {"LLM_PROVIDER": "openai-compatible", "LLM_BASE_URL": "http://fake-server:8080/v1"},
        ),
    ]


def test_the_upstream_alone_gets_the_load_a_backend_would_send_it(
    runner: Runner, docker: Docker, load: Oha
) -> None:
    path = runner.run(SERVER_ALONE, STREAM_20.at(500), 2)

    assert docker.did("stop") == [["python-fastapi", "go-nethttp", "go-gin"]]
    assert ups(docker) == [
        ("fake-server", True, STREAM_20.settings.environment() | NO_HEALTHCHECKS)
    ]
    alone = STREAM_20.at(500).alone()
    assert load.calls[1] == (
        oha.command(alone.at(490), "http://fake-server:8080/v1/chat/completions"),
        90,
    )
    record = json.loads(path.read_text())
    assert path.name == "20261109T213005Z-fake-server-alone-stream-20-500rps.json"
    assert (record["target"], record["backend"]) == ("fake-server-alone", None)
    assert record["upstream"] == {
        "name": "fake-server",
        "image": "sha256:0b89",
        "limits": {
            "cpus": 0,
            "memory_bytes": 0,
            "cpuset": "0,1",
            "open_files": None,
            "go_memory_limit": None,
        },
        "stopped": None,
    }
    assert record["workload"] == alone.described()


def test_llama_cpp_keeps_running_and_takes_one_request_at_a_time(
    runner: Runner, docker: Docker, load: Oha
) -> None:
    path = runner.run(GIN_VIA_LLAMA, LLAMA_20)

    assert ups(docker) == [
        ("llama-cpp", False, {}),
        (
            "go-gin",
            True,
            {"LLM_PROVIDER": "openai-compatible", "LLM_BASE_URL": "http://llama-cpp:8080/v1"}
            | NO_HEALTHCHECKS,
        ),
    ]
    url = "http://go-gin:8000/api/chat/stream"
    assert load.calls[:2] == [
        (oha.command(LLAMA_20, url, warmup=True), 3 * 30 + 60),
        (oha.command(LLAMA_20, url), 30 * 30 + 60),
    ]
    record = json.loads(path.read_text())
    assert path.name == "20261109T213005Z-go-gin-llama-cpp-llama-20-30x1.json"
    assert record["upstream"]["name"] == "llama-cpp"
    assert record["results"]["requests_due"] == 30
    # A real model's answers vary in size, so none is taken as the measure.
    assert record["results"]["answer_bytes"] is None


def test_llama_cpp_alone_gets_the_same_request_straight(runner: Runner, load: Oha) -> None:
    runner.run(LLAMA_ALONE, LLAMA_20)

    assert load.calls[1][0] == oha.command(
        LLAMA_20.alone(), "http://llama-cpp:8080/v1/chat/completions"
    )


def test_a_run_warms_up_then_measures(runner: Runner, load: Oha) -> None:
    runner.run(GIN, STREAM_20)

    url = "http://go-gin:8000/api/chat/stream"
    assert load.calls[:2] == [
        (oha.command(STREAM_20, url, warmup=True), 65),
        # The probe sends 10 a second of the rate, beside oha.
        (oha.command(STREAM_20.at(90), url), 90),
    ]


def test_a_runs_file_says_what_ran_where_and_what_was_measured(runner: Runner) -> None:
    path = runner.run(GIN, STREAM_20, 2)

    record: dict[str, Any] = json.loads(path.read_text())
    assert path.name == "20261109T213005Z-go-gin-fake-stream-20-100rps.json"
    assert record.pop("oha") == OUTPUT
    assert record == {
        "schema": 9,
        "id": "20261109T213005Z-go-gin-fake-stream-20-100rps",
        "started_at": "2026-11-09T21:30:05Z",
        "pass": 2,
        "rate_from": "workload",
        "asleep_s": 0.0,
        "target": "go-gin-fake",
        "backend": {
            "service": "go-gin",
            "image": "sha256:0b89",
            "limits": BACKEND_LIMITS,
            "stopped": None,
        },
        "upstream": {"name": "fake", "image": None, "limits": None, "stopped": None},
        "workload": STREAM_20.described(),
        "load_generator": {
            "name": "oha",
            "version": "1.16.0",
            "command": oha.command(STREAM_20.at(90), "http://go-gin:8000/api/chat/stream"),
            "cores": [0, 1],
            "network": NETWORK,
        },
        "repository": {"commit": "0ed94a9", "dirty": False},
        "machine": {
            "description": "A test machine",
            "docker": {
                "version": "29.5.2",
                "os": "Ubuntu 24.04.4 LTS",
                "kernel": "6.8.0",
                "architecture": "aarch64",
                "cpus": 4,
                "memory_bytes": 5_000_000_000,
            },
            "compose": "5.1.4",
            "timers": {"sleeps": 200, "gap_ms": 10, "median_late_ms": 2.0, "p99_late_ms": 3.0},
        },
        "warmup": {"requests": 3000},
        "results": oha.parse(json.dumps(OUTPUT)).described(STREAM_20.at(90), 865),
        "stream": stream_probe.summary(
            Sampler()(URL, {}, upstream=False, seconds=30, leave=False),
            first_token_ms=50,
            token_gap_ms=10,
            seen=None,
        ),
        "resources": {
            # oha got 2,994 answers of any status, and the probe two.
            "backend": resources.described([FIRST, LAST], 2996),
            "upstream": None,
            "machine": {"busy": 0.5, "steal": 0.0},
        },
    }


URL = "http://go-gin:8000/api/chat/stream"
TENS = {"p50": 10.0, "p90": 10.0, "p99": 10.0, "p99.9": 10.0, "max": 10.0}


def test_a_streamed_run_has_the_probe_send_its_share_beside_oha(
    runner: Runner, load: Oha, sampler: Sampler
) -> None:
    path = runner.run(GIN, STREAM_20)

    assert load.calls[1] == (oha.command(STREAM_20.at(90), URL), 90)
    assert sampler.calls == [(URL, STREAM_20.body, False, 30, False)]
    record = json.loads(path.read_text())
    assert record["workload"]["rate_per_s"] == 100
    assert record["results"]["requests_due"] == 2700
    assert (record["stream"]["streams"], record["stream"]["failed"]) == (2, 0)
    assert record["stream"]["timed"]["gap_ms"] == TENS
    assert (record["stream"]["leave_after"], record["stream"]["leaves"]) == (None, None)


def test_through_the_fake_server_some_streams_leave_and_its_log_times_them(
    runner: Runner, sampler: Sampler, docker: Docker
) -> None:
    path = runner.run(GIN_VIA_SERVER, STREAM_20)

    assert sampler.calls == [(URL, STREAM_20.body, False, 30, True)]
    assert docker.did("logs") == [["--no-color", "--since", "2026-11-09T21:30:05Z", "fake-server"]]
    leaves = json.loads(path.read_text())["stream"]["leaves"]
    assert leaves == {
        "left": 1,
        "seen": 1,
        "not_stopped": 0,
        "stop_ms": {"p50": 0.4, "p90": 0.4, "p99": 0.4, "p99.9": 0.4, "max": 0.4},
        "tokens_after": {"max": 1},
    }


def test_the_fake_server_alone_gets_the_probes_streams_as_a_backend_would_send_them(
    runner: Runner, load: Oha, sampler: Sampler
) -> None:
    path = runner.run(SERVER_ALONE, STREAM_20)

    alone = STREAM_20.alone()
    url = "http://fake-server:8080/v1/chat/completions"
    assert load.calls[1] == (oha.command(alone.at(90), url), 90)
    assert sampler.calls == [(url, alone.body, True, 30, True)]
    assert json.loads(path.read_text())["stream"]["leaves"]["seen"] == 1


@pytest.mark.parametrize(
    ("target", "load_sent"),
    [(GIN, WHOLE_20), (GIN, STREAM_20.at(19)), (GIN_VIA_LLAMA, LLAMA_20)],
    ids=["a whole answer", "a rate too low to share", "one request at a time"],
)
def test_the_probe_rides_only_on_streams_at_a_rate_it_can_share(
    runner: Runner, load: Oha, sampler: Sampler, target: Target, load_sent: Any
) -> None:
    path = runner.run(target, load_sent)

    assert sampler.calls == []
    assert load.calls[1][0] == oha.command(load_sent, target.url(load_sent.path))
    assert json.loads(path.read_text())["stream"] is None


def test_a_run_is_written_once(tmp_path: Path) -> None:
    save({"id": "a-run", "results": 1}, tmp_path)

    with pytest.raises(FileExistsError):
        save({"id": "a-run", "results": 2}, tmp_path)

    assert json.loads((tmp_path / "a-run.json").read_text()) == {"id": "a-run", "results": 1}


def test_the_summary_is_one_line_on_the_run(runner: Runner) -> None:
    line = summary(runner.run(GIN, STREAM_20))

    assert line == (
        "go-gin-fake, stream-20 at 100/s: 3000 requests of 2700 due, NOT EVERY ANSWER WAS WHOLE; "
        "statuses {'200': 2990, '503': 4}, "
        "errors {'connection closed before message completed': 6}; "
        "latency p50 241.343 ms, p95 243.347, p99 253.711; first byte p50 0.726; "
        "the probe's 2 whole streams of 2: gaps p50 10.0 ms, p99 10.0, joined 0.0; "
        "used 0.901 CPUs, 9.018 ms a request, held back in 10.0% of periods, and up to 80.0 MiB; "
        "saved as runs/20261109T213005Z-go-gin-fake-stream-20-100rps.json"
    )


def test_the_summary_says_how_soon_the_fake_server_saw_the_probes_leaves(runner: Runner) -> None:
    line = summary(runner.run(GIN_VIA_SERVER, STREAM_20))

    assert "joined 0.0; 1 of 1 leaves seen, after p50 0.4 ms, p99 0.4; used 0.901 CPUs" in line


def test_a_backend_killed_during_the_load_is_recorded_and_the_run_saved(
    runner: Runner, docker: Docker
) -> None:
    docker.killed = ("go-gin",)

    path = runner.run(GIN_VIA_SERVER, STREAM_20.at(1000))

    record = json.loads(path.read_text())
    assert record["backend"]["limits"] == BACKEND_LIMITS
    assert record["backend"]["stopped"] == {"exit_code": 137, "out_of_memory": True}
    assert record["upstream"]["stopped"] is None
    # Its limits were read while it ran, before it was asked whether it had stopped.
    inspected = [call[3] for call, _ in docker.calls if call[1] == "inspect"]
    assert inspected == [LIMITS_FORMAT] * 2 + ["{{json .State}}"] * 2
    assert ", THE BACKEND STOPPED (exit 137, out of memory);" in summary(path)


def unresolved(command: Sequence[str], timeout_s: int) -> str:
    """oha whose target's name no longer resolves, as when its container has stopped."""
    if "--version" in command:
        return "oha 1.16.0\n"
    raise LoadError(command, "Error: DNS error: no records found for go-gin.\n")


def test_a_load_that_fails_once_its_backend_stopped_is_saved_as_not_served(
    runner: Runner, docker: Docker
) -> None:
    docker.killed = ("go-gin",)

    path = Runner(**{**vars(runner), "load": unresolved}).run(GIN_VIA_SERVER, STREAM_20.at(8000))

    record = json.loads(path.read_text())
    assert record["oha"] == {"failed": "Error: DNS error: no records found for go-gin."}
    assert record["warmup"] == {"requests": 0}
    assert record["results"]["requests"] == 0
    assert not served(record["results"], STREAM_20.due_ms)
    line = summary(path)
    assert (
        "THE BACKEND STOPPED (exit 137, out of memory), "
        "OHA FAILED (Error: DNS error: no records found for go-gin.); statuses {}, errors {}; "
        "latency p50 None ms, p95 None, p99 None; first byte p50 None; "
    ) in line
    assert line.endswith("saved as runs/20261109T213005Z-go-gin-fake-server-stream-20-8000rps.json")


def test_a_load_that_fails_with_everything_running_ends_the_runner(
    runner: Runner, tmp_path: Path
) -> None:
    with pytest.raises(LoadError, match="no records found"):
        Runner(**{**vars(runner), "load": unresolved}).run(GIN, STREAM_20)

    assert list(tmp_path.iterdir()) == []


def asleep_once(runner: Runner) -> Runner:
    """The runner on clocks that part by 65 s during its first run, as when the machine sleeps,
    and stay together after."""
    readings = iter([(1000.0, 50.0), (1100.0, 85.0)])
    return Runner(**{**vars(runner), "clocks": lambda: next(readings, (2000.0, 950.0))})


def test_a_run_the_machine_slept_through_says_so(runner: Runner) -> None:
    path = asleep_once(runner).run(GIN, STREAM_20)

    assert json.loads(path.read_text())["asleep_s"] == 65.0
    assert ", THE MACHINE SLEPT FOR 65.0 s;" in summary(path)


def test_a_run_the_machine_slept_through_is_made_again_and_left_out_of_the_tables(
    runner: Runner, tmp_path: Path
) -> None:
    lines: list[str] = []
    arguments = ["--upstream", "fake", "--backend", "go-gin", "--workload", "stream-20"]

    main([*arguments, "--rate", "100", "--passes", "1"], asleep_once(ticking(runner)), lines.append)

    assert ran(lines) == 2 * ["pass 1, go-gin-fake, stream-20 at 100/s"]
    assert "THE MACHINE SLEPT FOR 65.0 s" in lines[0]
    assert len(list(tmp_path.iterdir())) == 2
    assert lines[-1].splitlines()[4:5] == [
        "| `go-gin` | 100/s | 1 | 241.3 | 253.7 | 0.7 | n/a | n/a | 3000 | 10 | 1 of 1 | 0 of 1 |"
    ]


def test_a_run_is_made_at_most_three_times_while_the_machine_sleeps(
    runner: Runner, tmp_path: Path
) -> None:
    asleep = Runner(**{**vars(ticking(runner)), "clocks": iter_clocks_always_apart()})
    arguments = ["--upstream", "fake", "--backend", "go-gin", "--workload", "stream-20"]

    main([*arguments, "--rate", "100", "--passes", "1"], asleep, lambda line: None)

    assert len(list(tmp_path.iterdir())) == 3


def iter_clocks_always_apart() -> Callable[[], tuple[float, float]]:
    """Clocks that part by 65 s during every run."""
    readings = iter((1000.0 * n + 100.0 * (n % 2), 50.0 * n) for n in range(100))
    return lambda: next(readings)


def test_the_summary_says_when_the_upstream_stopped(runner: Runner, docker: Docker) -> None:
    docker.killed = ("fake-server",)

    line = summary(runner.run(SERVER_ALONE, STREAM_20))

    assert ", THE UPSTREAM STOPPED (exit 137, out of memory);" in line


def test_the_summary_says_when_the_load_wasnt_kept(runner: Runner, tmp_path: Path) -> None:
    record = json.loads(runner.run(LLAMA_ALONE, LLAMA_20).read_text())
    record["id"] = "slow"
    record["results"] |= {"requests": 12, "rate_kept": False, "complete": True}

    line = summary(save(record, tmp_path))

    assert line.startswith(
        "llama-cpp-alone, llama-20 at 30, one at a time: 12 requests of 30 due, "
        "THE LOAD WASN'T KEPT;"
    )


def ticking(runner: Runner) -> Runner:
    """The runner on a clock that moves on a second at each reading, so no two runs share a name."""
    times = (datetime(2026, 11, 9, 21, 30 + n // 60, n % 60, tzinfo=UTC) for n in range(3600))
    return Runner(**{**vars(runner), "now": lambda: next(times)})


def ran(lines: list[str]) -> list[str]:
    """Each run a line reports: its pass, its target, its workload and its load."""
    runs = [line for line in lines if line.startswith("pass ") and ": ceiling " not in line]
    return [line.split(":")[0] for line in runs]


def ceilings(lines: list[str]) -> list[str]:
    """Each ceiling a line reports."""
    return [line for line in lines if ": ceiling " in line]


def test_main_runs_every_workload_to_every_backend_from_both_fakes_in_three_passes(
    runner: Runner, docker: Docker, tmp_path: Path
) -> None:
    lines: list[str] = []

    code = main([], ticking(runner), lines.append)

    assert code == 0
    # Three backends from the in-process fake; three and the fake server alone through it. Each
    # gets three workloads at five rates.
    assert len(list(tmp_path.iterdir())) == 3 * (3 + 4) * 3 * 5
    assert ran(lines)[:6] == [
        "pass 1, python-fastapi-fake, stream-20 at 100/s",
        "pass 1, python-fastapi-fake, stream-20 at 200/s",
        "pass 1, python-fastapi-fake, stream-20 at 500/s",
        "pass 1, python-fastapi-fake, stream-20 at 1000/s",
        "pass 1, python-fastapi-fake, stream-20 at 2000/s",
        "pass 1, go-nethttp-fake, stream-20 at 100/s",
    ]
    assert ran(lines)[15] == "pass 1, python-fastapi-fake, whole-20 at 100/s"
    assert ran(lines)[30:32] == [
        "pass 1, python-fastapi-fake, stream-long at 40/s",
        "pass 1, python-fastapi-fake, stream-long at 100/s",
    ]
    assert ran(lines)[45] == "pass 1, python-fastapi-fake-server, stream-20 at 100/s"
    assert ran(lines)[60] == "pass 1, fake-server-alone, stream-20 at 100/s"
    # The stand-in for oha fails requests at every rate, so each ceiling is below the lowest.
    assert len(ceilings(lines)) == 3 * (3 + 4) * 3
    assert ceilings(lines)[:2] == [
        "pass 1, python-fastapi-fake, stream-20: ceiling below 100 requests a second",
        "pass 1, go-nethttp-fake, stream-20: ceiling below 100 requests a second",
    ]
    assert ups(docker)[-4:] == [
        ("python-fastapi", False, {}),
        ("go-nethttp", False, {}),
        ("go-gin", False, {}),
        ("fake-server", False, {}),
    ]


def test_the_targets_order_rotates_from_one_pass_to_the_next(runner: Runner) -> None:
    lines: list[str] = []

    arguments = ["--rate", "100", "--upstream", "fake-server", "--workload", "stream-20"]

    main(arguments, ticking(runner), lines.append)

    assert [line.removesuffix(", stream-20 at 100/s") for line in ran(lines)] == [
        *("pass 1, python-fastapi-fake-server", "pass 1, go-nethttp-fake-server"),
        *("pass 1, go-gin-fake-server", "pass 1, fake-server-alone"),
        *("pass 2, go-nethttp-fake-server", "pass 2, go-gin-fake-server"),
        *("pass 2, fake-server-alone", "pass 2, python-fastapi-fake-server"),
        *("pass 3, go-gin-fake-server", "pass 3, fake-server-alone"),
        *("pass 3, python-fastapi-fake-server", "pass 3, go-nethttp-fake-server"),
    ]


def test_main_runs_only_what_is_named(runner: Runner, tmp_path: Path) -> None:
    arguments = ["--upstream", "fake", "--backend", "go-nethttp", "--workload", "whole-20"]
    arguments += ["--rate", "500", "--rate", "50", "--passes", "1", "--workload", "whole-20"]

    main(arguments, ticking(runner), lambda line: None)

    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "20261109T213000Z-go-nethttp-fake-whole-20-50rps.json",
        "20261109T213001Z-go-nethttp-fake-whole-20-500rps.json",
    ]


def against(runner: Runner, limit: int) -> Runner:
    """The runner on a ticking clock, against a target that serves up to `limit` a second."""
    return Runner(**{**vars(ticking(runner)), "load": Capacity(limit)})


PROBE_HEADER = [
    "What the probe saw of each target's streams:",
    "",
    "| Target | Load | Runs | Gap p50, ms | Gap p99, ms | Gap p99.9, ms | Late p50, ms "
    "| Late p99, ms | Joined, % | Leave seen p50, ms | Leave seen p99, ms | Not stopped "
    "| Most tokens past the client's last |",
    "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
]
USED_HEADER = [
    "What each target used:",
    "",
    "| Target | Load | Runs | CPUs used | CPU a request, ms | Held back, % of periods "
    "| Memory, median, MiB | Memory, highest, MiB | Of it, the process's own "
    "| Sockets' buffers |",
    "|---|---|---|---|---|---|---|---|---|---|",
]


def test_the_search_finds_each_ceiling_from_the_workloads_rates(
    runner: Runner, tmp_path: Path
) -> None:
    lines: list[str] = []
    arguments = ["--upstream", "fake", "--backend", "go-gin", "--workload", "stream-20"]

    main([*arguments, "--passes", "1"], against(runner, 1234), lines.append)

    assert [line.split(" at ")[1] for line in ran(lines)] == [
        *("100/s", "200/s", "500/s", "1000/s", "2000/s"),
        *("1500/s", "1250/s", "1125/s", "1187/s", "1218/s"),
    ]
    assert ceilings(lines) == ["pass 1, go-gin-fake, stream-20: ceiling 1218 requests a second"]
    records = [json.loads(path.read_text()) for path in sorted(tmp_path.iterdir())]
    assert [record["rate_from"] for record in records] == 5 * ["workload"] + 5 * ["search"]
    # The search's runs stay out of the latency table, which keeps the workload's rates.
    rates = (100, 200, 500, 1000, 2000)
    assert lines[-1].splitlines()[4:] == [
        f"| `go-gin` | {rate}/s | 1 | {p50} | 253.7 | 0.7 | n/a | n/a | {(rate - 10) * 30} | 0 "
        "| 1 of 1 | 1 of 1 |"
        for rate, p50 in zip(rates, [241.3, 241.3, 241.3, 241.3, 900.0], strict=True)
    ] + [
        "",
        *PROBE_HEADER,
        *[
            f"| `go-gin` | {rate}/s | 1 | 10.0 | 10.0 | 10.0 | 1.0 | 2.0 | 0.0 | n/a | n/a | n/a "
            "| n/a |"
            for rate in rates
        ],
        "",
        *USED_HEADER,
        # The stand-in uses 27.018 s of CPU at any rate, over oha's requests and the probe's two.
        *[
            f"| `go-gin` | {rate}/s | 1 | 0.90 | {27018 / ((rate - 10) * 30 + 2):.3f} | 10.0 "
            "| 65.0 | 80.0 | 60.0 | 9.0 |"
            for rate in rates
        ],
        "",
        "Each target's ceiling:",
        "",
        "| Target | Ceiling, requests a second | Answers open at it | p50 there, ms "
        "| p99 there, ms | Runs |",
        "|---|---|---|---|---|---|",
        "| `go-gin` | 1218 | 292 | 241.3 | 253.7 | 10 |",
    ]


def test_the_search_stops_at_its_cap(runner: Runner) -> None:
    lines: list[str] = []
    arguments = ["--upstream", "fake", "--backend", "go-gin", "--workload", "stream-long"]

    main([*arguments, "--passes", "1"], against(runner, 10**6), lines.append)

    assert [line.split(" at ")[1] for line in ran(lines)][5:] == ["2000/s", "4000/s", "8000/s"]
    assert ceilings(lines) == [
        "pass 1, go-gin-fake, stream-long: ceiling 8000 or more requests a second"
    ]


def test_rates_asked_for_search_no_ceiling(runner: Runner, tmp_path: Path) -> None:
    lines: list[str] = []
    arguments = ["--upstream", "fake", "--backend", "go-gin", "--workload", "stream-20"]

    main([*arguments, "--rate", "500", "--passes", "1"], against(runner, 1234), lines.append)

    assert (ran(lines), ceilings(lines)) == (["pass 1, go-gin-fake, stream-20 at 500/s"], [])
    record = json.loads(next(tmp_path.iterdir()).read_text())
    assert record["rate_from"] == "--rate"
    assert "ceiling" not in lines[-1]


def test_llama_cpp_is_run_only_when_asked_and_one_at_a_time(runner: Runner) -> None:
    lines: list[str] = []

    main(
        ["--upstream", "llama-cpp", "--backend", "go-gin", "--passes", "1"],
        ticking(runner),
        lines.append,
    )

    assert ran(lines) == [
        "pass 1, go-gin-llama-cpp, llama-20 at 30, one at a time",
        "pass 1, llama-cpp-alone, llama-20 at 30, one at a time",
    ]


def test_main_ends_with_a_table_for_each_upstream_and_workload(runner: Runner) -> None:
    lines: list[str] = []
    arguments = ["--backend", "go-gin", "--rate", "100", "--passes", "2"]

    main([*arguments, "--workload", "stream-20"], ticking(runner), lines.append)

    header = (
        "| Target | Load | Runs | p50, ms | p99, ms | First token p50, ms "
        "| Added p50, ms | Added first token, ms | Requests | Not 200 | Kept the load "
        "| All answers whole |"
    )
    numbers = "| 100/s | 2 | 241.3 (241.3 to 241.3) | 253.7 (253.7 to 253.7) | 0.7 (0.7 to 0.7) "
    tens = "10.0 (10.0 to 10.0)"
    timed = f"{tens} | {tens} | {tens} | 1.0 (1.0 to 1.0) | 2.0 (2.0 to 2.0) | 0.0 (0.0 to 0.0) "
    left = "0.4 (0.4 to 0.4) | 0.4 (0.4 to 0.4) | 0 | 1 |"
    used, used_with_a_leave = (
        " | ".join(
            f"{value} ({value} to {value})"
            for value in ("0.90", each, "10.0", "65.0", "80.0", "60.0", "9.0")
        )
        + " |"
        # Over the 2,994 answers oha got and the probe's: two, or three through the fake server.
        for each in ("9.018", "9.015")
    )
    assert lines[-2] == ""
    assert lines[-1].splitlines() == [
        "**From each backend's in-process fake: `stream-20`**",
        "",
        header,
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
        f"| `go-gin` {numbers}| n/a | n/a | 6000 | 20 | 2 of 2 | 0 of 2 |",
        "",
        *PROBE_HEADER,
        f"| `go-gin` | 100/s | 2 | {timed}| n/a | n/a | n/a | n/a |",
        "",
        *USED_HEADER,
        f"| `go-gin` | 100/s | 2 | {used}",
        "",
        "**Through the fake server: `stream-20`**",
        "",
        header,
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
        f"| `fake-server alone` {numbers}| n/a | n/a | 6000 | 20 | 2 of 2 | 0 of 2 |",
        # The stand-in for oha reports failed requests, so no added time is worked out.
        f"| `go-gin` {numbers}| none | none | 6000 | 20 | 2 of 2 | 0 of 2 |",
        "",
        *PROBE_HEADER,
        f"| `fake-server alone` | 100/s | 2 | {timed}| {left}",
        f"| `go-gin` | 100/s | 2 | {timed}| {left}",
        "",
        *USED_HEADER,
        f"| `fake-server alone` | 100/s | 2 | {used_with_a_leave}",
        f"| `go-gin` | 100/s | 2 | {used_with_a_leave}",
    ]


def test_no_passes_run_nothing_and_print_no_table(runner: Runner, tmp_path: Path) -> None:
    lines: list[str] = []

    assert main(["--passes", "0"], runner, lines.append) == 0
    assert (lines, list(tmp_path.iterdir())) == ([], [])


def a_run(
    backend: str | None,
    rate: int,
    p50: float | None,
    p99: float | None,
    *,
    upstream: str = "fake",
    workload: str = "stream-20",
    run_pass: int = 1,
    first: float | None = 51.0,
    good: int = 3000,
    whole: bool = True,
) -> dict[str, Any]:
    """A run's record, cut to what the table reads."""
    return {
        "pass": run_pass,
        "backend": {"service": backend} if backend else None,
        "upstream": {"name": upstream},
        "workload": {"name": workload, "rate_per_s": rate},
        "results": {
            "requests": 3000,
            "statuses": {"200": good} if good else {},
            "rate_kept": good == 3000,
            "complete": good == 3000 and whole,
            "latency_ms": {"p50": p50, "p99": p99},
            "first_byte_ms": {"p50": first},
        },
    }


def saved(runs: Sequence[dict[str, Any]], tmp_path: Path) -> list[Path]:
    return [save({"id": str(number), **run}, tmp_path) for number, run in enumerate(runs)]


def test_the_table_gives_each_numbers_median_and_range_over_the_passes(tmp_path: Path) -> None:
    paths = saved(
        [
            a_run("go-gin", 500, 242.0, 250.0),
            a_run("python-fastapi", 500, 250.0, 300.0),
            a_run("python-fastapi", 100, 245.0, 260.0),
            a_run("python-fastapi", 500, 270.0, 900.0, good=2900),
            a_run("python-fastapi", 500, 260.0, 400.0),
            a_run("go-nethttp", 100, None, None, first=None, good=0),
        ],
        tmp_path,
    )

    assert table(paths).splitlines()[4:] == [
        "| `python-fastapi` | 100/s | 1 | 245.0 | 260.0 | 51.0 | n/a | n/a | 3000 | 0 | 1 of 1 "
        "| 1 of 1 |",
        "| `python-fastapi` | 500/s | 3 | 260.0 (250.0 to 270.0) | 400.0 (300.0 to 900.0) "
        "| 51.0 (51.0 to 51.0) | n/a | n/a | 9000 | 100 | 2 of 3 | 2 of 3 |",
        "| `go-nethttp` | 100/s | 1 | none | none | none | n/a | n/a | 3000 | 3000 | 0 of 1 "
        "| 0 of 1 |",
        "| `go-gin` | 500/s | 1 | 242.0 | 250.0 | 51.0 | n/a | n/a | 3000 | 0 | 1 of 1 | 1 of 1 |",
    ]


def test_the_added_time_is_the_backends_p50_less_the_upstreams_own_in_the_same_pass(
    tmp_path: Path,
) -> None:
    def via(
        backend: str | None, rate: int, p50: float, first: float, **more: Any
    ) -> dict[str, Any]:
        return a_run(backend, rate, p50, p50 + 10, upstream="fake-server", first=first, **more)

    paths = saved(
        [
            # Pass 1: the fake server alone ended at 241.0 ms, and the backend at 243.5.
            via(None, 100, 241.0, 51.0),
            via("go-gin", 100, 243.5, 52.0),
            # Pass 2: a slower machine moved both, and the difference less.
            via(None, 100, 251.0, 55.0, run_pass=2),
            via("go-gin", 100, 254.5, 56.5, run_pass=2),
            # A rate the backend didn't keep, one the upstream didn't, and one never run alone.
            via(None, 500, 241.0, 51.0),
            via("go-gin", 500, 900.0, 60.0, good=2000),
            via(None, 1000, 400.0, 90.0, good=2000),
            via("go-gin", 1000, 401.0, 91.0),
            via("go-gin", 2000, 300.0, 70.0),
            # Every request a 200, but some answers cut short: the numbers aren't whole streams'.
            via(None, 200, 241.0, 51.0),
            via("go-gin", 200, 1.9, 1.7, whole=False),
        ],
        tmp_path,
    )

    rows = [row.split(" | ")[6:8] for row in table(paths).splitlines()[4:]]

    assert rows == [
        ["n/a", "n/a"],  # The fake server alone, at 100
        ["n/a", "n/a"],  # at 200
        ["n/a", "n/a"],  # at 500
        ["n/a", "n/a"],  # at 1,000
        ["+3.0 (+2.5 to +3.5)", "+1.2 (+1.0 to +1.5)"],
        ["none", "none"],
        ["none", "none"],
        ["none", "none"],
        ["none", "none"],
    ]


def test_the_tables_follow_the_upstreams_then_the_workloads_in_the_runners_order(
    tmp_path: Path,
) -> None:
    paths = saved(
        [
            a_run("go-gin", 40, 2541.0, 2550.0, upstream="fake-server", workload="stream-long"),
            a_run("go-gin", 100, 241.0, 250.0, workload="an-older-workload"),
            a_run("go-gin", 100, 241.0, 250.0, workload="stream-long"),
            a_run("go-gin", 100, 241.0, 250.0, workload="whole-20"),
            a_run("go-gin", 100, 241.0, 250.0),
        ],
        tmp_path,
    )

    titles = [line for line in table(paths).splitlines() if line.startswith("**")]

    assert titles == [
        "**From each backend's in-process fake: `stream-20`**",
        "**From each backend's in-process fake: `whole-20`**",
        "**From each backend's in-process fake: `stream-long`**",
        "**From each backend's in-process fake: `an-older-workload`**",
        "**Through the fake server: `stream-long`**",
    ]


def test_each_ceiling_is_the_median_over_the_passes_with_its_range(tmp_path: Path) -> None:
    def searched(backend: str | None, rate: int, p50: float, run_pass: int) -> dict[str, Any]:
        run = a_run(backend, rate, p50, p50 + 10, upstream="fake-server", run_pass=run_pass)
        run["workload"]["due_ms"] = 240
        return run | {"rate_from": "workload"}

    runs = [searched(None, 8000, 241.0, 1)]
    # Python: not served at the lowest rate in pass 1; served at 100 in pass 2, not at 200.
    runs += [searched("python-fastapi", 100, 900.0, 1)]
    runs += [searched("python-fastapi", 100, 245.0, 2), searched("python-fastapi", 200, 900.0, 2)]
    # Gin: served to 1,200, 1,250 and 1,300 in turn, and not at 2,000.
    for run_pass, limit in [(1, 1200), (2, 1250), (3, 1300)]:
        runs.append(searched("go-gin", limit, 241.0 + run_pass, run_pass))
        runs.append(searched("go-gin", 2000, 900.0, run_pass))

    lines = table(saved(runs, tmp_path)).splitlines()

    assert lines[lines.index("Each target's ceiling:") + 4 :] == [
        "| `the upstream alone` | 8000 or more | 1920 | 241.0 | 251.0 | 1 |",
        "| `python-fastapi` | below 100, 100 | 24 | 245.0 | 255.0 | 3 |",
        "| `go-gin` | 1250 (1200 to 1300) | 300 (288 to 312) | 243.0 (242.0 to 244.0) "
        "| 253.0 (252.0 to 254.0) | 6 |",
    ]


def test_a_time_no_run_gave_adds_nothing(tmp_path: Path) -> None:
    paths = saved(
        [
            a_run(None, 100, 241.0, 250.0, upstream="fake-server", first=None),
            a_run("go-gin", 100, 243.0, 250.0, upstream="fake-server"),
        ],
        tmp_path,
    )

    assert table(paths).splitlines()[-1].split(" | ")[6:8] == ["+2.0", "none"]


def test_llama_cpps_table_names_its_load(runner: Runner, tmp_path: Path) -> None:
    paths = [
        ticked.run(target, LLAMA_20)
        for ticked in [ticking(runner)]
        for target in (LLAMA_ALONE, GIN_VIA_LLAMA)
    ]

    lines = table(paths).splitlines()

    assert lines[0] == "**Through llama.cpp: `llama-20`**"
    assert lines[4].startswith(
        "| `llama-cpp alone` | 30, one at a time | 1 | 241.3 | 253.7 | 0.7 | n/a"
    )
    assert lines[5].startswith(
        "| `go-gin` | 30, one at a time | 1 | 241.3 | 253.7 | 0.7 | none | none | 3000"
    )


def test_main_restores_the_backends_when_a_run_fails(
    runner: Runner, docker: Docker, tmp_path: Path
) -> None:
    def fails(command: Sequence[str], timeout_s: int) -> str:
        raise RuntimeError("oha failed")

    with pytest.raises(RuntimeError, match="oha failed"):
        main([], Runner(**{**vars(runner), "load": fails}), lambda line: None)

    assert list(tmp_path.iterdir()) == []
    assert [name for name, _, _ in ups(docker)][-4:] == [
        "python-fastapi",
        "go-nethttp",
        "go-gin",
        "fake-server",
    ]


def test_the_default_loader_returns_what_the_command_printed() -> None:
    assert _load([sys.executable, "-c", "print(42)"], 10) == "42\n"


def test_the_default_loader_fails_with_the_commands_errors() -> None:
    script = "import sys; sys.exit('no route to host')"

    with pytest.raises(LoadError, match="no route to host") as failure:
        _load([sys.executable, "-c", script], 10)

    assert failure.value.errors == "no route to host"


def test_the_default_size_is_one_answers_body_in_bytes() -> None:
    received: list[tuple[str, bytes, str | None]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers["Content-Length"])
            received.append((self.path, self.rfile.read(length), self.headers["Content-Type"]))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"event: token\n\n" * 3)

        def log_message(self, *arguments: object) -> None:
            """Nothing: the test's output stays clean."""

    with http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.handle_request).start()
        to = f"http://127.0.0.1:{server.server_port}/api/chat/stream"

        assert _size(to, STREAM_20) == 3 * len(b"event: token\n\n")

    assert received == [
        ("/api/chat/stream", json.dumps(STREAM_20.body).encode(), "application/json")
    ]


def test_the_default_network_is_read_from_this_processs_kernel_settings() -> None:
    network = _network()

    assert network["tcp_tw_reuse"] in (0, 1, 2)
    low, high = network["local_ports"]
    assert 0 < low < high <= 65535


def test_runs_the_probe_didnt_ride_on_stay_out_of_its_table(tmp_path: Path) -> None:
    streams = Sampler()(URL, {}, upstream=False, seconds=30, leave=False)
    seen = stream_probe.summary(streams, first_token_ms=50, token_gap_ms=10, seen=None)
    # Made before schema 7, or at a rate too low for the probe to share.
    unprobed = a_run("python-fastapi", 500, 250.0, 300.0)
    paths = saved([a_run("go-gin", 500, 242.0, 250.0) | {"stream": seen}, unprobed], tmp_path)

    lines = table(paths).splitlines()

    probed = lines[lines.index(PROBE_HEADER[0]) :]
    assert probed[4:] == [
        "| `go-gin` | 500/s | 1 | 10.0 | 10.0 | 10.0 | 1.0 | 2.0 | 0.0 | n/a | n/a | n/a | n/a |"
    ]


def test_runs_whose_containers_werent_read_stay_out_of_the_table_of_use(tmp_path: Path) -> None:
    use = {"backend": resources.described([FIRST, LAST], 3000)}
    # Made before schema 9.
    unread = a_run("python-fastapi", 500, 250.0, 300.0)
    paths = saved([a_run("go-gin", 500, 242.0, 250.0) | {"resources": use}, unread], tmp_path)

    lines = table(paths).splitlines()

    used = lines[lines.index(USED_HEADER[0]) :]
    assert used[4:] == ["| `go-gin` | 500/s | 1 | 0.90 | 9.006 | 10.0 | 65.0 | 80.0 | 60.0 | 9.0 |"]


def test_a_run_whose_containers_werent_read_says_nothing_of_their_use(runner: Runner) -> None:
    path = runner.run(GIN, STREAM_20)
    record = json.loads(path.read_text())
    record["resources"]["backend"] = None
    path.write_text(json.dumps(record))

    assert "used" not in summary(path)
