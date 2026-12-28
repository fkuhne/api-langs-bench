"""A full run, stopped and resumed (spec/decisions/0035)."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from bench.runner import LoadError, Runner, main
from tests.test_runner import Capacity, Oha, ran, ticking

ONE = ["--upstream", "fake", "--backend", "go-gin", "--workload", "stream-20", "--passes", "2"]


class Interrupted(Oha):
    """A target that serves up to 1,234 requests a second, until `loads` loads have been sent."""

    def __init__(self, loads: int) -> None:
        super().__init__()
        self.serving = Capacity(1234)
        self.left = loads

    def __call__(self, command: Any, timeout_s: int) -> str:
        if "--version" not in command:
            self.left -= 1
            if self.left < 0:
                raise LoadError(command, "stopped")
        # llama.cpp's load has no rate.
        serving = self.serving if "-q" in command else super().__call__
        return serving(command, timeout_s)


def later(runner: Runner, load: Oha) -> Runner:
    """The runner started again an hour on, with another load."""
    ticks = ticking(runner).now

    def now() -> Any:
        return ticks().replace(hour=22)

    return Runner(**{**vars(runner), "now": now, "load": load})


def names(folder: Path) -> list[str]:
    """Each saved run, without the time in its name."""
    return sorted(path.name.split("-", 1)[1] for path in folder.glob("*.json"))


def stop_after(runner: Runner, runs: int, arguments: list[str]) -> None:
    """A full run stopped once it has saved `runs` runs: each is a warm-up and a load."""
    stopped = Runner(**{**vars(ticking(runner)), "load": Interrupted(2 * runs)})
    with pytest.raises(LoadError):
        main(arguments, stopped, lambda line: None)


@pytest.mark.parametrize("runs", [1, 7, 13], ids=["in the rates", "in the search", "in pass 2"])
def test_a_full_run_goes_on_from_where_it_stopped(
    runner: Runner,
    tmp_path: Path,
    runs: int,
) -> None:
    stop_after(runner, runs, ONE)
    assert len(names(tmp_path)) == runs
    kept = {path: path.read_bytes() for path in tmp_path.iterdir()}
    lines: list[str] = []

    code = main(["--resume"], later(runner, Capacity(1234)), lines.append)

    # Ten runs in each pass: five rates, then five that search the ceiling.
    assert code == 0
    assert lines[0] == f"resuming 20261109T213000Z: {runs} runs saved so far"
    assert len(ran(lines)) == 20 - runs
    assert len(names(tmp_path)) == 20
    assert names(tmp_path) == sorted(2 * list(set(names(tmp_path))))
    assert all(path.read_bytes() == content for path, content in kept.items())
    ids = {json.loads(path.read_text())["campaign"]["id"] for path in tmp_path.iterdir()}
    assert ids == {"20261109T213000Z"}
    # The closing table covers the whole of it.
    assert "| `go-gin` | 100/s | 2 |" in lines[-1]


def test_ctrl_c_ends_it_cleanly_and_says_how_to_go_on(runner: Runner, tmp_path: Path) -> None:
    def pressed(command: Any, timeout_s: int) -> str:
        raise KeyboardInterrupt

    lines: list[str] = []

    code = main(ONE, Runner(**{**vars(ticking(runner)), "load": pressed}), lines.append)

    assert code == 130
    assert lines == ["stopped: `docker compose run --rm runner --resume` goes on from here"]
    assert names(tmp_path) == []


def test_a_full_run_that_ended_only_prints_its_table_again(
    runner: Runner,
    tmp_path: Path,
) -> None:
    first: list[str] = []
    again: list[str] = []
    main([*ONE, "--rate", "100"], ticking(runner), first.append)

    main(["--resume"], later(runner, Oha()), again.append)

    assert ran(again) == []
    assert again[-1] == first[-1]
    assert len(names(tmp_path)) == 2


def test_the_last_full_run_is_the_one_resumed(runner: Runner, tmp_path: Path) -> None:
    stop_after(runner, 1, ONE)
    main([*ONE, "--rate", "50"], later(runner, Oha()), lambda line: None)
    lines: list[str] = []

    main(["--resume"], later(runner, Oha()), lines.append)

    assert lines[0].startswith("resuming 20261109T22")
    assert ran(lines) == []
    assert len(names(tmp_path)) == 3


def test_llama_cpps_runs_and_the_upstream_alone_are_resumed_too(
    runner: Runner,
    tmp_path: Path,
) -> None:
    stop_after(runner, 1, ["--upstream", "llama-cpp", "--backend", "go-gin", "--passes", "1"])
    lines: list[str] = []

    main(["--resume"], later(runner, Oha()), lines.append)

    assert ran(lines) == ["pass 1, llama-cpp-alone, llama-20 at 30, one at a time"]
    assert len(names(tmp_path)) == 2


def rewritten(change: Callable[[dict[str, Any]], Any]) -> Callable[[Path], None]:
    def write(folder: Path) -> None:
        for path in folder.iterdir():
            record = json.loads(path.read_text())
            change(record)
            path.write_text(json.dumps(record))

    return write


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (lambda r: r.update(schema=9), "was made with schema 9, and the runner writes 11"),
        (
            lambda r: r["backend"].update(image="sha256:old"),
            "backend.image was 'sha256:old', and is now 'sha256:0b89'",
        ),
        (
            lambda r: r["machine"].update(description="Another"),
            "machine.description was 'Another', and is now 'A test machine'",
        ),
        (lambda r: r["load_generator"].update(cores=[7]), "load_generator.cores was [7]"),
    ],
    ids=["the schema", "an image", "the machine", "the cores"],
)
def test_a_full_run_isnt_resumed_once_what_it_measures_has_changed(
    runner: Runner,
    tmp_path: Path,
    change: Callable[[dict[str, Any]], Any],
    reason: str,
) -> None:
    stop_after(runner, 1, ONE)
    rewritten(change)(tmp_path)
    lines: list[str] = []

    code = main(["--resume"], later(runner, Oha()), lines.append)

    assert code == 1
    assert len(lines) == 1
    assert reason in lines[0]
    assert len(names(tmp_path)) == 1


def test_without_a_full_run_theres_nothing_to_resume(
    runner: Runner,
    tmp_path: Path,
) -> None:
    # A file of another kind, as `footprint` writes, is no part of one.
    (tmp_path / "20261109T213000Z-footprint.json").write_text("{}")
    lines: list[str] = []

    assert main(["--resume"], runner, lines.append) == 1
    assert lines == ["no full run to resume: none of the saved runs belongs to one"]


def test_resuming_takes_no_other_option(
    runner: Runner,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with pytest.raises(SystemExit):
        main(["--resume", "--passes", "1"], runner)

    assert "--resume takes no other option" in capsys.readouterr().err
