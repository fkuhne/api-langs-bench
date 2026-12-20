"""The probe: each event timed, leaves labelled, and what it saw summed up (spec/decisions/0031)."""

import asyncio
import json
from collections.abc import AsyncIterator, Sequence
from typing import Any

import httpx2
import pytest

from bench.probe import (
    BIN_MS,
    LEAVE_AFTER,
    RATE,
    Close,
    Stream,
    _one,
    closes,
    labelled,
    sample,
    summary,
)

MS = 1_000_000
URL = "http://backend:8000/api/chat/stream"
BODY = {"messages": [{"role": "user", "content": "Hi"}], "parameters": {"max_tokens": 20}}


def token(text: str) -> bytes:
    return f"event: token\ndata: {json.dumps({'content': text})}\n\n".encode()


DONE = b'event: done\ndata: {"model": "fake", "finish_reason": "stop", "usage": null}\n\n'


async def once(data: bytes) -> AsyncIterator[bytes]:
    """A body of one read, as a stream: a body given as bytes is taken as read already."""
    yield data


def chunk(delta: dict[str, Any]) -> bytes:
    return b"data: " + json.dumps({"choices": [{"delta": delta}]}).encode() + b"\n\n"


class Clock:
    """A clock the stream moves on: each read comes at the time it's sent with."""

    def __init__(self) -> None:
        self.now = 0
        self.reads = 0
        self.closed = False

    def __call__(self) -> int:
        return self.now

    def stream(self, reads: Sequence[tuple[float, bytes]]) -> AsyncIterator[bytes]:
        async def body() -> AsyncIterator[bytes]:
            try:
                for at_ms, data in reads:
                    self.now = round(at_ms * MS)
                    self.reads += 1
                    yield data
            finally:
                self.closed = True

        return body()


def one(
    reads: Sequence[tuple[float, bytes]] | Exception,
    *,
    leaves: bool = False,
    upstream: bool = False,
    status: int = 200,
) -> tuple[Stream, Clock]:
    clock = Clock()

    def answer(request: httpx2.Request) -> httpx2.Response:
        if isinstance(reads, Exception):
            raise reads
        return httpx2.Response(status, content=clock.stream(reads))

    async def go() -> Stream:
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(answer)) as client:
            return await _one(
                client, URL, BODY, label="probe-1", leaves=leaves, upstream=upstream, clock=clock
            )

    return asyncio.run(go()), clock


def test_each_token_is_stamped_with_its_read() -> None:
    stream, _ = one([(51, token("A")), (61.5, token("B") + token("C")), (80, DONE)])

    assert stream.status == 200
    assert stream.tokens == ((51 * MS, 1), (61.5 * MS, 2), (61.5 * MS, 2))
    assert (stream.done, stream.left, stream.error) == (80 * MS, None, None)
    assert stream.whole


def test_a_stream_counts_from_when_its_request_goes_on_an_open_connection() -> None:
    clock = Clock()

    class Traced(httpx2.MockTransport):
        """Opens a connection 3 ms long, then sends the request, as httpx2's own reports."""

        async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
            trace = request.extensions["trace"]
            await trace("connection.connect_tcp.started", {})
            clock.now = 3 * MS
            await trace("http11.send_request_headers.started", {})
            return await super().handle_async_request(request)

    def answer(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, content=clock.stream([(54, token("A")), (64, DONE)]))

    async def go() -> Stream:
        async with httpx2.AsyncClient(transport=Traced(answer)) as client:
            return await _one(
                client, URL, BODY, label="probe-1", leaves=False, upstream=False, clock=clock
            )

    stream = asyncio.run(go())

    assert (stream.sent, stream.tokens) == (3 * MS, ((54 * MS, 1),))


def test_an_upstreams_chunks_are_read_as_tokens() -> None:
    reads = [
        (50, chunk({"role": "assistant", "content": None}) + chunk({"content": "A"})),
        (60, chunk({"reasoning_content": "B"})),
        (70, chunk({"content": "C"}) + chunk({}) + b'data: {"choices": [], "usage": {}}\n\n'),
        (70, b"data: [DONE]\n\n"),
    ]

    stream, _ = one(reads, upstream=True)

    assert [read for _, read in stream.tokens] == [1, 2, 3]
    assert stream.done == 70 * MS
    assert stream.whole


def test_a_stream_that_leaves_closes_after_its_third_token() -> None:
    reads = [(50 + 10 * index, token(str(index))) for index in range(6)] + [(110, DONE)]

    stream, clock = one(reads, leaves=True)

    assert len(stream.tokens) == LEAVE_AFTER
    assert stream.left == 70 * MS
    assert (clock.reads, clock.closed) == (LEAVE_AFTER, True)
    assert not stream.whole


def test_an_error_event_fails_the_stream() -> None:
    error = b'event: error\ndata: {"status": 503, "detail": "down"}\n\n'

    stream, _ = one([(50, token("A")), (60, error)])

    assert (len(stream.tokens), stream.error) == (1, "error")
    assert not stream.whole


@pytest.mark.parametrize(
    ("reads", "status"),
    [
        (httpx2.ConnectError("refused"), 200),
        ([(50, b"id: 1\ndata: {}\n\n")], 200),
        ([(50, b"data: not json\n\n")], 200),
        ([(50, token("A"))], 200),
        ([(50, token("A")), (60, DONE)], 500),
        ([(60, DONE)], 200),
    ],
    ids=["refused", "not the contract", "not json", "cut short", "not a 200", "no tokens"],
)
def test_a_stream_that_isnt_whole_isnt_timed(
    reads: Sequence[tuple[float, bytes]] | Exception, status: int
) -> None:
    upstream = reads == [(50, b"data: not json\n\n")]

    stream, _ = one(reads, upstream=upstream, status=status)

    assert not stream.whole


def test_a_label_goes_where_each_target_reads_it() -> None:
    assert labelled(BODY, "probe-3", upstream=False) == {
        "messages": BODY["messages"],
        "parameters": {"max_tokens": 20, "fake_label": "probe-3"},
    }
    assert labelled({"max_tokens": 20}, "probe-3", upstream=True) == {
        "max_tokens": 20,
        "fake_label": "probe-3",
    }
    assert labelled({"messages": []}, "probe-3", upstream=False)["parameters"] == {
        "fake_label": "probe-3"
    }


def test_the_probe_sends_its_rate_and_every_other_stream_leaves() -> None:
    bodies: list[dict[str, Any]] = []

    def answer(request: httpx2.Request) -> httpx2.Response:
        bodies.append(json.loads(request.content))
        events = b"".join(token(str(index)) for index in range(5)) + DONE
        return httpx2.Response(200, content=once(events))

    streams = sample(
        URL,
        BODY,
        upstream=False,
        seconds=0.004,
        leave=True,
        rate=1000,
        transport=httpx2.MockTransport(answer),
    )

    assert [stream.label for stream in streams] == [f"probe-{index}" for index in range(4)]
    assert [stream.leaves for stream in streams] == [False, True, False, True]
    assert sorted(body["parameters"]["fake_label"] for body in bodies) == [
        f"probe-{index}" for index in range(4)
    ]
    assert [len(stream.tokens) for stream in streams] == [5, LEAVE_AFTER, 5, LEAVE_AFTER]
    assert all(stream.left for stream in streams[1::2])


def test_without_leaving_every_stream_is_read_to_its_end() -> None:
    def answer(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, content=once(token("A") + token("B") + DONE))

    streams = sample(
        URL,
        BODY,
        upstream=False,
        seconds=0.002,
        leave=False,
        rate=1000,
        transport=httpx2.MockTransport(answer),
    )

    assert [stream.whole for stream in streams] == [True, True]


LOG = "\n".join(
    [
        'fake-server-1  | {"time":"t","level":"INFO","msg":"listening","address":":8080"}',
        'fake-server-1  | {"msg":"closed early","id":"a","label":"probe-1","stream":true,'
        '"tokens_sent":4,"after_ms":71.2,"monotonic_ns":1000071200000}',
        '{"msg":"closed early","id":"b","label":"","stream":true,"tokens_sent":9,'
        '"after_ms":130.0,"monotonic_ns":1000130000000}',
        '{"msg":"closed early","id":"c","label":"probe-3","stream":true,"tokens_sent":3,'
        '"after_ms":70.5,"monotonic_ns":1000270500000}',
    ]
)


def test_the_fake_servers_closes_are_read_by_label() -> None:
    assert closes(LOG) == {
        "probe-1": Close(1_000_071_200_000, 4),
        "probe-3": Close(1_000_270_500_000, 3),
    }


def timed(sent_ms: float, *at_ms: float, reads: Sequence[int] = ()) -> Stream:
    """A whole stream sent at `sent_ms`, its tokens at `at_ms`, each in its own read unless
    `reads` says, and its end with the last."""
    numbers = reads or range(1, len(at_ms) + 1)
    tokens = tuple((round(at * MS), read) for at, read in zip(at_ms, numbers, strict=True))
    return Stream(f"probe-{sent_ms:g}", False, round(sent_ms * MS), 200, tokens, tokens[-1][0])


def test_the_gaps_lateness_and_joined_tokens_are_summed_up() -> None:
    streams = [
        timed(0, 51, 61, 71.05),
        # Its last two tokens came together, in two reads: a gap under 1 ms joins them.
        timed(100, 152, 172, 172.9),
        Stream("probe-left", True, 200 * MS, 200, ((250 * MS, 1),) * 3, left=251 * MS),
        Stream("probe-failed", False, 300 * MS, 500),
    ]

    found = summary(streams, first_token_ms=50, token_gap_ms=10, seen=None)

    assert (found["rate_per_s"], found["leave_after"], found["leaves"]) == (RATE, None, None)
    assert (found["streams"], found["failed"]) == (4, 1)
    timing = found["timed"]
    assert (timing["streams"], timing["gaps"], timing["joined"]) == (2, 4, 0.25)
    assert timing["gap_ms"] == {"p50": 10.0, "p90": 20.0, "p99": 20.0, "p99.9": 20.0, "max": 20.0}
    assert (timing["lateness_ms"]["min"], timing["lateness_ms"]["max"]) == (1.0, 12.0)
    assert timing["end_ms"]["p50"] == 71.05
    assert timing["gap_histogram"] == {"bin_ms": BIN_MS, "counts": {"9": 1, "100": 2, "200": 1}}


def test_each_leave_is_timed_from_the_fake_servers_close() -> None:
    def leaving(label: str, left_ms: float) -> Stream:
        return Stream(label, True, 0, 200, ((1, 1), (2, 2), (3, 3)), left=round(left_ms * MS))

    streams = [
        leaving("probe-1", 1_000_071),
        leaving("probe-3", 1_000_270),
        # Never seen: its backend read its answer to the end.
        leaving("probe-5", 1_000_470),
        Stream("probe-7", True, 0, 200, ((1, 1),), done=2),
    ]

    found = summary(streams, first_token_ms=50, token_gap_ms=10, seen=closes(LOG))

    assert found["leave_after"] == LEAVE_AFTER
    assert found["failed"] == 1
    assert found["leaves"] == {
        "left": 3,
        "seen": 2,
        "not_stopped": 1,
        "stop_ms": {"p50": 0.2, "p90": 0.5, "p99": 0.5, "p99.9": 0.5, "max": 0.5},
        "tokens_after": {"max": 1},
    }


def test_nothing_timed_reads_as_none() -> None:
    found = summary([], first_token_ms=50, token_gap_ms=10, seen={})

    assert found["timed"]["gap_ms"] == dict.fromkeys(["p50", "p90", "p99", "p99.9", "max"])
    assert found["timed"]["lateness_ms"]["min"] is None
    assert found["timed"]["joined"] is None
    assert found["leaves"]["stop_ms"]["max"] is None
    assert found["leaves"]["tokens_after"] == {"max": None}
