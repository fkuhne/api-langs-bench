"""Start-up, idle memory and image size, with stand-ins for Docker (spec/decisions/0034)."""

import http.server
import json
import threading
from pathlib import Path
from typing import Any

import pytest

from bench.backends import BACKENDS
from bench.compose import Compose
from bench.docker_api import DockerApi
from bench.footprint import Footprint, NotReadyError, _ready, main, table
from tests.test_resources import STATS, STOPPED
from tests.test_runner import BACKEND_LIMITS, Docker

QUIET = {"LLM_PROVIDER": "fake", "HEALTHCHECK_INTERVAL": "24h"}


class Clock:
    """Time that passes only in a sleep, and in Docker's own work."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class Api(DockerApi):
    """Docker takes 100 ms to start a container, and each one is ready 50 ms later."""

    def __init__(self, clock: Clock, stats: dict[str, Any]) -> None:
        super().__init__("/nowhere")
        self.clock = clock
        self.answer = stats
        self.started: list[str] = []
        self.ready_at = 0.0

    def start(self, container: str) -> None:
        self.started.append(container)
        self.clock.now += 0.1
        self.ready_at = self.clock.now + 0.05

    def address(self, container: str) -> str:
        return "172.18.0.2"

    def stats(self, container: str) -> dict[str, Any]:
        return self.answer

    def unpacked_bytes(self, container: str) -> int:
        return 20 << 20

    def ready(self, url: str) -> bool:
        assert url == "http://172.18.0.2:8000/api/health/ready"
        return self.clock.now >= self.ready_at


def a_footprint(docker: Docker, stats: dict[str, Any]) -> Footprint:
    clock = Clock()
    api = Api(clock, stats)
    compose = Compose(Path("/repo"), run=docker, environment={})
    return Footprint(compose, api, api.ready, clock, clock.sleep)


def test_each_start_is_a_new_container_timed_from_asking_for_it() -> None:
    docker = Docker()
    footprint = a_footprint(docker, STATS)

    measured = footprint.of("go-gin", 4)

    created = [(call[-1], env) for call, env in docker.calls if "create" in call]
    assert created == [("go-gin", QUIET)] * 4
    assert measured["docker_ms"] == [100.0] * 4
    assert measured["ready_ms"] == pytest.approx([150.0] * 4, abs=2.1)
    # The last three starts' memory, 5 s in.
    assert measured["idle_memory_bytes"] == [800] * 3
    assert measured["idle_by_kind"] == [{"anon": 500, "file": 100, "sock": 50, "rest": 150}] * 3
    assert measured["image_unpacked_bytes"] == 20 << 20
    assert measured["limits"] == BACKEND_LIMITS
    assert docker.did("stop") == [["go-gin"]]


def test_a_backend_never_ready_fails() -> None:
    footprint = a_footprint(Docker(), STATS)
    never = Footprint(
        footprint.compose, footprint.docker, lambda url: False, footprint.clock, footprint.sleep
    )

    with pytest.raises(NotReadyError, match="go-gin wasn't ready in 60 s"):
        never.of("go-gin", 1)


def test_the_command_saves_one_file_and_prints_a_table(tmp_path: Path) -> None:
    docker = Docker()
    said: list[str] = []

    code = main(
        ["--backend", "go-gin", "--starts", "3"],
        a_footprint(docker, STATS),
        tmp_path,
        lambda line: said.append(str(line)),
        lambda: [1.0, 2.0, 3.0],
        lambda: {"commit": "0ed94a9", "dirty": False},
    )

    assert code == 0
    (path,) = tmp_path.iterdir()
    record = json.loads(path.read_text())
    assert (record["schema"], path.stem) == ("footprint-1", record["id"])
    assert [backend["service"] for backend in record["backends"]] == ["go-gin"]
    assert record["machine"]["docker"]["cpus"] == 4
    assert "| `go-gin` | 3 | " in said[-1]
    assert said[-1].endswith(f"saved as runs/{path.name}")
    # Everything runs again at the end, with the settings `.env` gives.
    ups = [(call[-1], env) for call, env in docker.calls if "up" in call]
    assert ups == [(name, {}) for name in (*BACKENDS, "fake-server")]


def test_a_backend_that_stopped_when_idle_shows_none() -> None:
    measured = a_footprint(Docker(), STOPPED).of("go-gin", 1)

    assert measured["idle_memory_bytes"] == []
    assert table([measured | {"ready_ms": [150.0], "docker_ms": [100.0]}]).endswith(
        "| `go-gin` | 1 | 150.0 (150.0 to 150.0) | 50.0 (50.0 to 50.0) | none | 20.0 |"
    )


class Unready(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200 if self.path == "/ready" else 503)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        pass


def test_ready_is_a_200_and_nothing_else() -> None:
    with http.server.HTTPServer(("127.0.0.1", 0), Unready) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        assert _ready(f"{base}/ready")
        assert not _ready(f"{base}/loading")
        server.shutdown()
    assert not _ready(f"{base}/ready")
