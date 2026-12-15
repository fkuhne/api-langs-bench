"""The ceiling: the highest rate a target serves, by one rule, and the search that finds it
(spec/decisions/0028).

A rate is served when the load generator sent 99% of the requests due, every answer was a 200 and
whole, and the median answer ended within `MARGIN_MS` of its due time. The ceiling is the highest
rate served below the lowest rate not served. The search starts from a workload's own rates,
doubles the rate while every one is served, to `CAP` at most, then halves the gap between the
highest rate served and the lowest not served until it's `PRECISION` of the lower one, or less.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

# How late the median answer may end, past its due time, for its rate to be served.
MARGIN_MS = 10
# The search stops when the gap between the highest rate served and the lowest not served is this
# share of the lower one, or less.
PRECISION = 0.05
# The highest rate the search sends, in requests a second.
CAP = 8000


def served(results: Mapping[str, Any], due_ms: float) -> bool:
    """Whether a run's target served its rate, from the run's results."""
    p50 = results["latency_ms"]["p50"]
    return bool(
        results["rate_kept"]
        and results["complete"]
        and p50 is not None
        and p50 <= due_ms + MARGIN_MS
    )


def bracket(tried: Mapping[int, bool]) -> tuple[int | None, int | None]:
    """The highest rate served below the lowest rate not served, and that lowest rate not
    served: None for either when there's none. A rate served above one that wasn't doesn't
    count, so one good run past a ceiling can't raise it."""
    high = min((rate for rate, ok in tried.items() if not ok), default=None)
    low = max(
        (rate for rate, ok in tried.items() if ok and (high is None or rate < high)), default=None
    )
    return low, high


def next_rate(tried: Mapping[int, bool]) -> int | None:
    """The rate the search sends next, given whether each rate tried was served; or None, once
    the ceiling is found."""
    low, high = bracket(tried)
    if low is None:
        # Nothing tried, or the lowest rate tried wasn't served: the ceiling is below it.
        return None
    if high is None:
        # Every rate tried was served.
        return None if low >= CAP else min(2 * low, CAP)
    if high - low <= PRECISION * low:
        return None
    middle = (low + high) // 2
    # Rates are whole numbers: a gap of one can't be halved.
    return None if middle == low else middle


@dataclass(frozen=True)
class Ceiling:
    """What a search found: the highest rate served, with how far to trust it."""

    # The rate, in requests a second. With `below`, the lowest rate tried, which wasn't served.
    rate: int
    # "found": served at `rate`, and not just above it. "at least": served at the search's cap.
    # "below": not served at the lowest rate tried.
    kind: str

    def __str__(self) -> str:
        if self.kind == "at least":
            return f"{self.rate} or more"
        if self.kind == "below":
            return f"below {self.rate}"
        return str(self.rate)


def ceiling(tried: Mapping[int, bool]) -> Ceiling:
    """The ceiling the rates tried show. At least one must have been."""
    if not tried:
        raise ValueError("no rate was tried")
    low, high = bracket(tried)
    if low is None:
        return Ceiling(min(tried), "below")
    if high is None:
        return Ceiling(low, "at least")
    return Ceiling(low, "found")
