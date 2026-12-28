"""The Compose driver, against a stand-in for the Docker CLI (spec/decisions/0017)."""

import json
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from bench.compose import DOCKER, LIMITS_FORMAT, Compose, ComposeError, State, _run

BASE = [DOCKER, "compose", "--project-directory", "/repo"]


class Docker:
    """Records each command and its environment, and answers from a list of results."""

    def __init__(self, *answers: tuple[int, str, str]) -> None:
        self.answers = list(answers)
        self.calls: list[tuple[list[str], dict[str, str]]] = []

    def __call__(
        self, command: Sequence[str], environment: Mapping[str, str]
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append((list(command), dict(environment)))
        code, out, err = self.answers.pop(0)
        return subprocess.CompletedProcess(command, code, out, err)


def compose(docker: Docker) -> Compose:
    return Compose(
        Path("/repo"), run=docker, environment={"PATH": "/bin", "FAKE_TOKEN_GAP_MS": "7"}
    )


def test_up_waits_for_the_service_with_its_settings_over_the_environment() -> None:
    docker = Docker((0, "", ""))

    assert compose(docker).up("go-gin", {"FAKE_TOKEN_GAP_MS": "20"}) is True

    command, environment = docker.calls[0]
    assert command == [
        *BASE,
        *["up", "--detach", "--wait", "--wait-timeout", "60", "--no-build", "--no-deps", "go-gin"],
    ]
    assert environment == {"PATH": "/bin", "FAKE_TOKEN_GAP_MS": "20"}


def test_a_fresh_start_makes_the_container_again() -> None:
    docker = Docker((0, "", ""))

    compose(docker).start("go-gin", {}, fresh=True)

    assert docker.calls[0][0][-2:] == ["--force-recreate", "go-gin"]


def host_config(env: list[str] | None = None, **fields: object) -> str:
    """Docker's account of a container's limits and settings, as `docker inspect` gives it, cut
    down."""
    held = {"NanoCpus": 0, "Memory": 0, "CpusetCpus": "", "Ulimits": None} | fields
    return json.dumps({"HostConfig": held, "Env": env})


def test_limits_are_what_docker_holds_the_container_to() -> None:
    held = host_config(
        ["PATH=/usr/bin", "GOMEMLIMIT=460MiB", "LLM_BASE_URL=http://fake-server:8080/v1?a=b"],
        NanoCpus=1_000_000_000,
        Memory=536870912,
        CpusetCpus="2,3",
        Ulimits=[
            {"Name": "nproc", "Hard": 100, "Soft": 100},
            {"Name": "nofile", "Hard": 65536, "Soft": 1024},
        ],
    )
    docker = Docker((0, "f198ed0e450c\n", ""), (0, held, ""))

    assert compose(docker).limits("go-gin") == {
        "cpus": 1.0,
        "memory_bytes": 536870912,
        "cpuset": "2,3",
        "open_files": {"soft": 1024, "hard": 65536},
        "go_memory_limit": "460MiB",
        "runtime_options": None,
    }
    assert docker.calls[0][0] == [*BASE, "ps", "--quiet", "go-gin"]
    assert docker.calls[1][0] == [DOCKER, "inspect", "--format", LIMITS_FORMAT, "f198ed0e450c"]


def test_a_container_with_docker_s_defaults_has_no_cpuset_no_open_files_and_no_go_limit() -> None:
    docker = Docker((0, "f198ed0e450c\n", ""), (0, host_config(), ""))

    assert compose(docker).limits("fake-server") == {
        "cpus": 0,
        "memory_bytes": 0,
        "cpuset": None,
        "open_files": None,
        "go_memory_limit": None,
        "runtime_options": None,
    }


def test_create_makes_the_container_anew_and_does_not_start_it() -> None:
    docker = Docker((0, "", ""))

    compose(docker).create("go-gin", {"LLM_PROVIDER": "fake"})

    command, environment = docker.calls[0]
    assert command[-4:] == ["create", "--no-build", "--force-recreate", "go-gin"]
    assert environment["LLM_PROVIDER"] == "fake"
    with pytest.raises(ComposeError, match="go-gin's container wasn't made: no image"):
        compose(Docker((1, "", "no image"))).create("go-gin", {})


def test_limits_fail_without_exactly_one_running_container() -> None:
    with pytest.raises(ComposeError, match="has 0 containers running"):
        compose(Docker((0, "\n", ""))).limits("go-gin")


def test_logs_since_a_time_are_every_line_from_then() -> None:
    docker = Docker((0, "go-gin-1  | a line\n", ""))

    assert compose(docker).logs("go-gin", since="2026-11-16T18:00:00+00:00") == (
        "go-gin-1  | a line\n"
    )
    assert docker.calls[0][0] == [
        *BASE,
        *["logs", "--no-color", "--since", "2026-11-16T18:00:00+00:00", "go-gin"],
    ]


def test_up_is_false_when_the_service_doesnt_get_healthy() -> None:
    assert compose(Docker((1, "", "container exited (1)"))).up("go-gin", {}) is False


def test_start_fails_with_the_services_last_logs() -> None:
    docker = Docker((1, "", "exited"), (0, "invalid setting: FAKE_ANSWER_TOKENS\n", ""))

    with pytest.raises(ComposeError, match="go-gin didn't start:\ninvalid setting"):
        compose(docker).start("go-gin", {"FAKE_ANSWER_TOKENS": "0"})

    assert docker.calls[1][0] == [*BASE, "logs", "--no-color", "--tail", "20", "go-gin"]


def test_start_returns_once_the_service_is_healthy() -> None:
    docker = Docker((0, "", ""))

    compose(docker).start("go-gin", {})

    assert len(docker.calls) == 1


def test_state_reads_the_one_container() -> None:
    line = '{"Service":"go-gin","State":"exited","ExitCode":1,"Health":""}\n'
    docker = Docker((0, line, ""))

    assert compose(docker).state("go-gin") == State(state="exited", exit_code=1)
    assert docker.calls[0] == (
        [*BASE, "ps", "--all", "--format", "json", "go-gin"],
        {"PATH": "/bin", "FAKE_TOKEN_GAP_MS": "7"},
    )


def test_state_fails_without_exactly_one_container() -> None:
    with pytest.raises(ComposeError, match="has 0 containers"):
        compose(Docker((0, "\n", ""))).state("go-gin")


def container_state(**fields: object) -> str:
    """Docker's account of a container's state, cut down."""
    running = {"Status": "running", "Running": True, "OOMKilled": False, "ExitCode": 0}
    return json.dumps(running | fields)


def test_a_service_with_any_container_exists() -> None:
    docker = Docker((0, "0123\n", ""), (0, "", ""))
    composed = compose(docker)

    assert [composed.exists("runner"), composed.exists("runner")] == [True, False]
    assert docker.calls[0][0] == [*BASE, "ps", "--all", "--quiet", "runner"]


def test_a_running_container_hasnt_stopped() -> None:
    docker = Docker((0, "f198ed0e450c\n", ""), (0, container_state(), ""))

    assert compose(docker).stopped("go-nethttp") is None
    assert docker.calls[0][0] == [*BASE, "ps", "--all", "--quiet", "go-nethttp"]
    assert docker.calls[1][0] == [
        *(DOCKER, "inspect", "--format", "{{json .State}}"),
        "f198ed0e450c",
    ]


def test_a_container_killed_for_its_memory_says_so() -> None:
    killed = container_state(Status="exited", Running=False, OOMKilled=True, ExitCode=137)
    docker = Docker((0, "f198ed0e450c\n", ""), (0, killed, ""))

    assert compose(docker).stopped("go-nethttp") == {"exit_code": 137, "out_of_memory": True}


def test_stopped_fails_without_exactly_one_container() -> None:
    with pytest.raises(ComposeError, match="has 2 containers"):
        compose(Docker((0, "f198ed0e450c\n0b89d1e2f3a4\n", ""))).stopped("go-gin")


def test_stop_stops_every_service_named() -> None:
    docker = Docker((0, "", ""))

    compose(docker).stop("go-gin", "go-nethttp")

    assert docker.calls[0][0] == [*BASE, "stop", "go-gin", "go-nethttp"]


def test_image_is_the_id_of_the_one_containers_image() -> None:
    docker = Docker((0, '[{"ID":"sha256:0b89","ContainerName":"api-langs-bench-go-gin-1"}]\n', ""))

    assert compose(docker).image("go-gin") == "sha256:0b89"
    assert docker.calls[0][0] == [*BASE, "images", "--format", "json", "go-gin"]


def test_image_fails_without_exactly_one_container() -> None:
    with pytest.raises(ComposeError, match="has 0 containers"):
        compose(Docker((0, "[]", ""))).image("go-gin")


def test_version_is_composes_own() -> None:
    docker = Docker((0, "5.1.4\n", ""))

    assert compose(docker).version() == "5.1.4"
    assert docker.calls[0][0] == [*BASE, "version", "--short"]


def test_docker_info_is_what_the_daemon_says() -> None:
    docker = Docker((0, '{"NCPU": 4, "ServerVersion": "29.5.2"}\n', ""))

    assert compose(docker).docker_info() == {"NCPU": 4, "ServerVersion": "29.5.2"}
    assert docker.calls[0][0] == [DOCKER, "info", "--format", "{{json .}}"]


def test_a_failed_command_fails_with_its_errors() -> None:
    with pytest.raises(ComposeError, match="no such service: go-fiber"):
        compose(Docker((1, "", "no such service: go-fiber"))).state("go-fiber")


def test_the_default_runner_runs_the_command_with_the_environment() -> None:
    script = "import os; print(os.environ['ANSWER'])"

    result = _run([sys.executable, "-c", script], {"ANSWER": "42"})

    assert (result.returncode, result.stdout) == (0, "42\n")
