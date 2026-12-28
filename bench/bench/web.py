"""The web UI: the saved runs, one run, the backends compared, and a full run started or stopped
(spec/decisions/0040).

    docker compose up -d --wait web

It starts the same runner a person would type, as a process of its own in the same kind of
container. While one is on, it reads no run's file, and only says how far the runner has got.
"""

import asyncio
import contextlib
import signal
import subprocess
import sys
import threading
from collections import deque
from collections.abc import AsyncIterator, Callable, Sequence
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from bench.backends import BACKENDS
from bench.ceiling import CAP
from bench.compose import Compose
from bench.results import Results
from bench.runner import DEFAULT_UPSTREAMS, PASSES, RUNS_DIR
from bench.workload import WORKLOADS

PAGE = Path(__file__).parent / "page"
RUNNER = (sys.executable, "-m", "bench.runner")
# The last lines kept of what the runner prints.
LINES = 500
# How long the runner gets to stop, in seconds: it puts the containers back first.
STOP_S = 90
MAX_PASSES = 10
# The names a browser on this machine reaches the page by. Any other is another site's, pointed
# at this address.
HOSTS = ["127.0.0.1", "localhost"]
CHOICES: dict[str, tuple[str, ...]] = {
    "upstream": tuple(DEFAULT_UPSTREAMS),
    "workload": tuple(workload.name for workload in WORKLOADS),
    "backend": BACKENDS,
}


class OptionsError(ValueError):
    """What was asked for isn't something the runner can do."""


def arguments(asked: Any) -> list[str]:
    """The runner's arguments for a request's options."""
    if not isinstance(asked, dict):
        raise OptionsError("the options must be an object")
    if unknown := sorted(set(asked) - {*CHOICES, "rate", "passes", "resume"}):
        raise OptionsError(f"unknown options: {', '.join(unknown)}")
    if asked.get("resume"):
        if len(asked) > 1:
            raise OptionsError("resume takes no other option")
        return ["--resume"]
    found = []
    for name, choices in CHOICES.items():
        for value in _listed(asked, name):
            if value not in choices:
                raise OptionsError(f"{name} must be of: {', '.join(choices)}")
            found += [f"--{name}", str(value)]
    for rate in _listed(asked, "rate"):
        found += ["--rate", str(_whole("rate", rate, CAP))]
    return [*found, "--passes", str(_whole("passes", asked.get("passes", PASSES), MAX_PASSES))]


def _listed(asked: dict[str, Any], name: str) -> list[Any]:
    values = asked.get(name, [])
    if not isinstance(values, list):
        raise OptionsError(f"{name} must be a list")
    return values


def _whole(name: str, value: Any, most: int) -> int:
    if type(value) is not int or not 1 <= value <= most:
        raise OptionsError(f"{name} must be a whole number from 1 to {most}")
    return value


class Job:
    """The runner's process: one at a time."""

    def __init__(self, command: Sequence[str] = RUNNER) -> None:
        self._command = tuple(command)
        self._process: subprocess.Popen[str] | None = None
        self._reader: threading.Thread | None = None
        self._lines: deque[str] = deque(maxlen=LINES)
        self._lock = threading.Lock()

    @property
    def running(self) -> bool:
        return self._process is not None and self._process.poll() is None

    def start(self, options: Sequence[str]) -> bool:
        """Starts the runner with `options`. False if it's already on."""
        with self._lock:
            if self.running:
                return False
            self._lines.clear()
            # The options are checked against the runner's own choices, and there's no shell.
            self._process = subprocess.Popen(  # noqa: S603
                [*self._command, *options],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            self._reader = threading.Thread(target=self._read, args=(self._process,), daemon=True)
            self._reader.start()
            return True

    def _read(self, process: subprocess.Popen[str]) -> None:
        if process.stdout is not None:
            with process.stdout as lines:
                for line in lines:
                    self._lines.append(line.rstrip("\n"))

    def stop(self) -> None:
        """Stops the runner as Ctrl-C does: `--resume` goes on from there."""
        if self._process is not None and self.running:
            self._process.send_signal(signal.SIGINT)

    def wait(self, timeout_s: float = STOP_S) -> None:
        """Waits until the runner has ended, and everything it printed is read."""
        if self._process is not None and self._reader is not None:
            self._process.wait(timeout_s)
            self._reader.join(timeout_s)

    def status(self) -> dict[str, Any]:
        code = None if self._process is None else self._process.poll()
        return {"running": self.running, "exit_code": code, "lines": list(self._lines)}


class Page(StaticFiles):
    """The page's files. A browser asks each time whether they've changed, so it never shows an
    older page than the server's."""

    def file_response(self, *args: Any, **kwargs: Any) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


def _elsewhere() -> bool:
    """Whether a runner someone typed is on, in a container of its own."""
    return Compose().exists("runner")


def create_app(results: Results, job: Job, elsewhere: Callable[[], bool] = _elsewhere) -> Starlette:
    """The page and its API."""

    def read() -> None:
        # Reading files takes CPU a run would notice, so what's known already is shown.
        if not job.running:
            results.refresh()

    def options(_: Request) -> Response:
        rates = {workload.name: workload.rates for workload in WORKLOADS}
        return JSONResponse({**CHOICES, "rates": rates, "passes": PASSES})

    def sets(_: Request) -> Response:
        read()
        return JSONResponse(results.sets())

    def compared(request: Request) -> Response:
        return JSONResponse(results.compared(request.query_params.get("set", "")))

    def runs(_: Request) -> Response:
        read()
        return JSONResponse(results.rows())

    def run(request: Request) -> Response:
        found = results.run(request.path_params["run_id"])
        if found is None:
            return JSONResponse({"detail": "no such run"}, status_code=404)
        return JSONResponse(found)

    def status(_: Request) -> Response:
        return JSONResponse(job.status())

    async def start(request: Request) -> Response:
        # A page of another site can't send JSON here without asking first, and nothing says yes.
        if request.headers.get("content-type") != "application/json":
            return JSONResponse({"detail": "the body must be JSON"}, status_code=415)
        try:
            asked = arguments(await request.json())
        except ValueError as error:
            return JSONResponse({"detail": str(error)}, status_code=422)
        if await run_in_threadpool(elsewhere) or not job.start(asked):
            return JSONResponse({"detail": "a full run is already on"}, status_code=409)
        return JSONResponse(job.status(), status_code=202)

    def stop(request: Request) -> Response:
        if request.headers.get("content-type") != "application/json":
            return JSONResponse({"detail": "the body must be JSON"}, status_code=415)
        job.stop()
        return JSONResponse(job.status(), status_code=202)

    @contextlib.asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        yield
        job.stop()
        await asyncio.to_thread(job.wait)

    return Starlette(
        routes=[
            Route("/api/options", options),
            Route("/api/sets", sets),
            Route("/api/compare", compared),
            Route("/api/runs", runs),
            Route("/api/runs/{run_id}", run),
            Route("/api/status", status),
            Route("/api/start", start, methods=["POST"]),
            Route("/api/stop", stop, methods=["POST"]),
            Mount("/", Page(directory=PAGE, html=True)),
        ],
        middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=HOSTS, www_redirect=False)],
        lifespan=lifespan,
    )


def app() -> Starlette:  # pragma: no cover
    """The app uvicorn serves."""
    return create_app(Results(RUNS_DIR), Job())
