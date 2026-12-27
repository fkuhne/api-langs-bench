"""Docker's Engine API over its Unix socket, for what the Docker CLI is too slow to read: `docker
stats --no-stream` takes 2 s, and the same reading here under a millisecond
(spec/decisions/0034)."""

import http.client
import json
import socket
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

# Where the runner's service mounts Docker's socket.
SOCKET = "/var/run/docker.sock"
# How long Docker may take to answer, in seconds.
TIMEOUT_S = 30
CHUNK = 1 << 20


class DockerError(RuntimeError):
    """Docker answered with an error."""


class _Connection(http.client.HTTPConnection):
    """HTTP over a Unix socket. The host is only a header's."""

    def __init__(self, path: str) -> None:
        super().__init__("docker", timeout=TIMEOUT_S)
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


class DockerApi:
    """The few calls the measurements make, each on a connection of its own."""

    def __init__(self, path: str = SOCKET) -> None:
        self._path = path

    def stats(self, container: str) -> dict[str, Any]:
        """What the container uses now, as the kernel counts it. `one-shot` answers at once, where
        Docker would otherwise wait a second for a reading to compare with."""
        return self._json(f"/containers/{container}/stats?stream=false&one-shot=true")

    def address(self, container: str) -> str:
        """The container's IP address on its one network, once it has started."""
        networks = self._json(f"/containers/{container}/json")["NetworkSettings"]["Networks"]
        return str(next(iter(networks.values()))["IPAddress"])

    def start(self, container: str) -> None:
        """Starts a container already made. Docker answers once its process runs."""
        with self._answer("POST", f"/containers/{container}/start"):
            pass

    def unpacked_bytes(self, container: str) -> int:
        """The size of the container's files, as `docker export` writes them."""
        size = 0
        with self._answer("GET", f"/containers/{container}/export") as answer:
            while piece := answer.read(CHUNK):
                size += len(piece)
        return size

    def _json(self, path: str) -> dict[str, Any]:
        with self._answer("GET", path) as answer:
            body: dict[str, Any] = json.loads(answer.read())
        return body

    @contextmanager
    def _answer(self, method: str, path: str) -> Iterator[http.client.HTTPResponse]:
        connection = _Connection(self._path)
        try:
            connection.request(method, path)
            answer = connection.getresponse()
            if answer.status >= http.client.BAD_REQUEST:
                said = answer.read().decode(errors="replace")
                raise DockerError(f"{method} {path} answered {answer.status}: {said}")
            yield answer
        finally:
            connection.close()
