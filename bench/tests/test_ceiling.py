"""The ceiling's rule and its search (spec/decisions/0028, R10)."""

from typing import Any

import pytest

from bench.ceiling import CAP, Ceiling, bracket, ceiling, next_rate, served

RATES = (100, 200, 500, 1000, 2000)


def results(
    p50: float | None = 241.0, *, kept: bool = True, complete: bool = True
) -> dict[str, Any]:
    """A run's results, cut to what the rule reads."""
    return {"rate_kept": kept, "complete": complete, "latency_ms": {"p50": p50}}


def test_a_rate_is_served_when_the_median_ends_within_10_ms_of_its_due_time() -> None:
    assert served(results(250.0), 240)
    assert not served(results(250.001), 240)
    assert served(results(2550.0), 2540)


def test_a_rate_is_not_served_when_the_load_wasnt_kept_or_an_answer_wasnt_whole() -> None:
    assert not served(results(kept=False), 240)
    assert not served(results(complete=False), 240)
    assert not served(results(None), 240)


def search(capacity: int, rates: tuple[int, ...] = RATES) -> tuple[list[int], Ceiling]:
    """The rates the search sends to a target that serves every rate up to `capacity`, after the
    workload's own, and the ceiling it finds."""
    tried = {rate: rate <= capacity for rate in rates}
    sent = []
    while (rate := next_rate(tried)) is not None:
        sent.append(rate)
        tried[rate] = rate <= capacity
    return sent, ceiling(tried)


def test_the_search_halves_the_gap_until_it_is_5_percent_of_the_rate_served() -> None:
    assert search(1234) == ([1500, 1250, 1125, 1187, 1218], Ceiling(1218, "found"))


@pytest.mark.parametrize("capacity", [101, 175, 350, 999, 1001, 1850, 2001, 3333, 7999])
def test_the_ceiling_found_is_within_5_percent_below_the_capacity(capacity: int) -> None:
    sent, found = search(capacity)

    assert found.kind == "found"
    assert capacity * 0.95 <= found.rate <= capacity
    # At most two doublings, then halvings from a gap of no more than the rate itself.
    assert len(sent) <= 8


def test_every_rate_served_doubles_to_the_cap() -> None:
    assert search(100_000) == ([4000, CAP], Ceiling(CAP, "at least"))
    assert next_rate({5000: True}) == CAP


def test_the_lowest_rate_not_served_ends_the_search_below_it() -> None:
    assert search(50) == ([], Ceiling(100, "below"))
    assert str(ceiling({40: False, 100: False})) == "below 40"


def test_a_rate_served_above_one_that_wasnt_doesnt_count() -> None:
    tried = {100: True, 200: False, 500: True}

    assert bracket(tried) == (100, 200)
    assert next_rate(tried) == 150


def test_a_gap_of_one_request_a_second_is_the_finest() -> None:
    assert next_rate({10: True, 11: False}) is None
    assert ceiling({10: True, 11: False}) == Ceiling(10, "found")


def test_a_ceiling_reads_as_a_rate() -> None:
    assert [str(Ceiling(1218, "found")), str(Ceiling(CAP, "at least"))] == ["1218", "8000 or more"]


def test_a_ceiling_needs_a_rate_tried() -> None:
    with pytest.raises(ValueError, match="no rate was tried"):
        ceiling({})
    assert next_rate({}) is None
