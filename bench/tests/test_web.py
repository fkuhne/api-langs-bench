"""The web UI's server: what it answers, and the runner it starts and stops."""

import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from bench import web
from bench.results import Results
from bench.web import Job, OptionsError, arguments, create_app
from tests.test_results import record, save

# A runner that says what it was asked, then waits until Ctrl-C.
WAITS = """
import sys, time
print(*sys.argv[1:], flush=True)
try:
    time.sleep(60)
except KeyboardInterrupt:
    print("stopped")
    sys.exit(130)
"""


@pytest.fixture
def job() -> Job:
    return Job([sys.executable, "-c", WAITS])


@pytest.fixture
def client(tmp_path: Path, job: Job) -> Iterator[TestClient]:
    save(tmp_path, record("a"))
    app = create_app(Results(tmp_path), job, elsewhere=lambda: False)
    with TestClient(app, base_url="http://127.0.0.1:8030") as client:
        yield client


def heard(job: Job) -> None:
    """Waits for the runner's first line."""
    while not job.status()["lines"]:
        pass


def test_the_pages_are_served(client: TestClient) -> None:
    assert "<title>api-langs-bench</title>" in client.get("/").text
    assert client.get("/app.js").headers["Cache-Control"] == "no-cache"


def test_the_runs_are_answered(client: TestClient) -> None:
    assert [run["id"] for run in client.get("/api/runs").json()] == ["a"]
    assert client.get("/api/runs/a").json()["results"]["requests"] == 3000
    assert client.get("/api/runs/b").status_code == 404
    [one] = client.get("/api/sets").json()
    assert len(client.get("/api/compare", params={"set": one["id"]}).json()) == 1
    assert client.get("/api/options").json()["rates"]["stream-20"][0] == 100


def test_a_run_is_started_followed_and_stopped(
    client: TestClient, job: Job, tmp_path: Path
) -> None:
    assert client.get("/api/status").json() == {"running": False, "exit_code": None, "lines": []}

    asked = {"backend": ["go-gin"], "rate": [100], "passes": 1}
    assert client.post("/api/start", json=asked).status_code == 202
    heard(job)
    assert client.get("/api/status").json() == {
        "running": True,
        "exit_code": None,
        "lines": ["--backend go-gin --rate 100 --passes 1"],
    }
    assert client.post("/api/start", json={}).status_code == 409
    # No new file is read while it's on.
    save(tmp_path, record("b"))
    assert client.get("/api/runs").json() == []

    assert client.post("/api/stop", json={}).status_code == 202
    job.wait()
    assert client.get("/api/status").json()["exit_code"] == 130
    assert client.get("/api/status").json()["lines"][-1] == "stopped"
    assert len(client.get("/api/runs").json()) == 2


def test_leaving_stops_the_run(tmp_path: Path, job: Job) -> None:
    with TestClient(
        create_app(Results(tmp_path), job, elsewhere=lambda: False), base_url="http://localhost"
    ) as client:
        client.post("/api/start", json={})
        heard(job)

    assert job.status()["exit_code"] == 130


def test_a_run_started_elsewhere_is_in_the_way(tmp_path: Path, job: Job) -> None:
    app = create_app(Results(tmp_path), job, elsewhere=lambda: True)
    with TestClient(app, base_url="http://localhost") as client:
        assert client.post("/api/start", json={}).status_code == 409
    job.stop()
    job.wait()
    assert not job.running


def test_the_runners_containers_say_whether_one_is_on(monkeypatch: pytest.MonkeyPatch) -> None:
    class Composed:
        def exists(self, service: str) -> bool:
            return service == "runner"

    monkeypatch.setattr(web, "Compose", Composed)

    assert web._elsewhere()


def test_another_sites_requests_are_refused(client: TestClient, job: Job) -> None:
    # A form of another site's sends no JSON without asking first.
    for path in ("/api/start", "/api/stop"):
        sent = client.post(path, content="{}", headers={"Content-Type": "text/plain"})
        assert sent.status_code == 415
    # A name of another site's, pointed at this address.
    assert client.get("/api/runs", headers={"Host": "example.com"}).status_code == 400
    assert not job.running


@pytest.mark.parametrize(
    ("asked", "found"),
    [
        ({}, "--passes 3"),
        ({"resume": True}, "--resume"),
        (
            {"upstream": ["fake"], "workload": ["stream-20"], "rate": [1, 8000], "passes": 2},
            "--upstream fake --workload stream-20 --rate 1 --rate 8000 --passes 2",
        ),
    ],
)
def test_the_options_become_the_runners(asked: dict[str, Any], found: str) -> None:
    assert " ".join(arguments(asked)) == found


@pytest.mark.parametrize(
    "asked",
    [
        [],
        {"other": 1},
        {"resume": True, "passes": 1},
        {"backend": ["--resume"]},
        {"backend": "go-gin"},
        {"rate": [0]},
        {"rate": [True]},
        {"rate": ["100"]},
        {"passes": 11},
    ],
    ids=json.dumps,
)
def test_options_the_runner_doesnt_have_are_refused(asked: Any, client: TestClient) -> None:
    with pytest.raises(OptionsError):
        arguments(asked)
    assert client.post("/api/start", json=asked).status_code == 422
