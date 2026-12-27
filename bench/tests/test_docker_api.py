"""Docker's Engine API, against a stand-in for its daemon on a Unix socket of its own."""

import http.server
import json
import socketserver
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from bench.docker_api import DockerApi, DockerError

NETWORKS = {"NetworkSettings": {"Networks": {"bench_default": {"IPAddress": "172.18.0.2"}}}}


class Daemon(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    seen: list[str]


class Answers(http.server.BaseHTTPRequestHandler):
    server: Daemon

    def _answer(self, status: int, body: bytes = b"") -> None:
        self.server.seen.append(f"{self.command} {self.path}")
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if "/gone/" in self.path:
            self._answer(404, b'{"message":"No such container: gone"}')
        elif self.path.endswith("/export"):
            self._answer(200, b"x" * 3_000_000)
        elif self.path.endswith("/json"):
            self._answer(200, json.dumps(NETWORKS).encode())
        else:
            self._answer(200, b'{"memory_stats": {}}')

    def do_POST(self) -> None:
        self._answer(204)

    def log_message(self, format: str, *args: Any) -> None:
        pass


@pytest.fixture
def daemon() -> Iterator[Daemon]:
    # Not pytest's own folder: a Unix socket's path holds 107 characters at most.
    with tempfile.TemporaryDirectory() as folder:
        server = Daemon(str(Path(folder) / "docker.sock"), Answers)
        server.seen = []
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        yield server
        server.shutdown()
        thread.join()
        server.server_close()


@pytest.fixture
def docker(daemon: Daemon) -> DockerApi:
    return DockerApi(str(daemon.server_address))


def test_a_reading_is_asked_for_at_once(docker: DockerApi, daemon: Daemon) -> None:
    assert docker.stats("f198") == {"memory_stats": {}}
    assert daemon.seen == ["GET /containers/f198/stats?stream=false&one-shot=true"]


def test_a_container_starts_and_has_an_address(docker: DockerApi, daemon: Daemon) -> None:
    docker.start("f198")

    assert docker.address("f198") == "172.18.0.2"
    assert daemon.seen == ["POST /containers/f198/start", "GET /containers/f198/json"]


def test_an_images_size_is_its_exports(docker: DockerApi) -> None:
    assert docker.unpacked_bytes("f198") == 3_000_000


def test_an_error_of_dockers_says_what_docker_said(docker: DockerApi) -> None:
    with pytest.raises(DockerError, match=r"answered 404: .*No such container: gone"):
        docker.stats("gone")
