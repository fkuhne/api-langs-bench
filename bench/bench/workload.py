"""The workloads the runner sends (spec/decisions/0018, spec/decisions/0026,
spec/decisions/0028)."""

import math
from dataclasses import dataclass, field, replace
from typing import Any

from bench.fake import FakeSettings

# The connections beyond the answers due open: one second of requests (spec/decisions/0028).
HEADROOM_S = 1

QUESTION = [{"role": "user", "content": "In one sentence, what is an LLM?"}]

# Where an upstream takes a chat request, and the model a backend asks it for by default
# (contract/README.md#the-upstream).
UPSTREAM_PATH = "/v1/chat/completions"
UPSTREAM_MODEL = "local"


def upstream_body(body: dict[str, Any], *, stream: bool) -> dict[str, Any]:
    """The request a backend's upstream client sends for `body`, so the same load can go straight
    to the upstream (contract/README.md#the-upstream)."""
    sent = {**body.get("parameters", {}), "model": UPSTREAM_MODEL, "messages": body["messages"]}
    if stream:
        sent |= {"stream": True, "stream_options": {"include_usage": True}}
    return sent


@dataclass(frozen=True)
class Workload:
    """The same request, sent at a fixed arrival rate to a backend whose fake has these settings."""

    name: str
    path: str
    body: dict[str, Any]
    settings: FakeSettings
    # When the fake is due to end each answer, in milliseconds.
    due_ms: int
    # Requests a second, for `duration_s`, after `warmup_s` at the same rate that isn't counted.
    rate: int
    duration_s: int
    warmup_s: int
    # The rates the runner sends it at, in requests a second, lowest first.
    rates: tuple[int, ...]
    method: str = field(default="POST")

    @property
    def connections(self) -> int:
        """The answers due open at once, plus one second of requests. No request then waits for
        a connection while the backend keeps its pace, and each connection waits about a second
        between answers, whatever their length: well within any server's idle timeout, such as
        uvicorn's 5 s (spec/decisions/0028)."""
        return math.ceil(self.rate * (self.due_ms / 1000 + HEADROOM_S))

    @property
    def label(self) -> str:
        """The workload and its load, for a run's name."""
        return f"{self.name}-{self.rate}rps"

    @property
    def streams(self) -> bool:
        """Whether it asks for streams: a backend's stream, or an upstream's request with
        `stream` set."""
        return self.path.endswith("/stream") or self.body.get("stream") is True

    @property
    def environment(self) -> dict[str, str]:
        """The fakes' settings this workload needs."""
        return self.settings.environment()

    def at(self, rate: int) -> Workload:
        """The same workload at another rate."""
        return replace(self, rate=rate)

    def alone(self) -> Workload:
        """The same load, as a backend sends it to its upstream, for a run of the upstream
        alone."""
        stream = self.path.endswith("/stream")
        return replace(self, path=UPSTREAM_PATH, body=upstream_body(self.body, stream=stream))

    def described(self) -> dict[str, Any]:
        """The workload, as a run's file records it."""
        return {
            "name": self.name,
            "method": self.method,
            "path": self.path,
            "body": self.body,
            "rate_per_s": self.rate,
            "duration_s": self.duration_s,
            "warmup_s": self.warmup_s,
            "connections": self.connections,
            "due_ms": self.due_ms,
            "settings": self.settings.environment(),
        }


@dataclass(frozen=True)
class OneAtATime:
    """The same request, sent again each time the last has ended: a closed loop, for an upstream
    whose own time is most of the answer's, such as a real model (spec/decisions/0026)."""

    name: str
    path: str
    body: dict[str, Any]
    # How many requests are measured, after `warmup_requests` that aren't counted.
    requests: int
    warmup_requests: int
    method: str = field(default="POST")

    @property
    def label(self) -> str:
        """The workload and its load, for a run's name."""
        return f"{self.name}-{self.requests}x1"

    @property
    def environment(self) -> dict[str, str]:
        """No fake's settings: the upstream is a real model."""
        return {}

    def alone(self) -> OneAtATime:
        """The same load, as a backend sends it to its upstream, for a run of the upstream
        alone."""
        stream = self.path.endswith("/stream")
        return replace(self, path=UPSTREAM_PATH, body=upstream_body(self.body, stream=stream))

    def described(self) -> dict[str, Any]:
        """The workload, as a run's file records it."""
        return {
            "name": self.name,
            "method": self.method,
            "path": self.path,
            "body": self.body,
            "requests": self.requests,
            "warmup_requests": self.warmup_requests,
            # One request at a time, each on a connection of its own.
            "connections": 1,
            "keepalive": False,
        }


type Load = Workload | OneAtATime

# The fakes' pace in every workload: the first token at 50 ms, then one every 10 ms.
PACE = FakeSettings(first_token_ms=50, token_gap_ms=10)
# The rates for answers of 20 tokens, in requests a second (spec/decisions/0028).
RATES_20 = (100, 200, 500, 1000, 2000)

# A stream of 20 tokens, due to end at 240 ms: about 24 open at once at 100 requests a second.
STREAM_20 = Workload(
    name="stream-20",
    path="/api/chat/stream",
    body={"messages": QUESTION, "parameters": {"max_tokens": 20}},
    settings=PACE,
    due_ms=240,
    rate=100,
    duration_s=30,
    warmup_s=10,
    rates=RATES_20,
)

# The same 20 tokens as a whole answer, which comes when its last token would have: at 240 ms.
WHOLE_20 = replace(STREAM_20, name="whole-20", path="/api/chat")

# A stream of 250 tokens at the same pace, due to end at 2,540 ms: about 100 to 2,540 open at once
# at its rates, for many open streams.
STREAM_LONG = replace(
    STREAM_20,
    name="stream-long",
    body={"messages": QUESTION, "parameters": {"max_tokens": 250}},
    due_ms=2540,
    rate=40,
    rates=(40, 100, 200, 400, 1000),
)

# Every workload sent at fixed rates, in the order the runner sends them.
WORKLOADS = (STREAM_20, WHOLE_20, STREAM_LONG)

# For llama.cpp: a stream of 20 tokens, the same work every time. A seed and a temperature of 0
# fix the model's choices, and Qwen's own switch turns its reasoning off, so the tokens are the
# answer (spec/decisions/0026).
LLAMA_20 = OneAtATime(
    name="llama-20",
    path="/api/chat/stream",
    body={
        "messages": QUESTION,
        "parameters": {
            "max_tokens": 20,
            "temperature": 0,
            "seed": 1,
            "chat_template_kwargs": {"enable_thinking": False},
        },
    },
    requests=30,
    warmup_requests=3,
)
