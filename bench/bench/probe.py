"""The probe: a sample of streams, sent beside the load generator's, each event timed as it
arrives (spec/decisions/0031, spec/decisions/0032).

It sends `RATE` streams a second, each on a new connection, and stamps each read with the
monotonic clock. Through the fake server, every other stream leaves after `LEAVE_AFTER` tokens,
labelled, and the fake server's log tells, on the same clock, when it saw each one leave
(docs/fake-server.md). What it saw is summed up for the run's file: the gaps between tokens,
each token's lateness against the fakes' timetable, the tokens that came joined, and
how long each leave took to reach the upstream.
"""

import asyncio
import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx2

from bench.oha import REQUEST_TIMEOUT_S
from bench.pace import percentile
from bench.sse import EventParser

# Streams a second the probe sends, taken out of the run's rate. A run's rate must be at least
# `MIN_RATE` for the probe to ride on it.
RATE = 10
MIN_RATE = 2 * RATE
# A leaving stream closes its connection once this many tokens have come.
LEAVE_AFTER = 3
# The width of the histogram's bins of gaps: 0.1 ms, counted in nanoseconds so no gap falls in
# the wrong bin by a float's rounding.
BIN_NS = 100_000
# A token closer than this to the one before came joined with it: a tenth of the fakes' gap. httpx2
# yields one piece per HTTP chunk, not per read from the socket, and a backend writes each event
# as its own chunk, so a read can't tell (spec/decisions/0032).
JOINED_NS = 1_000_000
BIN_MS = BIN_NS / 1e6

_PERCENTILES = (50, 90, 99, 99.9)
# The contract's events that carry a token, and those that end a stream.
_TOKENS = ("token", "reasoning")


@dataclass(frozen=True)
class Stream:
    """One stream the probe sent, and when, in nanoseconds on the monotonic clock, each of its
    tokens came."""

    label: str
    leaves: bool
    sent: int
    status: int | None = None
    # Each token's arrival, and the number of the read it came in, from 1.
    tokens: tuple[tuple[int, int], ...] = ()
    # When its last event came: `done`, or, for an upstream alone, `[DONE]`.
    done: int | None = None
    # When it closed its connection, having left.
    left: int | None = None
    error: str | None = None

    @property
    def whole(self) -> bool:
        """It wasn't to leave, and it came whole: a 200, with tokens, ended as it should."""
        return (
            not self.leaves
            and self.status == 200
            and self.error is None
            and self.done is not None
            and bool(self.tokens)
        )


@dataclass(frozen=True)
class Close:
    """The fake server's line for an answer closed early: when it saw the client leave, on the
    monotonic clock, and how many tokens it had sent."""

    at: int
    tokens_sent: int


def labelled(body: dict[str, Any], label: str, *, upstream: bool) -> dict[str, Any]:
    """`body` with the fake server's `fake_label`: a parameter a backend passes on unchanged, or,
    for an upstream alone, a field of its request (contract/README.md#the-fake-server)."""
    if upstream:
        return {**body, "fake_label": label}
    return {**body, "parameters": {**body.get("parameters", {}), "fake_label": label}}


def _upstream_events(buffer: bytes) -> tuple[list[str], bytes]:
    """An upstream's whole events in `buffer`, as `token`, `done` or `other`, and the bytes after
    them. Each is a `data:` line, as llama.cpp and the fake server send them."""
    *whole, rest = buffer.split(b"\n\n")
    kinds = []
    for event in whole:
        data = event.decode().removeprefix("data:").strip()
        if data == "[DONE]":
            kinds.append("done")
            continue
        choices = json.loads(data).get("choices") or [{}]
        delta = choices[0].get("delta") or {}
        kinds.append("token" if delta.get("content") or delta.get("reasoning_content") else "other")
    return kinds, rest


@dataclass
class _Reading:
    """What one stream has shown so far."""

    upstream: bool
    parser: EventParser = field(default_factory=EventParser)
    buffer: bytes = b""

    def kinds(self, chunk: bytes, at: int) -> list[str]:
        """The kinds of the events this chunk completes."""
        if self.upstream:
            kinds, self.buffer = _upstream_events(self.buffer + chunk)
            return kinds
        return [event.name for event in self.parser.feed(chunk, at)]


async def _one(
    client: httpx2.AsyncClient,
    url: str,
    body: dict[str, Any],
    *,
    label: str,
    leaves: bool,
    upstream: bool,
    clock: Callable[[], int],
) -> Stream:
    """One stream: sent, read, and left after `LEAVE_AFTER` tokens if it `leaves`."""
    sent = clock()

    async def trace(event: str, _info: dict[str, Any]) -> None:
        # Sent once its connection is open, so its lateness doesn't count the connection's set-up,
        # which oha's connections, kept from one request to the next, don't have.
        nonlocal sent
        if event == "http11.send_request_headers.started":
            sent = clock()

    status: int | None = None
    tokens: list[tuple[int, int]] = []
    done: int | None = None
    reading = _Reading(upstream)
    try:
        async with client.stream("POST", url, json=body, extensions={"trace": trace}) as response:
            status = response.status_code
            reads = 0
            async for chunk in response.aiter_raw():
                at = clock()
                reads += 1
                for kind in reading.kinds(chunk, at):
                    if kind in _TOKENS:
                        tokens.append((at, reads))
                    elif kind == "error":
                        return Stream(label, leaves, sent, status, tuple(tokens), error="error")
                    elif kind == "done":
                        done = at
                    if leaves and len(tokens) == LEAVE_AFTER:
                        # Leaving the block closes the connection: an answer not read to its end
                        # can't carry another.
                        return Stream(label, leaves, sent, status, tuple(tokens), left=clock())
    # A stream that breaks the contract raises a ContractError, a ValueError like bad JSON.
    except (httpx2.HTTPError, ValueError) as error:
        return Stream(label, leaves, sent, status, tuple(tokens), done, error=repr(error))
    return Stream(label, leaves, sent, status, tuple(tokens), done)


async def _send(
    url: str,
    body: dict[str, Any],
    *,
    upstream: bool,
    seconds: float,
    leave: bool,
    rate: float,
    clock: Callable[[], int],
    transport: httpx2.AsyncBaseTransport | None,
) -> list[Stream]:
    # No connection kept: each stream opens its own, and closes it at its end, or as it leaves.
    async with httpx2.AsyncClient(
        transport=transport,
        limits=httpx2.Limits(max_connections=None, max_keepalive_connections=0),
        timeout=REQUEST_TIMEOUT_S,
    ) as client:
        start = time.monotonic()
        streams = []
        for index in range(round(rate * seconds)):
            await asyncio.sleep(max(0.0, start + index / rate - time.monotonic()))
            label = f"probe-{index}"
            leaves = leave and index % 2 == 1
            stream = _one(
                client,
                url,
                labelled(body, label, upstream=upstream),
                label=label,
                leaves=leaves,
                upstream=upstream,
                clock=clock,
            )
            streams.append(asyncio.create_task(stream))
        return list(await asyncio.gather(*streams))


def sample(
    url: str,
    body: dict[str, Any],
    *,
    upstream: bool,
    seconds: float,
    leave: bool,
    rate: float = RATE,
    clock: Callable[[], int] = time.monotonic_ns,
    transport: httpx2.AsyncBaseTransport | None = None,
) -> list[Stream]:
    """`rate` streams of `body` a second to `url`, for `seconds`, each timed as it's read.
    `upstream` says the body is an upstream's request, not the contract's. With `leave`, every
    other stream leaves after `LEAVE_AFTER` tokens."""
    return asyncio.run(
        _send(
            url,
            body,
            upstream=upstream,
            seconds=seconds,
            leave=leave,
            rate=rate,
            clock=clock,
            transport=transport,
        )
    )


def closes(log: str) -> dict[str, Close]:
    """The fake server's lines for answers closed early, by label, from its log. Compose may put
    the container's name before each line, and lines with no label are the load generator's."""
    found = {}
    for line in log.splitlines():
        if '"closed early"' not in line:
            continue
        fields = json.loads(line[line.index("{") :])
        if fields.get("label"):
            found[fields["label"]] = Close(fields["monotonic_ns"], fields["tokens_sent"])
    return found


def _ms(nanoseconds: float) -> float:
    return round(nanoseconds / 1e6, 3)


def _spread(values: Sequence[float], *, low: bool = False) -> dict[str, float | None]:
    """Percentiles of `values`, in milliseconds, nearest-rank, and the maximum; the minimum too
    with `low`. None when there are none."""
    keys = (["min"] if low else []) + [f"p{p:g}" for p in _PERCENTILES] + ["max"]
    if not values:
        return dict.fromkeys(keys)
    found = {f"p{p:g}": round(percentile(values, p), 3) for p in _PERCENTILES}
    ends = {"min": round(min(values), 3)} if low else {}
    return {**ends, **found, "max": round(max(values), 3)}


def summary(
    streams: Sequence[Stream],
    *,
    first_token_ms: float,
    token_gap_ms: float,
    seen: dict[str, Close] | None,
) -> dict[str, Any]:
    """What the probe saw, as a run's file records it. Token i is due `first_token_ms` +
    i x `token_gap_ms` after its request was sent. `seen` is the fake server's lines for answers
    closed early, by label, when the run went through it; None otherwise."""
    whole = [stream for stream in streams if stream.whole]
    gaps_ns: list[int] = []
    lateness, ends = [], []
    joined = 0
    for stream in whole:
        for index, (at, _) in enumerate(stream.tokens):
            lateness.append((at - stream.sent) / 1e6 - (first_token_ms + index * token_gap_ms))
            if index:
                gap = at - stream.tokens[index - 1][0]
                gaps_ns.append(gap)
                joined += gap < JOINED_NS
        ends.append((stream.done or 0) - stream.sent)
    gaps = [gap / 1e6 for gap in gaps_ns]
    bins: dict[str, int] = {}
    for gap in gaps_ns:
        key = str(gap // BIN_NS)
        bins[key] = bins.get(key, 0) + 1
    leaving = [stream for stream in streams if stream.leaves]
    left = [stream for stream in leaving if stream.left is not None]
    return {
        "rate_per_s": RATE,
        "leave_after": LEAVE_AFTER if seen is not None else None,
        "streams": len(streams),
        "failed": len(streams) - len(whole) - len(left),
        "timed": {
            "streams": len(whole),
            "gaps": len(gaps),
            "gap_ms": _spread(gaps),
            "lateness_ms": _spread(lateness, low=True),
            "end_ms": _spread([_ms(end) for end in ends]),
            "joined": round(joined / len(gaps), 4) if gaps else None,
            # Bin k counts the gaps from k x `bin_ms` up to the next bin.
            "gap_histogram": {"bin_ms": BIN_MS, "counts": dict(sorted(bins.items(), key=_bin))},
        },
        "leaves": None if seen is None else _leaves(left, seen),
    }


def _bin(item: tuple[str, int]) -> int:
    return int(item[0])


def _leaves(left: Sequence[Stream], seen: dict[str, Close]) -> dict[str, Any]:
    """How long each leave took to reach the fake server, and the tokens it made meanwhile."""
    stops, after = [], []
    for stream in left:
        close = seen.get(stream.label)
        if close is not None:
            stops.append(_ms(close.at - (stream.left or 0)))
            after.append(close.tokens_sent - len(stream.tokens))
    return {
        "left": len(left),
        "seen": len(stops),
        # A leave the fake server never saw: its backend read the answer to its end.
        "not_stopped": len(left) - len(stops),
        "stop_ms": _spread(stops),
        "tokens_after": {"max": max(after) if after else None},
    }
