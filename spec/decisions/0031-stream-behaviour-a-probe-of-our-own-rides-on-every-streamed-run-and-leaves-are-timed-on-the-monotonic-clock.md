# 0031. Stream behaviour: a probe of our own rides on every streamed run, and leaves are timed on the monotonic clock

- Status: Accepted; its joined token superseded by [0032](0032-a-token-closer-than-1-ms-to-the-one-before-counts-as-joined.md)
- Date: 2026-12-17

## Context

Plan step 3.3 measures how a backend streams (R9):
- the jitter it adds between tokens;
- whether it passes each token on at once or buffers them;
- how fast a client's leaving stops the upstream.

oha, the load generator, times each request's whole answer and its first byte, never each event ([0018](0018-the-first-runner-oha-as-the-load-generator-one-streamed-workload-and-runs-committed-as-json.md)). 0018 left "what reads each event of a stream" to this step. Records [0014](0014-the-python-backend-fresh-from-the-contract-on-uvicorn-standard-and-fastapis-sse.md) and [0016](0016-two-go-backends-net-http-and-gin-in-one-module.md) assumed that the fake stops within one token's gap when the client leaves, "measured under load in step 3.3". Until now, only each backend's own tests checked a client's leaving, at no load.

**The fake server already logs** each stream a client left early: its id, the tokens it sent, and the milliseconds since the answer started ([`server.go`](../../fake-server/internal/chat/server.go)). slog writes the line's time as `json.Marshal` writes a `time.Time`, with nanoseconds (`go doc log/slog.JSONHandler.Handle`, go1.27.3).

**A sketch on the development Mac,** on 2026-12-17, not saved as runs ([runner](../../docs/runner.md#a-sketch-on-2026-12-17)):
- **The probe:** a Python client that sent 10 streams a second, each on a new connection, and stamped each read. It ran against the fake server alone and through each backend, with and without oha's load, for 20 s per case.
- **No backend buffers by design.** The share of tokens that came in the same read as the one before was 0 to 0.9%, against 0.1 to 0.7% from the fake server alone.
- **The Mac's timers set the spread.** The gaps between tokens ran from 5.5 to 14.4 ms at p1 and p99 from the fake server alone, due every 10 ms. Two identical runs gave a p99 lateness of 40.5 and then 3.4 ms, while the medians stayed within 0.7 to 0.9 ms.
- **A core of its own didn't help the probe,** away from oha and the fake server.
- **Leaves were seen in under 1.1 ms at the median.** The fake server saw the client leave 0.16 to 1.08 ms after the probe closed its connection, at the median. At 1,000 a second, the Go servers' p99 reached 12 to 18 ms, and the fake made up to 6 more tokens.
- **The wall clock is unsafe across containers.** The VM's wall clock stepped by 101 and 115 ms in 2 of the 8 runs with leaving clients.
- **The monotonic clock is shared.** Six containers from two images read the same `CLOCK_MONOTONIC`, within 0.06 ms of each other. Linux's time namespaces don't touch the wall clock ([`time_namespaces(7)`](https://man7.org/linux/man-pages/man7/time_namespaces.7.html)), and Docker gave these containers none.
- **Matching by start time broke under load.** Matching each leave to the fake server's log line by when its answer started failed under Python's stalls: at 100 a second, some streams came 74 to 177 ms late, one request reached the fake server 160 ms after it was sent, and 6 of 190 pairs were wrong.

**What established tools measure:**
- **vLLM's serving benchmark** records one inter-token latency per chunk, pooled across requests, and reports its mean, median, p99 and standard deviation. Its TPOT is each request's mean gap ([`serve.py`, `endpoint_request_func.py`](https://github.com/vllm-project/vllm/tree/main/vllm/benchmarks), read 2026-12-17).
- **NVIDIA's GenAI-Perf** divides each gap by the tokens of the later response ([its page](https://docs.nvidia.com/deeplearning/triton-inference-server/user-guide/docs/perf_analyzer/genai-perf/README.html), read 2026-12-17). With one token per event, as the contract has, the two definitions give the same numbers.
- **Neither reads the contract's events.** vLLM reads OpenAI's `choices`.

## Decision

A probe of our own, in Python in the evaluation tool, times each event of a sample of streams, during every streamed run the runner makes. Through the fake server, half its streams leave after three tokens. The fake server logs, on the monotonic clock, when it saw each one leave.

**The probe** ([`probe.py`](../../bench/bench/probe.py)):
- **What it sends:** 10 streams a second, each on a new HTTP/1.1 connection, with httpx2.
- **How it stamps:** each read with `time.monotonic_ns()`, which reads `CLOCK_MONOTONIC` on Linux ([Python's `time`](https://docs.python.org/3/library/time.html), 3.15.3).
- **When a stream counts from:** when its request's headers go, once its connection is open, as httpx2's `trace` extension reports. oha's connections are kept from one request to the next, so they have no set-up to count.
- **How it reads:** the contract's events with the conformance suite's parser ([`sse.py`](../../bench/bench/sse.py)), and an upstream's chunks when the load goes straight to the fake server.
- **Where it runs:** in the runner's container, on the helper cores.

**Which streams:**
- **The runs:** every run of `stream-20` and `stream-long`, from the in-process fake and through the fake server, at every rate and in the ceiling search.
- **The rate:** the probe's 10 a second are taken out of the rate. oha sends the rest, so the backend gets the rate.
- **When:** the probe sends for oha's measured 30 s, which gives 300 streams a run.
- **Not through llama.cpp,** whose runs send one request at a time, at the model's pace.

**Leaving clients:**
- **Where:** through the fake server, and to it alone; every other probe stream leaves after its third token, which gives 150 a run.
- **The label:** the probe labels each of these streams with a `fake_label` parameter. A backend passes it on unchanged, like any parameter.
- **The log line:** the fake server's line for a stream closed early gains that label, and its `CLOCK_MONOTONIC` time, read with [`golang.org/x/sys/unix`](https://pkg.go.dev/golang.org/x/sys/unix) v0.51.0. Go's own `syscall` package points new code there (`go doc syscall`, go1.27.3).
- **The time to stop:** the fake server's time, less the probe's when it closed its connection.
- **The count:** the tokens the fake made after the client's last.
- **A leaving stream with no line** counts as not stopped.

**What it measures:**

| Measure | Definition |
|---|---|
| A gap | The time between one token and the next, one per token after the first, pooled across streams: vLLM's inter-token latency |
| A token's lateness | Its arrival after the request was sent, less its due time, as in the conformance suite's pace rule ([0017](0017-the-conformance-suite-pytest-that-drives-compose-and-a-pace-rule-from-the-machines-timers.md)) |
| A joined token | A token that came in the same read as the one before it |
| The time to stop | For a client that leaves: when the fake server saw it leave, less when the client closed its connection |
| The stream's end | Its `done` event, after the request was sent, to check the probe against oha's latency (0018) |

**What a run file keeps** (schema 7):
- **The gaps, the lateness and the stream's end:** p50, p90, p99, p99.9 and the maximum.
- **A histogram of the gaps,** in 0.1 ms bins.
- **The share of tokens joined.**
- **For leaves:** the time to stop at p50, p99 and the maximum; the most tokens made after leaving; and how many weren't stopped.
- **Not each event,** which would take about 1.9 MB per `stream-long` run (computed).

**What a backend adds is read beside the upstream alone,** at the same rate, as [0026](0026-runs-against-the-local-upstreams-the-upstream-alone-as-the-baseline.md) does for latency. Percentiles aren't subtracted.

## Alternatives considered

| Option | Why we didn't choose it |
|---|---|
| The probe in Go | A new program, with its own gates and image. The sketch gave no sign that Python's own timing was the limit: a core of its own didn't change the probe's tails. |
| Our own client for the whole load, in place of oha | It would have to send up to 8,000 requests a second, and everything checked with oha since step 1.6 would have to be checked again |
| k6 with xk6-sse | A community extension, "not maintained nor audited by Grafana Labs" ([k6's extensions](https://grafana.com/docs/k6/latest/extensions/explore/), read 2026-12-17). Its README documents no arrival time per event. JavaScript's `Date` counts whole milliseconds (unchecked). |
| vLLM's or GenAI-Perf's benchmark | They read OpenAI's chunks, not the contract's events |
| Separate stream-behaviour runs at a few rates per backend | About 30 minutes more per workload (computed), and each backend's ceiling must be known first |
| Without load only | Misses what 0014 and 0016 left to this step: the behaviour under load |
| A leave timed by the count of tokens alone | Coarse: one token is 10 ms. It's kept, beside the time. |
| A leave timed on the wall clock, which the log line already has | The VM's wall clock stepped by 101 and 115 ms in the sketch |
| Each leave matched to its log line by when its answer started | It broke under Python's stalls, in 6 of 190 pairs |
| The mean gap per request (vLLM's TPOT), or its standard deviation | The mean hides the jitter; the tails say more than a standard deviation |
| A token closer than 1 ms to the last counted as buffered | It depends on a threshold. Two tokens in one read are what a client sees as buffered. |
| Each event's time in the run file | About 1.9 MB per `stream-long` run, and hundreds of MB for a set (computed): too large for git |

## Consequences

- **R9 gets numbers at every rate the runner sends,** with no extra hours.
- **At the lowest rates, oha's own numbers rest on fewer requests:** 25% fewer at `stream-long`'s 40 a second, 10% fewer at `stream-20`'s 100.
- **Leaving streams cost each backend a new connection to the fake server:** an HTTP/1.1 answer cut short can't carry another. It's 5 a second, the same for every backend.
- **The fake server gains its first dependency,** `golang.org/x/sys`, pinned in a `go.sum`.
- **A streamed run's file grows by about 4 KB,** half of it the histogram: 10.1 KB for `stream-20` in a smoke run, against 3.4 to 6.8 kB before.
- **The work it creates:**
  - the probe and its tests;
  - the runner's part;
  - schema 7;
  - the fake server's log line, and its check in the conformance suite;
  - the notes in `docs/`;
  - one pass of the streamed workloads on the Mac, to check it.
- **The tails need the passes and native Linux.** On the Mac, the timing's tails vary too much from run to run ([0015](0015-keep-docker-and-take-the-reports-timing-numbers-from-native-linux.md)).

## Assumptions to verify

- [ ] The probe's own timing stays small beside what it measures, from the fake server alone, at every rate the runner sends it.
- [ ] Taking 10 a second out of oha's rate doesn't change a backend's ceiling.
- [ ] 150 streams of 20 tokens, and 150 leaves, a run are enough for a p99 that holds from pass to pass.
- [ ] Every container on one machine reads the same `CLOCK_MONOTONIC`: checked on the Mac, not yet on the report's machine.

## Sources

- R9, in [`requirements.md`](../requirements.md); the contract's [stream](../../contract/README.md#the-stream).
- The sketch's numbers: [runner](../../docs/runner.md#a-sketch-on-2026-12-17).
- vLLM's [`serve.py`](https://github.com/vllm-project/vllm/blob/main/vllm/benchmarks/serve.py) and [`endpoint_request_func.py`](https://github.com/vllm-project/vllm/blob/main/vllm/benchmarks/lib/endpoint_request_func.py), on its main branch; [GenAI-Perf's metrics](https://docs.nvidia.com/deeplearning/triton-inference-server/user-guide/docs/perf_analyzer/genai-perf/README.html). Both read 2026-12-17.
- [k6's extensions](https://grafana.com/docs/k6/latest/extensions/explore/) and [xk6-sse](https://github.com/phymbert/xk6-sse), read 2026-12-17.
- [`time_namespaces(7)`](https://man7.org/linux/man-pages/man7/time_namespaces.7.html), man-pages 6.20; [Python's `time`](https://docs.python.org/3/library/time.html), 3.15.3; both read 2026-12-17.
- `go doc log/slog.JSONHandler.Handle` and `go doc syscall`, go1.27.3; `golang.org/x/sys` v0.51.0, released 2026-12-02 (`go list -m -json`).

## Why it was superseded, in part

Its joined token, one that came in the same read as the one before, can't be seen through httpx2, which yields a piece for each HTTP chunk. [0032](0032-a-token-closer-than-1-ms-to-the-one-before-counts-as-joined.md) counts a gap under 1 ms instead.
