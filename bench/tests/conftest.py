"""The runner's stand-ins, shared by the tests of a run and of a full run."""

from datetime import UTC, datetime
from pathlib import Path

import pytest

from bench.compose import Compose
from bench.runner import Runner
from tests.test_runner import NETWORK, Docker, Oha, Sampler, watching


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
