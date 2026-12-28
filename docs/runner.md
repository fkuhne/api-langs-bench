# The runner

The runner is what makes the benchmark's numbers. For each backend in turn, it starts the backend alone, has a load generator send it the same request at a fixed rate for 30 s, and saves what was measured in one file in [`runs/`](../runs/README.md). It sends three workloads, each at five rates, then searches for the highest rate the backend serves: its ceiling. It does so with the backend answering from the fake inside it, then through the fake server. At the end it prints a table for each upstream and workload. The words used here, such as run, pass, upstream, ceiling and p99, are explained in [the guide](README.md#the-words-used-here).

One command does it all:

```text
docker compose run --rm runner
```

By default it runs every backend from both fakes, with every workload, three times over: about 1,080 runs, in about 15 hours (computed for six backends). With three backends, one pass took 2 h 30 min on the Mac ([below](#a-check-of-the-workloads-on-2026-12-17)). Options may follow the command:
- `--upstream fake-server` runs from one upstream: `fake`, the fake inside each backend; `fake-server`; or `llama-cpp`. It may be given more than once. llama.cpp is run only when named, and must be started first, since it needs its model ([llama.cpp](llama-cpp.md));
- `--workload stream-long` runs one workload: `stream-20`, `whole-20` or `stream-long` ([below](#what-a-run-is)). It may be given more than once;
- `--backend go-gin` runs one backend; it may be given more than once;
- `--rate 100` sends only that rate, in requests a second, in place of each workload's own, and searches no ceiling; it may be given more than once;
- `--passes 1` runs everything once;
- `--resume`, alone, goes on with the last full run from where it stopped ([below](#stopping-and-resuming)).

Why it's built this way is in [0018](../spec/decisions/0018-the-first-runner-oha-as-the-load-generator-one-streamed-workload-and-runs-committed-as-json.md), [0020](../spec/decisions/0020-the-first-numbers-a-ladder-of-rates-under-provisional-limits-three-passes.md), [0026](../spec/decisions/0026-runs-against-the-local-upstreams-the-upstream-alone-as-the-baseline.md), [0027](../spec/decisions/0027-fairness-1-cpu-and-512-mib-each-helpers-on-other-cores-production-set-ups-without-request-logs.md) and [0028](../spec/decisions/0028-the-workloads-whole-streamed-and-long-streams-at-fixed-rates-and-a-ceiling-by-one-rule.md). How streams behave is in [Stream behaviour](#stream-behaviour); the resources a backend uses arrive later in Phase 3.

To make numbers on a machine, see [Making the numbers](#making-the-numbers). The numbers made so far are [the upstreams' numbers](#the-upstreams-numbers-on-2026-11-16-on-a-core-i7-12850hx) and, before them, [the first numbers](#the-first-numbers-on-2026-11-10-on-a-core-i7-12850hx). This runner's check on the Mac is [here](#a-check-of-the-workloads-on-2026-12-17).

## What a run is

A run is one workload sent to one target at one rate, once. The target is a backend answering from one upstream, or an upstream alone. For each run, the runner ([`runner.py`](../bench/bench/runner.py)):
1. stops the other backends;
2. starts the fake server, if the run goes through it, then the backend, each in a new container, with the workload's settings, and waits until they're ready;
3. reads the backend's and the upstream's limits and cores back from Docker;
4. measures how late the machine's timers wake, with the conformance suite's probe ([0015](../spec/decisions/0015-keep-docker-and-take-the-reports-timing-numbers-from-native-linux.md));
5. asks for one answer, and keeps its size in bytes, to tell a whole answer from a cut one;
6. sends the workload for 10 s, as a warm-up that isn't counted: 5 s until 2026-12-28 ([0039](../spec/decisions/0039-ten-seconds-of-warm-up-for-every-backend.md));
7. sends it for 30 s, and keeps what the load generator measured. In a streamed run, the [probe](#stream-behaviour) sends 10 of each second's requests beside it, and times each of their events;
8. through the fake server, reads the fake server's log, for when it saw each of the probe's leaving streams leave;
9. asks Docker whether the backend and the upstream are still running, and if not, whether their memory limit killed them; works out from two clocks whether the machine slept during the run; reads the load generator's cores and ports from its own process; and writes the run's file.

**The passes.** A pass runs one upstream after the other, and in each, one workload after the other. Each target in turn gets the workload's rates, lowest first, then the rates its [ceiling's search](#the-ceiling) chooses. The targets' order rotates from one pass to the next, so none always runs first. At the end, the runner prints a Markdown table for each upstream and workload: each number's median over the passes, and its range.

<a id="stopping-and-resuming"></a>**Stopping and resuming** ([0035](../spec/decisions/0035-a-stopped-full-run-goes-on-with-resume-from-what-its-own-files-say.md)). Ctrl-C stops a full run, and `docker compose run --rm runner --resume` goes on with it later: it makes the runs still missing, the one that was under way included, and ends with the tables of them all. It refuses if an image, a limit, the cores or the machine has changed since. Once a full run has ended, it only prints its tables again.

**The upstream alone.** Through the fake server or llama.cpp, each pass also sends the same load straight to the upstream, with no backend: the request a backend's own client sends it. That run is what the backends are compared with. Its ceiling is searched too, to show how far the fake server is from its own (R4). **The time a backend adds** is its median less the upstream's own, in the same pass and at the same rate ([0026](../spec/decisions/0026-runs-against-the-local-upstreams-the-upstream-alone-as-the-baseline.md)). The fake server's own lateness and the load generator's are in both runs, so they cancel out.

**The limits** ([0027](../spec/decisions/0027-fairness-1-cpu-and-512-mib-each-helpers-on-other-cores-production-set-ups-without-request-logs.md)):
- **Every backend's container gets 1 CPU of time and 512 MiB,** from `BACKEND_CPUS` and `BACKEND_MEMORY` in `.env`. The Go backends' garbage collector is told 10% less, 460 MiB, through `GOMEMLIMIT`, from `GO_MEMORY_LIMIT` ([0030](../spec/decisions/0030-the-go-backends-set-gomemlimit-10-under-their-memory-limit-from-a-setting-in-compose.md)). Under a 1-CPU limit, Go 1.27.3 sets `GOMAXPROCS` to 2, its minimum, against 4 without one (our run, 2026-11-10).
- **And 65,536 open files,** soft and hard, one for each connection, set in Compose: what Docker gives otherwise depends on the machine ([0029](../spec/decisions/0029-every-backend-may-open-65-536-files-set-in-compose.md)).
- **Cores of their own, when the machine names them.** `BACKEND_CPUSET` pins every backend to its cores, such as `2,3`. `HELPER_CPUSET` pins everything else that runs during a measurement to others, such as `0,1`: the runner and its load generator, the conformance suite, the fake server and llama.cpp. Both are empty by default, and then nothing is pinned.
- **The helpers have no other limit.**
- **Under Docker Desktop,** the cores are its VM's, not the machine's, so pinning guarantees less there.
- **How each backend runs inside its limits** is in [the backends' notes](backends.md#the-rule-they-all-follow).

At the end, every backend is left running with the settings `.env` gives. Like the conformance suite, the runner starts the backends through Docker's socket, which gives its container root on Docker's host.

**The workloads** ([`workload.py`](../bench/bench/workload.py), [0028](../spec/decisions/0028-the-workloads-whole-streamed-and-long-streams-at-fixed-rates-and-a-ceiling-by-one-rule.md)), each sent from both fakes, paced the same: the first token at 50 ms, then one every 10 ms.

| Name | Request | Due to end | Rates, requests a second | Answers open at once |
|---|---|---|---|---|
| `stream-20` | `POST /api/chat/stream`, 20 tokens | 240 ms | 100, 200, 500, 1,000, 2,000 | 24 to 480 |
| `whole-20` | `POST /api/chat`, 20 tokens | 240 ms: the whole answer comes when its last token would have ([0010](../spec/decisions/0010-the-contract-ai-bootstraps-chat-in-text-paced-fakes-and-openapi-3-2.md)) | 100, 200, 500, 1,000, 2,000 | 24 to 480 |
| `stream-long` | `POST /api/chat/stream`, 250 tokens | 2,540 ms | 40, 100, 200, 400, 1,000 | about 100 to 2,540 |

- **`stream-long` keeps `stream-20`'s pace,** so the two differ only in length. It's how many streams are held open at once.
- **The connections are sized to the rate:** the answers due open, plus one second of requests. Each connection then waits about a second between answers, whatever their length, under uvicorn's 5 s idle timeout. That's 124 connections at 100 a second of `stream-20`, 2,480 at 2,000, and 3,540 at 1,000 a second of `stream-long`. Why the idle timeout matters is [below](#what-the-ladder-rests-on).

**For llama.cpp,** another workload, `llama-20`: the same stream of 20 tokens, sent 30 times, one at a time, each when the last has ended, after 3 that aren't counted. A real model's own time is nearly all of the answer's, and it serves 4 requests at once, so a fixed rate would measure its queue. Each request carries a seed, a temperature of 0 and reasoning off, so the model makes the same 20 tokens every time. Each goes on a new connection, since llama.cpp closes its connection after a stream ([0026](../spec/decisions/0026-runs-against-the-local-upstreams-the-upstream-alone-as-the-baseline.md)).

**The load generator** is [oha](https://github.com/hatoo/oha) 1.16.0, run inside the runner's container, on Compose's network ([`oha.py`](../bench/bench/oha.py)):
- **Open-loop:** `-q 100` sets the arrival rate, whatever the backend does. `--latency-correction` counts each request's latency from when it was due to be sent, not from when it went.
- **`-w`** waits for the requests still open after 30 s.
- **`-t 30s`** counts a request with no answer after 30 s as an error.
- **Open files:** the runner's container may open 65,536, one for each connection.
- **Source ports:** the runner's container takes its connections' ports from 1,024 to 65,535, and may reuse one whose last connection is still in TIME-WAIT, set in Compose for its own network namespace only. Without them it ran out of ports past 4,375 requests a second ([below](#what-building-it-taught)).

## The ceiling

A target's ceiling is the highest rate it serves, by one rule ([`ceiling.py`](../bench/bench/ceiling.py), [0028](../spec/decisions/0028-the-workloads-whole-streamed-and-long-streams-at-fixed-rates-and-a-ceiling-by-one-rule.md)). A rate is **served** when:
- the load generator sent 99% of the requests due;
- every answer was a 200, and whole;
- the median answer ended within 10 ms of its due time: by 250 ms for `stream-20` and `whole-20`, and by 2,550 ms for `stream-long`.

It's measured against the fakes' timetable, not against a run of the upstream alone. The fake server's own lateness then costs every backend the same, and the search's rates need no run of the upstream alone.

**The search,** in each pass, for each target and workload:
1. the workload's rates run, lowest first;
2. if every one was served, the rate doubles, to 8,000 a second at most. Served there too, the ceiling reads "8000 or more";
3. otherwise, the gap between the highest rate served and the lowest not served is halved, with a run at its middle, until it's 5% of the lower rate or less;
4. if the lowest rate isn't served, the ceiling reads "below" it, and nothing more is run.

The ceiling is the highest rate served below the lowest not served. For example, a backend that serves up to 1,234 `stream-20` requests a second is served at 100 to 1,000 and not at 2,000. It's then sent 1,500 and 1,250, not served, then 1,125, 1,187 and 1,218, served. The gap, 1,218 to 1,250, is within 5%, so its ceiling is 1,218, after 10 runs ([`test_ceiling.py`](../bench/tests/test_ceiling.py)). The runner prints each ceiling as it's found, such as `pass 1, go-gin-fake, stream-20: ceiling 1218 requests a second`.

A search's run is made like any other: a fresh container, 10 s of warm-up, 30 s measured, and its own file.

## Stream behaviour

Plan step 3.3 measures how a backend streams: the jitter it adds between tokens, whether it passes each token on at once or buffers them, and how fast a client's leaving stops the upstream (R9, [0031](../spec/decisions/0031-stream-behaviour-a-probe-of-our-own-rides-on-every-streamed-run-and-leaves-are-timed-on-the-monotonic-clock.md)). oha times each answer whole, never each event, so a probe of the evaluation tool's own does, beside oha's load ([`probe.py`](../bench/bench/probe.py)).

**When it runs:**
- **In every run of `stream-20` and `stream-long`,** from either fake, at every rate, the search's among them, when the rate is 20 a second or more.
- **It shares the rate.** It sends 10 streams a second, and oha the rest: at 100 a second, oha sends 90. So the backend gets the rate.
- **When:** for oha's 30 s, from the runner's container, on the helper cores. That's 300 streams a run.
- **Not through llama.cpp,** whose runs send one request at a time.

**How it sends:**
- **A new connection for each stream,** with httpx2, so a stream that leaves closes its connection at once.
- **Each read is stamped** with the monotonic clock, `CLOCK_MONOTONIC`.
- **A stream counts from when its request's headers go,** once its connection is open, as httpx2's `trace` extension reports. Its lateness then leaves out the connection's set-up, which oha's connections, kept from one request to the next, don't have.
- **It reads the contract's events** with the conformance suite's strict parser ([`sse.py`](../bench/bench/sse.py)), or, to the fake server alone, its chunks.

**Leaving clients:**
- **Where:** through the fake server, and to it alone, every other stream leaves after its third token: 150 a run.
- **The label:** each carries a `fake_label`, which a backend passes on like any parameter.
- **After the run,** the runner reads the fake server's log. Its line for each stream closed early has the label, and when it saw the client leave, on the same monotonic clock ([fake server](fake-server.md#how-its-built)).

**What it records,** under `stream` in the run's file, from the streams that came whole and weren't to leave. A percentile is nearest-rank, as the conformance suite's:

| Field | What |
|---|---|
| `rate_per_s`, `leave_after` | 10, and 3 through the fake server or null |
| `streams`, `failed` | Streams sent, and those that didn't come whole or leave as asked: a failure, an `error` event, a cut |
| `timed.streams`, `timed.gaps` | The whole streams timed, and their gaps: 19 a stream of 20 tokens |
| `timed.gap_ms` | The time between one token and the next, one per token after the first, pooled over the streams: vLLM's inter-token latency. p50, p90, p99, p99.9 and the maximum |
| `timed.lateness_ms` | Each token's arrival after its request went, less its due time, as in the conformance suite's pace rule. The minimum too: a token early by the timetable is below 0 |
| `timed.end_ms` | When each stream's `done` came, after its request went, to compare with oha's latency |
| `timed.joined` | The share of tokens that came less than 1 ms after the one before, a tenth of the fakes' gap ([0032](../spec/decisions/0032-a-token-closer-than-1-ms-to-the-one-before-counts-as-joined.md)): a backend that buffers, or one that fell behind and caught up |
| `timed.gap_histogram` | Every gap, counted in bins of 0.1 ms: bin 100 holds the gaps from 10.0 ms to just under 10.1 |
| `leaves.left`, `leaves.seen`, `leaves.not_stopped` | Through the fake server: the streams that left, those whose leave its log shows, and those it never saw, which its backend read to the end |
| `leaves.stop_ms` | How long after the client closed its connection the fake server saw it leave |
| `leaves.tokens_after.max` | The most tokens the fake server had sent past the client's last token, when it saw the client leave. It counts those still on their way when the client left |

**What a backend adds** is read beside the same run of the upstream alone, as for latency ([0026](../spec/decisions/0026-runs-against-the-local-upstreams-the-upstream-alone-as-the-baseline.md)): the upstream alone's row holds the fake server's own lateness, and the probe's. Its percentiles aren't subtracted.

**What it adds to a run's file:** about 4 KB, of which the histogram is 2 KB. A file of `stream-20` was 10.1 KB in a smoke run, against 3.4 to 6.8 kB before.

### The check, on 2026-12-17

One pass of the streamed workloads with the probe, on the development Mac named above, from commit `d763e2a`:

```text
BACKEND_CPUSET=2,3 HELPER_CPUSET=0,1 caffeinate -i -s docker compose run --rm runner --passes 1 --workload stream-20 --workload stream-long
```

**The runs:** 125, from `runs/20261217T230302Z-python-fastapi-fake-stream-20-100rps.json` to `runs/20261218T004459Z-fake-server-alone-stream-long-812rps.json`, from 23:03:02 to 00:44:59 UTC, 2,192,071 bytes. None was slept through.

**How the Mac was:**
- **On battery** at the start, at 77%.
- **Without `caffeinate` for a few minutes** after 23:07, when the shell that started the run ended. The runner went on in its container.

**Leaving clients, through the fake server,** at the rates each target served:

| Target | Seen after, median | Seen after, p99 | Not stopped, of 150 | Most tokens past the client's last |
|---|---|---|---|---|
| The fake server alone | 0.12 to 0.42 ms | 0.61 to 9.2 ms | 0 | 3 |
| `net/http` | 0.17 to 0.57 ms | 0.89 to 23.9 ms | 0 | 4 |
| Gin | 0.19 to 0.48 ms | 0.90 to 103 ms | 0, but 23 at `stream-20`'s 1,000/s | 15 |
| Python, `stream-20` at 100 and 200/s | 0.74 and 0.86 ms | 119 and 102 ms | 15 and 6 | 15 and 14 |

Through the fake server, Python served no rate of `stream-long`. There, the fake server saw its clients leave 338 to 541 ms after they had, at the median, and made up to 240 more tokens.

**The gaps between tokens,** at `stream-20` through the fake server, at the rates served up to 1,000/s:

| Target | Gap p50 | Gap p99 |
|---|---|---|
| The fake server alone | 9.98 to 10.01 ms | 11.4 to 18.3 ms |
| `net/http` | 9.99 to 10.06 ms | 11.2 to 12.6 ms |
| Gin | 9.60 to 10.07 ms | 11.3 to 58.3 ms |
| Python, 100 and 200/s | 9.95 ms | 31.0 and 21.7 ms |

**What the check found:**
- **Go passes on a leave within a millisecond** at the median, as fast as the fake server sees its own clients leave. Its tail grows near its ceiling.
- **Python leaves some streams running.** At 100/s, 15 of its 150 leaving streams were read to their end, and others stopped up to 119 ms late.
- **The joined share can't see buffering.** It read 0.0 in every run, even where the median gap was 0.02 ms, with tokens piling up. httpx2 hands the probe one piece for each HTTP chunk, not for each read from the socket, and every backend writes each event as a chunk of its own. The sketch read the socket itself. So a token now counts as joined when it comes less than 1 ms after the one before ([0032](../spec/decisions/0032-a-token-closer-than-1-ms-to-the-one-before-counts-as-joined.md)). Read that way from each run's histogram, tokens pile up as a target nears its ceiling. Through the fake server at `stream-20`, Gin joined 0.2% of its tokens at 100 and 200/s, 2.4% at 500/s and 27% at 1,000/s, where the fake server alone joined 1.7%. `net/http` stayed at 0 to 0.04% up to 1,000/s, and 7.7% at 2,000/s. Python joined 0.3% or less, and none past its ceiling: its tokens come late, but spaced.
- **The ceilings moved both ways** against the pass before the probe. `net/http` from its in-process fake fell from 3,500 to 968 at `stream-20`, and through the fake server rose from 1,937 to 2,500. The runs that fell had a token's p99 lateness of seconds at single rates, during the minutes without `caffeinate`. Whether the probe's 10 a second moves a ceiling isn't settled by one pass on this Mac.

### A sketch, on 2026-12-17

Before the probe was built, a sketch of it picked how. It's not a set of runs: nothing was saved in `runs/`.

**How it was done:**
- **The machine:** the development Mac named above, from 19:58 to 20:08 UTC. The load average was 2.5 to 4.6, from outside Docker.
- **The services:** the fake server and the backends, started with `stream-20`'s pace, the backends through the fake server, with `BACKEND_CPUSET=2,3` and `HELPER_CPUSET=0,1`.
- **The probe:** a Python script in the runner's image, on Compose's network. It sent 10 streams of 20 tokens a second for 20 s, each on a new HTTP/1.1 connection, and stamped each read with the monotonic clock. Its first second was left out as its warm-up, which leaves 190 streams a case.
- **The load:** oha, started 5 s before the probe, in the same container, with the runner's flags.
- **Leaving clients:** in a second set of cases, every stream left after its third token. The fake server's lines for answers closed early were then matched to the streams.
- **The script wasn't kept;** the probe built from it replaces it.

**What it measured**, with tokens due every 10 ms:
- **Late:** a token's arrival after the request was sent, less its due time.
- **Gaps:** the time between one token and the next.
- **Joined:** the share of tokens that came in the same read as the one before.
- **The leave columns:** how long after the probe closed its connection the fake server saw it, and the most tokens the fake made after the client's last.

| Case | Late, median / p99 | Gaps, p1 to p99 | Joined | Leave seen after, median / p99 | More tokens, at most |
|---|---|---|---|---|---|
| The fake server alone, no load | 1.3 / 6.6 ms | 5.5 to 14.4 ms | 0.1% | 0.24 / 0.85 ms | 0 |
| The fake server alone, at 2,000/s | 0.9 / 18.1 ms | 4.4 to 12.1 ms | 0.7% | 0.19 / 3.5 ms | 1 |
| `net/http`, no load | 2.1 / 9.3 ms | 6.0 to 13.3 ms | 0.3% | 0.53 / 4.9 ms | 2 |
| `net/http`, at 1,000/s | 1.0 / 5.7 ms | 6.5 to 13.4 ms | 0.1% | 0.17 / 17.6 ms | 6 |
| Gin, no load | 2.2 / 5.1 ms | 8.1 to 11.8 ms | 0.1% | 0.37 / 2.7 ms | 1 |
| Gin, at 1,000/s | 1.0 / 24.3 ms | 1.2 to 14.0 ms | 0.9% | 0.16 / 12.1 ms | 5 |
| Python, no load | 4.0 / 22.4 ms | 1.5 to 15.9 ms | 0.2% | 1.08 / 4.8 ms | 2 |
| Python, at 100/s | 1.9 / 63.6 ms | 4.5 to 12.6 ms | 0.0% | 0.28 / 1.1 ms, 184 of 190 matched | 0 |

**What it showed:**
- **No backend buffers by design.** Tokens joined about as often as from the fake server alone, and only after a late one.
- **The Mac's timers set the spread of the gaps,** even from the fake server alone. The tails don't repeat: with oha sending the fake server alone 2,000 a second, four runs gave a p99 lateness of 7.8, 18.1, 40.5 and 3.4 ms. The medians stayed within 0.7 to 0.9 ms. Two of those runs had the probe in a container of its own, on core 3, away from oha and the fake server: it changed nothing that showed.
- **Python's stalls show in its lateness.** At 100 a second, some streams' third token, due at 70 ms, came 74 to 177 ms late, and one request reached the fake server 160 ms after it was sent. Matching each leave to its log line by when its answer started then failed for 6 of 190 streams, so the probe labels each stream it will leave.
- **The wall clock can't time a leave across containers.** The VM's wall clock stepped against the monotonic clock by 101 ms in Gin's run with no load, and by 115 ms in Python's, each during one probe stream. The monotonic clock is the same in every container: six containers, from two images, read it within 0.06 ms of each other.

## Resources

Built in plan step 3.4 ([0034](../spec/decisions/0034-resources-read-from-dockers-api-in-every-run-and-a-short-command-for-start-up.md)). While the load is sent, the runner asks Docker ten times a second what the backend uses, and the upstream when it's a container of its own. It adds no running time. No healthcheck falls in a run: each one runs a process inside the container, and Python's costs about 180 ms of CPU.

**What a run's file holds,** under `resources`, for each container:

| Field | What it says |
|---|---|
| `reads`, `seconds` | How many readings, and the time from the first to the last. A backend killed during the run has fewer |
| `memory_bytes.first`, `.median`, `.max` | The memory in use, counted as `docker stats` does: without the file cache the kernel would drop first. A spike between two readings is missed |
| `memory_bytes.max_by_kind` | What the highest was made of: `anon`, the process's own memory; `file`, files' pages in use; `sock`, sockets' buffers; and `rest`, the kernel's other structures |
| `cpu.seconds`, `.user_s`, `.system_s` | The CPU time used, and its split between the program and the kernel working for it |
| `cpu.cpus` | The CPUs used on average: 1 is one CPU busy throughout, a backend's limit |
| `cpu.ms_per_request` | The CPU time over the answers given, the probe's included |
| `cpu.periods`, `.throttled_periods`, `.throttled_s` | The 100 ms periods in which the container ran, those in which it used its share up and was held back until the next, and for how long, over all its threads. 0 without a limit |

**Start-up, idle memory and image size** don't depend on the load, so `docker compose run --rm footprint` measures them apart: [backends](backends.md#start-up-idle-memory-and-image-size).

### The check, on 2026-12-27

13 runs and one of `footprint`, on the Mac below, each run once. They check the measuring; they aren't results. `stream-20` ran through the fake server at 200 and at 100 a second, and for Python also from its in-process fake at 50, 100 and 200. Then `whole-20` went to `net/http` at 7,250 a second, a rate that had filled its memory before.

| `stream-20` | At | p50, ms | CPUs used | CPU a request, ms | Held back, % of periods | Highest memory, MiB |
|---|---|---|---|---|---|---|
| Python, through the fake server | 100/s | 243.5 | 0.52 | 5.27 | 0 | 51.7 |
| | 200/s, not kept | 265.5 | 0.86 | 4.86 | 21.5 | 71.9 |
| `net/http`, through the fake server | 100/s | 241.6 | 0.28 | 2.85 | 0 | 12.1 |
| | 200/s | 241.9 | 0.45 | 2.26 | 0 | 20.6 |
| Gin, through the fake server | 100/s | 241.7 | 0.28 | 2.80 | 0 | 14.3 |
| | 200/s | 244.9 | 0.49 | 2.49 | 0.3 | 23.6 |
| The fake server alone, no limit | 100/s | 241.0 | 0.17 | 1.67 | n/a | 10.0 |
| | 200/s | 241.0 | 0.25 | 1.26 | n/a | 15.8 |
| Python, from its in-process fake | 50/s | 244.0 | 0.40 | 8.07 | 0 | 47.4 |
| | 100/s | 245.5 | 0.62 | 6.26 | 0 | 48.9 |
| | 200/s | 243.9 | 0.62 | 3.15 | 0 | 51.2 |

**It agrees with `docker stats`,** which read every 2 s beside the four runs at 200 a second:

| | CPU: `docker stats`, mean | CPU: the run's file | Highest memory, MiB: `docker stats` | The run's file |
|---|---|---|---|---|
| Python | 82.8% | 85.6% | 71.7 | 71.9 |
| `net/http` | 49.0% | 44.8% | 20.4 | 20.6 |
| Gin | 49.5% | 49.2% | 23.6 | 23.6 |
| The fake server alone | 22.7% | 25.0% | 15.8 | 15.8 |

**What it showed:**
- **A request's CPU time depends on the rate.** Python's, from its in-process fake, fell from 8.07 ms at 50 a second to 3.15 ms at 200. Compare backends at the same rate only. Why it falls isn't checked: a busier server may do more each time it wakes, or macOS may give the VM faster cores.
- **On this Mac it doesn't repeat well either.** At 100 a second Python took 5.27 ms through the fake server and 6.26 ms from its in-process fake, though the first is more work.
- **At 100 a second through the fake server, Python took 1.8 times the CPU of either Go server,** one run each.
- **What fills a Go server's container: the kernel's memory, on top of Go's.** At 7,250 a second, `net/http` was killed 12.8 s into the load. At its highest, 514.7 MiB, 454.0 were the process's own, within its `GOMEMLIMIT` of 460. Sockets' buffers took 25.9, and the kernel's other structures 34.9: 60.8 together, where the limit leaves 52. It used 0.99 of its CPU, and was held back in 98% of periods. That's one run.
- **Python at 200 a second through the fake server fell behind with CPU to spare on average:** 0.86 used, but held back in 21.5% of periods. `docker stats` showed its CPU swing between 60% and 105% during the load, so an average alone hides a backend at its limit.

**How it ran:**
- **Machine:** an Apple M3 with 8 cores and 8 GB, on macOS 14.3, on power; Docker 29.5.2 in Colima's VM, with 4 CPUs and 5 GiB. The backends ran on cores 2 and 3, the helpers on 0 and 1.
- **Commands:** with `BACKEND_CPUSET=2,3` and `HELPER_CPUSET=0,1`,
  - `docker compose run --rm runner --upstream fake-server --workload stream-20 --rate 200 --passes 1`, then the same at `--rate 100`;
  - `… --upstream fake --workload stream-20 --rate 50 --rate 100 --rate 200 --backend python-fastapi --passes 1`;
  - `… --upstream fake-server --workload whole-20 --rate 7250 --backend go-nethttp --passes 1`.
- **Files:** schema 9, all with `"dirty": false`: `runs/20261227T195452Z-python-fastapi-fake-server-stream-20-200rps.json` to `runs/20261227T200726Z-fake-server-alone-whole-20-7250rps.json`. The four at 200 a second through the fake server are from commit `77287e9`, whose files lack `resources`' `seconds`; the other nine are from `e9b23a6`.
- **Left out:** three runs at 7,250 a second, deleted before they were committed. The code of `77287e9` spread a killed backend's CPU over the whole 30 s; `e9b23a6` fixed it, and `net/http` ran again. In them, Gin was killed during its warm-up, so it has no numbers.

## A run's file

`runs/<the start, in UTC>-<the target>-<the workload>-<the load>.json`, written once and never edited. The target is the backend and its upstream, such as `go-gin-fake-server`, or an upstream alone, such as `fake-server-alone`. The workload is its name, such as `stream-long`. The load is a rate, such as `500rps`, or `30x1` for 30 requests one at a time. It holds:

| Field | What |
|---|---|
| `schema` | 11. Runs made before Node.js joined are 10: without `backend.runtime_options`. Runs made before `--resume`, on 2026-12-27, are 9: without `campaign`. Runs made before that day are 8: without `resources`, and with a healthcheck inside most of them. Runs made before 2026-12-20 are 7: their `timed.joined` counts tokens in the same read, which reads 0 ([0032](../spec/decisions/0032-a-token-closer-than-1-ms-to-the-one-before-counts-as-joined.md)); their histograms give the gaps under 1 ms. Runs made before 2026-12-17's probe are 6: without `stream`, and oha sent the whole rate. Runs made before 2026-12-17's `GOMEMLIMIT` are 5: without `go_memory_limit`, and the Go backends ran without the limit. Runs made before plan step 3.2, on 2026-12-15, are 4: without the open files, the workload in their names, `rate_from`, `stopped`, `asleep_s`, or the load generator's ports. Runs made before plan step 3.1, on 2026-11-16, are 3: without the cores. Runs made before 2026-11-13 are 2: no upstream in their names, and `upstream` as a word. The first three, of plan step 1.6, are 1: no limits, no pass, and no rate in their names |
| `campaign` | The full run it's part of: its `id`, the time it started, and the `options` it was asked with, which `--resume` reads |
| `pass` | Which pass the run belongs to |
| `target` | What the load was sent to, as in the file's name |
| `backend` | The Compose service, its image's ID, and its limits as Docker holds it to them: CPUs and bytes of memory, 0 for none; its cores, null when it isn't pinned; and the files it may open, soft and hard, null when it takes Docker's default; and `go_memory_limit`, Go's soft memory limit from the container's settings, such as `460MiB`, null for any other backend; and `runtime_options`, the options another runtime was given, such as Node.js's `--max-old-space-size-percentage=75` or Java's `-XX:MaxRAMPercentage=60 -XX:+ExitOnOutOfMemoryError`, null for a backend without any. And `stopped`: null while it ran to the end of the load; otherwise its exit code, and whether its memory limit killed it. Null when the load went straight to the upstream |
| `upstream` | Its name, `fake`, `fake-server` or `llama-cpp`, its image's ID, its limits and whether it stopped, as for the backend. The in-process fake has none of them: it's part of the backend |
| `workload` | Its name, the request, the rate, the time each answer is due to end, the durations, the connections, and the fake's settings; or, one at a time, the count of requests |
| `asleep_s` | How long the machine slept during the run, in seconds: how far the wall clock ran ahead of the monotonic clock, which stops while a machine sleeps. A run with 1 s or more is made again, up to three times, and left out of the tables |
| `rate_from` | Where the rate came from: `workload`, one of the workload's own; `search`, one the ceiling's search chose; or `--rate`, one asked for, when no ceiling is searched |
| `load_generator` | oha's version, its whole command, the cores it could run on, and how its connections take their ports: `tcp_tw_reuse` and `local_ports`, from the runner's own process |
| `repository` | The commit, and `dirty`: whether a tracked file differed from it |
| `machine` | Your description of the host, from `BENCH_MACHINE` in `.env`; Docker's version, OS, kernel, architecture, CPUs and memory; Compose's version; and the timer probe's median and p99 |
| `results` | oha's own share: in a streamed run, the rate less the probe's 10 a second. The requests sent and due, the rate reached, whether the load was kept (99% of the requests due were sent), the counts by status and by error, the bytes of every answer together, one whole answer's bytes, whether every answer was whole, the latency's p50, p95 and p99, and the time to the first byte |
| `oha` | oha's whole output |
| `stream` | What the probe saw, in a streamed run at 20 requests a second or more; null otherwise. [Stream behaviour](#stream-behaviour) says what each field means |

| `resources` | What the backend used while the load was sent, and the upstream when it's a container of its own; null for one there isn't, or one killed before the load. And `machine`: how busy all its CPUs were, from 0 to 1, and the share its host kept from it. [Resources](#resources) says what each field means |

**What the file doesn't hold:** each event's time. The probe keeps what it saw summed up. Timing numbers from a Mac never reach the report ([0015](../spec/decisions/0015-keep-docker-and-take-the-reports-timing-numbers-from-native-linux.md)).

## Reading a table of runs

The runner prints one table for each upstream and workload, with one row for each target at each of the workload's rates, or at each rate `--rate` asked for. The search's runs are left out of it, since each pass's rates differ:

| Column | What it says |
|---|---|
| Target | A backend, or the upstream alone |
| Load | How many requests a second the load generator started; or how many it sent one at a time |
| Runs | How many passes the row sums up |
| p50, ms | The median latency: half of the requests ended sooner. With several passes, it's the median of the passes' p50s, and their range in brackets |
| p99, ms | The latency 99 requests in 100 beat: the slow tail |
| First token p50, ms | The median time to the first piece of the answer, from when the request was sent |
| Added p50, ms | What the backend added to the whole answer over its upstream alone: its p50 less the upstream's, pass by pass |
| Added first token, ms | The same, for the first token |
| Requests | How many were sent, over all the passes |
| Not 200 | How many of them failed, or got another status than 200 |
| Kept the load | In how many passes the load generator sent at least 99% of the requests that were due |
| All answers whole | In how many passes every request got a 200 and a body of a whole answer's size |

Below it, unless `--rate` was given, a second table gives each target's [ceiling](#the-ceiling):

| Column | What it says |
|---|---|
| Ceiling, requests a second | The highest rate served: the passes' median, and their range in brackets. When a pass found no ceiling within its bounds, each pass's in turn, such as "8000 or more" or "below 100" |
| Answers open at it | The answers due open at once at the ceiling: its rate times the due time |
| p50 there, ms | The median latency in the run at the ceiling's rate, over the passes that found one |
| p99 there, ms | The same, for the p99 |
| Runs | How many runs the workload's rates and the search took, over all the passes |

How to read a row:
- **Every answer of `stream-20` and `whole-20` is due to end at 240 ms,** by the fake's timetable, and every stream's first token at 50 ms. So from the in-process fake, a p50 of 241.0 ms says the backend added 1.0 ms at the median. Every answer of `stream-long` is due at 2,540 ms.
- **From `whole-20`, the first byte is the whole answer's:** it comes at about 240 ms, not 50.
- **Through an upstream, read the "Added" columns.** The upstream is late by itself, and its row says by how much. A backend's `+1.1` says its median stream ended 1.1 ms after the upstream's own.
- **"n/a"** is a row with nothing to compare with: the upstream alone, or the in-process fake, which has no upstream. **"none"** is a comparison that can't be made: in that pass, the backend or the upstream didn't keep its load, or not every answer was whole.
- **A healthy row** has a p50 and a p99 just above its due time, nothing under "Not 200", its load kept and its answers whole in every pass.
- **A 200 isn't always an answer.** A stream answers 200 as soon as its request is valid. If its upstream then fails, the failure comes as an `error` event in a short body, sometimes within 2 ms. So before each run, the runner asks for one answer and keeps its size: both fakes answer the same request with the same bytes every time. A run's answers were all whole when every request got a 200 and the bytes add up. A real model's answers vary in size, so through llama.cpp only the statuses are checked ([0026](../spec/decisions/0026-runs-against-the-local-upstreams-the-upstream-alone-as-the-baseline.md)).
- **A row that didn't keep its load** is a backend past its ceiling. Requests waited in the load generator, so the latencies run to seconds, and the percentiles leave out the requests that were never sent. Such a row says "it can't serve this rate", and its figures say little more.
- **A backend that stopped during a run,** killed for going past its memory limit, fails the requests still open and every one after. The runner's line on the run says `THE BACKEND STOPPED (exit 137, out of memory)`, its file says the same under `stopped`, and the run isn't served. The next run starts it again. Killed during the warm-up, the backend's name no longer resolves, so oha fails too, and the line adds `OHA FAILED` with oha's error.
- **A run the machine slept through** says `THE MACHINE SLEPT FOR 1020.4 s`, say. It's made again, and left out of the tables.
- **A row can keep its load and still be past its ceiling.** The load generator has connections to spare, a second of requests beyond the answers due open. So a backend just past its ceiling gets every request, and they queue inside it instead. Its p50 then runs far past the upstream's, and its "Added" time measures that queue, not what each request costs. One example is Python at 200 a second through the fake server, +1,086.9 ms on 2026-11-16 ([below](#the-upstreams-numbers-on-2026-11-16-on-a-core-i7-12850hx)). So a rate is served only when its median ends close to its due time too ([the ceiling](#the-ceiling)).
- **The first token's time isn't corrected for waiting:** oha counts it from when a request was sent, not from when it was due ([0026](../spec/decisions/0026-runs-against-the-local-upstreams-the-upstream-alone-as-the-baseline.md)). Read it only in rows that kept their load.
- **A wide range in brackets** says the passes disagreed: something disturbed one of them, on the machine or in the backend.
- **The difference of two medians isn't the median of each request's difference.** It describes the typical request, and says nothing of the tail. Each event's own time is the probe's: see its table, below.

In a streamed workload, a second table gives what [the probe](#stream-behaviour) saw of each target's streams, at the same rates. Each number is the median over the passes, with their range:

| Column | What it says |
|---|---|
| Gap p50, p99, p99.9, ms | The time between one token and the next, due every 10 ms: the jitter, with the upstream alone's row as what the backend's is read against |
| Late p50, p99, ms | How late each token came, against the fakes' timetable, from when its request went |
| Joined, % | The share of tokens that came less than 1 ms after the one before: a backend that buffers, or one that fell behind and caught up |
| Leave seen p50, p99, ms | Through the fake server: how long after a client left the fake server saw it |
| Not stopped | Leaves the fake server never saw, over all the passes: their backend read the answer to its end |
| Most tokens past the client's last | The most tokens the fake server had sent past the client's last token when it saw the client leave, over all the passes |

Another table gives what each target [used](#resources), at the same rates. For the upstream alone, that's the upstream's own use:

| Column | What it says |
|---|---|
| CPUs used | On average, over the load. 1.00 is a backend's whole limit |
| CPU a request, ms | The CPU time of each answer. Compare it at the same rate only |
| Held back, % of periods | How often the CPU limit stopped the backend until the next 100 ms period; "none" without a limit |
| Memory, median and highest, MiB | As `docker stats` counts it, read ten times a second. A backend's limit is 512 |
| Of it, the process's own; Sockets' buffers | What the highest was made of. The rest is files and the kernel's own structures |

## The load generator, measured alone

Measured on 2026-11-09, before the runner was written (R4).

**The machine:**
- **Host:** an Apple M3 with 8 cores and 8 GB, on macOS 14.3.
- **Docker:** Docker 29.5.2 and Compose 5.5.1, in Colima's VM: aarch64, 4 CPUs, 5 GiB, Ubuntu 24.04.4.
- **Load:** only `go-nethttp` was running in Docker. oha ran from its own image, `ghcr.io/hatoo/oha:1.16.0`, on Compose's network, and shared the VM's 4 CPUs with the backend.

**Its ceiling.** Without a rate, against `go-nethttp`'s `/api/health`, over 50 connections for 5 s: 163,411 requests a second, all answered. That's 1,600 times the workload's rate. It's the pair's ceiling, not oha's alone, since the backend was answering.

```text
docker run --rm --network api-langs-bench_default ghcr.io/hatoo/oha:1.16.0 --no-tui -z 5s -c 50 http://go-nethttp:8000/api/health
```

**Its latency, against a time we know.** With the workload's settings, each stream is due to end at 240 ms. At 100 a second for 20 s, over 256 connections:

| | p50 | p95 | p99 | Max |
|---|---|---|---|---|
| oha's latency | 241.3 ms | 243.3 ms | 253.7 ms | 267.9 ms |

That's 1.3 ms late at the median. The conformance suite's own client, in Python, saw `net/http`'s streams 4.1 to 5.0 ms late at the median, one stream at a time ([conformance](conformance.md#measured-on-2026-11-09)). The two agree within this Mac's timer error, and the difference has a known cause: under load the VM's CPUs stay busy, and its timers wake closer to their time ([backends](backends.md#where-the-delay-comes-from)).

**Its percentiles match its own per-request times.** The same run, with `--db-url`, wrote each of the 2,000 requests to SQLite. Nearest-rank percentiles of those times, computed by us:

| | p50 | p95 | p99 |
|---|---|---|---|
| oha's JSON | 241.343 ms | 243.347 ms | 253.711 ms |
| From its per-request times | 241.343 ms | 243.330 ms | 253.653 ms |

Each request's time is its end less its due time, in every row.

**Its correction counts a request's wait.** With 10 connections on purpose, the backend can take about 41 streams a second, not 100. For 10 s:

| | Sent | p50 | p99 |
|---|---|---|---|
| `--latency-correction` | 420 of 1,000 due | 3,207.7 ms | 6,042.8 ms |
| Without it | 419 | 241.3 ms | 252.4 ms |

- Without the correction, oha reports what a closed-loop tool reports: every stream took 241 ms, and nothing looks wrong.
- With it, the queue shows.
- **But the requests still due when the time ends are never sent:** 580 of 1,000 here. So a run also records the requests due, and whether the rate was kept. A run whose rate wasn't kept has percentiles that leave out its worst requests.

**How evenly it sends.** From the same per-request times, at 100 a second:
- the gap between one request's due time and the next was 9.98 ms at the median, but from 0.001 to 27.5 ms;
- each request went 0.03 ms after its due time at the median, and 0.83 ms at most.

So oha's due times aren't a fixed grid. When its own timer wakes late, the next requests are due late too, then close together. On this Mac that's the VM's timers again. Whether it's tighter on native Linux is checked on the report's machine.

**The first byte is the first token.** In the runs below, oha's time to the first byte was 51.3 to 53.9 ms at the median, with the first token due at 50 ms. The headers alone come within about 2 ms ([conformance](conformance.md#measured-on-2026-11-09)). So oha's first byte seems to be the body's first byte, which here is the first token. That's from the numbers, unchecked in oha's code; plan step 2.4 needs it checked.

## The first runs, on 2026-11-09

One command, `docker compose run --rm runner`, with `BENCH_MACHINE` set. It took 128 s for the three backends. The machine is the one above; the host was busier than usual, with a load average near 3, and the timer probe shows it.

| Run | Sent | Statuses | p50 | p95 | p99 | Timers, median / p99 |
|---|---|---|---|---|---|---|
| [`20261110T022226Z-python-fastapi`](../runs/20261110T022226Z-python-fastapi.json) | 3,000 at 100.0/s | 200: 3,000 | 244.7 ms | 250.5 ms | 264.1 ms | 2.99 / 13.16 ms late |
| [`20261110T022306Z-go-nethttp`](../runs/20261110T022306Z-go-nethttp.json) | 3,000 at 100.0/s | 200: 3,000 | 241.5 ms | 243.2 ms | 248.0 ms | 2.88 / 11.06 ms late |
| [`20261110T022346Z-go-gin`](../runs/20261110T022346Z-go-gin.json) | 3,000 at 100.0/s | 200: 3,000 | 241.6 ms | 243.5 ms | 249.8 ms | 2.93 / 9.13 ms late |

- Every run kept its rate, with no error. Each is from commit `50c21fd`, with no tracked file changed.
- **These show the runner works. They aren't the first numbers,** which are plan step 1.8's: one run each, on a Mac, with no limits set, over 256 connections. Their files have `schema` 1.

**Disk:** each run's file is 5.2 to 5.3 kB. The runner's image is 138.4 MB compressed, against 128.6 MB for the conformance image. Docker's images take 29.52 GB in all, 0.5 GB more than before this step.

## What the ladder rests on

A quick ladder of rates on 2026-11-09 and 2026-11-10, on the same Mac, to see what plan step 1.8's choices rest on ([0020](../spec/decisions/0020-the-first-numbers-a-ladder-of-rates-under-provisional-limits-three-passes.md)). Each point is 10 s of the `stream-20` request, sent by oha from the runner's image over 2,048 connections, with the backend's CPU read once from `docker stats`. Nothing was saved as a run, so these are a sketch, not results.

| Backend | Rate | p50 | Backend's CPU |
|---|---|---|---|
| Python, FastAPI | 100/s | 245.0 ms | 53% of one CPU |
| Python, FastAPI | 1,500/s | 392.4 ms | 108% |
| Go, `net/http` | 100/s | 242.1 ms | 31% |
| Go, `net/http` | 4,000/s | 241.2 ms | 144% |
| Go, `net/http` | 8,000/s | 245.0 ms | 159% |
| Go, `net/http`, limited to 1 CPU | 4,000/s | 242.9 ms | 97% |

- **At 100 a second nothing separates the backends,** and a 1-CPU limit changes nothing. Higher rates do separate them.
- **Without a limit the comparison isn't equal:** Go took 1.6 CPUs, and Python's one process can't take more than one.

**Two traps in the load generator's set-up** looked like a backend's errors:

| Trap | What happened | What removed it |
|---|---|---|
| Open files | The container's limit is 1,024. With 2,048 connections, oha failed 1,033 requests with "Too many open files", at every rate from 500 a second, against every backend | `--ulimit nofile=65536`: no error at 500 to 8,000 a second against `net/http` |
| Idle connections | uvicorn closes a connection idle for 5 s, its default (`timeout_keep_alive`). With 2,048 connections at 250 a second, most sit idle: oha lost 717 of 3,750 requests, as "connection closed before message completed" and "connection error" | 128 connections, or keep-alive off: 3,750 answers of 200, no error. Go's server sets no idle timeout, so only Python showed it |

So the runner raises its open-files limit, and sizes its connections to the rate: every one is reused within about a second. Whether a server's idle timeout should be measured on purpose is plan step 3.1's question.

## A check of the ladder, on 2026-11-10

One pass, `docker compose run --rm runner --passes 1`, with `BENCH_MACHINE` set: 12 runs in 493 s. The machine is the Mac named above, with a load average near 3 from outside Docker; the timer probe read 1.9 to 2.9 ms late at the median. Every run records its backend's limits as 1 CPU and 536,870,912 bytes.

The table the runner printed:

| Backend | Rate | Runs | p50, ms | p99, ms | Requests | Not 200 | Kept the rate |
|---|---|---|---|---|---|---|---|
| `python-fastapi` | 100/s | 1 | 244.5 | 274.0 | 3000 | 0 | 1 of 1 |
| `python-fastapi` | 500/s | 1 | 242.4 | 550.6 | 15000 | 0 | 1 of 1 |
| `python-fastapi` | 1000/s | 1 | 5439.0 | 10148.6 | 20849 | 0 | 0 of 1 |
| `python-fastapi` | 2000/s | 1 | 479.4 | 3266.3 | 59999 | 36454 | 1 of 1 |
| `go-nethttp` | 100/s | 1 | 241.2 | 255.8 | 3000 | 0 | 1 of 1 |
| `go-nethttp` | 500/s | 1 | 241.2 | 259.7 | 15000 | 0 | 1 of 1 |
| `go-nethttp` | 1000/s | 1 | 241.4 | 292.8 | 30000 | 0 | 1 of 1 |
| `go-nethttp` | 2000/s | 1 | 242.2 | 388.5 | 59998 | 0 | 1 of 1 |
| `go-gin` | 100/s | 1 | 241.5 | 249.6 | 3000 | 0 | 1 of 1 |
| `go-gin` | 500/s | 1 | 241.2 | 256.2 | 15000 | 0 | 1 of 1 |
| `go-gin` | 1000/s | 1 | 241.6 | 279.6 | 30000 | 0 | 1 of 1 |
| `go-gin` | 2000/s | 1 | 242.1 | 349.0 | 59999 | 0 | 1 of 1 |

The runs are `runs/20261110T104652Z-python-fastapi-100rps.json` to `runs/20261110T105415Z-go-gin-2000rps.json`.

- **This checks the runner, and isn't the first numbers:** one pass, on a busy Mac. Each file says `"dirty": true`, because the runner's own code wasn't committed yet when they were made; it's the code of the commit that added them.
- **The load generator's traps are gone:** no "Too many open files", and no error at any rate a backend kept.
- **Python under 1 CPU ran out between 500 and 1,000 a second.** At 1,000 it answered 695 a second, and the queue in oha grew to a p50 of 5.4 s. At 2,000, 36,454 of 59,999 requests failed, nearly all as "connection error". Reading a failed run:
  - when the rate wasn't kept, the percentiles leave out the requests never sent;
  - when requests fail, the percentiles cover what oha timed, so a p50 of 479 ms beside 61% of failures says little.
- **Both Go servers kept every rate,** with a p50 within 2.2 ms of the 240 ms due.

## A check of the upstreams' runs, on 2026-11-13

Plan step 2.4's runner, checked on the development Mac before the owner's run ([0026](../spec/decisions/0026-runs-against-the-local-upstreams-the-upstream-alone-as-the-baseline.md)): an Apple M3 with 8 cores and 8 GB, on macOS 14.3; Docker 29.5.2 in Colima's VM, with 4 CPUs and 5 GiB. The host was busy, with a load average of 3 to 7; the timer probe read 2.0 to 3.3 ms late at the median. These check the runner, and aren't the step's numbers: one pass from the fakes, on a busy Mac, whose timing numbers are for development ([0015](../spec/decisions/0015-keep-docker-and-take-the-reports-timing-numbers-from-native-linux.md)).

**From both fakes,** `docker compose run --rm runner --passes 1`: 35 runs in 1,458 s, from `runs/20261113T194341Z-python-fastapi-fake-100rps.json` to `runs/20261113T200703Z-fake-server-alone-2000rps.json`. The tables the runner printed:

**From each backend's in-process fake**

| Target | Load | Runs | p50, ms | p99, ms | First token p50, ms | Added p50, ms | Added first token, ms | Requests | Not 200 | Kept the load | All answers whole |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `python-fastapi` | 100/s | 1 | 245.1 | 266.2 | 54.2 | n/a | n/a | 3000 | 0 | 1 of 1 | 1 of 1 |
| `python-fastapi` | 200/s | 1 | 243.7 | 251.4 | 53.1 | n/a | n/a | 6000 | 0 | 1 of 1 | 1 of 1 |
| `python-fastapi` | 500/s | 1 | 243.6 | 416.5 | 52.9 | n/a | n/a | 15000 | 0 | 1 of 1 | 1 of 1 |
| `python-fastapi` | 1000/s | 1 | 5192.8 | 9521.2 | 553.8 | n/a | n/a | 21583 | 0 | 0 of 1 | 1 of 1 |
| `python-fastapi` | 2000/s | 1 | 393.5 | 3091.4 | 126.0 | n/a | n/a | 59999 | 35027 | 1 of 1 | 0 of 1 |
| `go-nethttp` | 100/s | 1 | 241.3 | 247.4 | 51.2 | n/a | n/a | 3000 | 0 | 1 of 1 | 1 of 1 |
| `go-nethttp` | 200/s | 1 | 241.1 | 245.2 | 51.0 | n/a | n/a | 6000 | 0 | 1 of 1 | 1 of 1 |
| `go-nethttp` | 500/s | 1 | 241.2 | 251.6 | 51.1 | n/a | n/a | 15000 | 0 | 1 of 1 | 1 of 1 |
| `go-nethttp` | 1000/s | 1 | 241.5 | 262.6 | 51.4 | n/a | n/a | 30000 | 0 | 1 of 1 | 1 of 1 |
| `go-nethttp` | 2000/s | 1 | 242.6 | 277.5 | 52.3 | n/a | n/a | 59999 | 0 | 1 of 1 | 1 of 1 |
| `go-gin` | 100/s | 1 | 241.4 | 245.3 | 51.2 | n/a | n/a | 3000 | 0 | 1 of 1 | 1 of 1 |
| `go-gin` | 200/s | 1 | 241.1 | 247.6 | 51.0 | n/a | n/a | 6000 | 0 | 1 of 1 | 1 of 1 |
| `go-gin` | 500/s | 1 | 241.2 | 253.1 | 51.1 | n/a | n/a | 15000 | 0 | 1 of 1 | 1 of 1 |
| `go-gin` | 1000/s | 1 | 241.7 | 269.9 | 51.5 | n/a | n/a | 29999 | 0 | 1 of 1 | 1 of 1 |
| `go-gin` | 2000/s | 1 | 242.1 | 273.6 | 51.8 | n/a | n/a | 60000 | 0 | 1 of 1 | 1 of 1 |

**Through the fake server**

| Target | Load | Runs | p50, ms | p99, ms | First token p50, ms | Added p50, ms | Added first token, ms | Requests | Not 200 | Kept the load | All answers whole |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `fake-server alone` | 100/s | 1 | 241.1 | 245.6 | 51.1 | n/a | n/a | 3000 | 0 | 1 of 1 | 1 of 1 |
| `fake-server alone` | 200/s | 1 | 241.0 | 250.8 | 50.9 | n/a | n/a | 6000 | 0 | 1 of 1 | 1 of 1 |
| `fake-server alone` | 500/s | 1 | 241.0 | 247.4 | 50.9 | n/a | n/a | 15000 | 0 | 1 of 1 | 1 of 1 |
| `fake-server alone` | 1000/s | 1 | 241.0 | 250.9 | 51.0 | n/a | n/a | 29999 | 0 | 1 of 1 | 1 of 1 |
| `fake-server alone` | 2000/s | 1 | 241.2 | 254.8 | 51.1 | n/a | n/a | 60000 | 0 | 1 of 1 | 1 of 1 |
| `python-fastapi` | 100/s | 1 | 244.4 | 446.7 | 53.8 | +3.3 | +2.7 | 3000 | 0 | 1 of 1 | 1 of 1 |
| `python-fastapi` | 200/s | 1 | 243.0 | 273.6 | 52.6 | +2.0 | +1.7 | 6000 | 0 | 1 of 1 | 1 of 1 |
| `python-fastapi` | 500/s | 1 | 4440.5 | 7589.8 | 419.4 | none | none | 11688 | 0 | 0 of 1 | 1 of 1 |
| `python-fastapi` | 1000/s | 1 | 356.8 | 2383.5 | 307.2 | none | none | 30000 | 8068 | 1 of 1 | 0 of 1 |
| `python-fastapi` | 2000/s | 1 | 920.2 | 4721.6 | 617.8 | none | none | 54064 | 22242 | 0 of 1 | 0 of 1 |
| `go-nethttp` | 100/s | 1 | 241.8 | 249.7 | 51.7 | +0.6 | +0.6 | 3000 | 0 | 1 of 1 | 1 of 1 |
| `go-nethttp` | 200/s | 1 | 241.7 | 250.9 | 51.6 | +0.7 | +0.6 | 6000 | 0 | 1 of 1 | 1 of 1 |
| `go-nethttp` | 500/s | 1 | 241.3 | 253.9 | 51.3 | +0.3 | +0.4 | 15000 | 0 | 1 of 1 | 1 of 1 |
| `go-nethttp` | 1000/s | 1 | 241.5 | 251.7 | 51.4 | +0.4 | +0.4 | 29998 | 0 | 1 of 1 | 1 of 1 |
| `go-nethttp` | 2000/s | 1 | 241.4 | 253.5 | 51.3 | +0.2 | +0.3 | 59997 | 0 | 1 of 1 | 1 of 1 |
| `go-gin` | 100/s | 1 | 242.1 | 248.4 | 51.9 | +0.9 | +0.8 | 3000 | 0 | 1 of 1 | 1 of 1 |
| `go-gin` | 200/s | 1 | 241.9 | 252.4 | 51.7 | +0.9 | +0.8 | 6000 | 0 | 1 of 1 | 1 of 1 |
| `go-gin` | 500/s | 1 | 241.5 | 250.7 | 51.4 | +0.5 | +0.5 | 15000 | 0 | 1 of 1 | 1 of 1 |
| `go-gin` | 1000/s | 1 | 241.4 | 249.3 | 51.3 | +0.4 | +0.4 | 30000 | 0 | 1 of 1 | 1 of 1 |
| `go-gin` | 2000/s | 1 | 241.6 | 267.6 | 51.5 | +0.4 | +0.4 | 59999 | 0 | 1 of 1 | 1 of 1 |

**Through llama.cpp,** `docker compose run --rm runner --upstream llama-cpp`, its three passes: 12 runs in 188 s, ending with `runs/20261113T201042Z-go-nethttp-llama-cpp-30x1.json`.

**Through llama.cpp**

| Target | Load | Runs | p50, ms | p99, ms | First token p50, ms | Added p50, ms | Added first token, ms | Requests | Not 200 | Kept the load | All answers whole |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `llama-cpp alone` | 30, one at a time | 3 | 270.0 (260.8 to 286.3) | 306.0 (280.8 to 519.6) | 23.5 (23.0 to 24.6) | n/a | n/a | 90 | 0 | 3 of 3 | 3 of 3 |
| `python-fastapi` | 30, one at a time | 3 | 275.0 (266.8 to 279.9) | 362.5 (307.5 to 365.0) | 24.9 (24.0 to 25.8) | +6.0 (-11.3 to +9.9) | +1.9 (-0.6 to +2.3) | 90 | 0 | 3 of 3 | 3 of 3 |
| `go-nethttp` | 30, one at a time | 3 | 279.2 (275.3 to 323.2) | 396.9 (380.7 to 644.2) | 25.3 (24.4 to 27.2) | +5.2 (-7.1 to +62.4) | +1.8 (-0.3 to +4.2) | 90 | 0 | 3 of 3 | 3 of 3 |
| `go-gin` | 30, one at a time | 3 | 266.1 (264.5 to 334.9) | 409.2 (276.9 to 474.1) | 24.2 (23.7 to 28.6) | +5.3 (-5.6 to +48.6) | +1.2 (+0.2 to +4.0) | 90 | 0 | 3 of 3 | 3 of 3 |

What the runs show:
- **The fake server alone kept every rate to 2,000 a second,** with a p50 of 241.0 to 241.2 ms and every answer whole. On this Mac it isn't what limits a backend (R4).
- **Both Go servers added 0.2 to 0.9 ms over the fake server,** at every rate, with every answer whole: a little more at 100 and 200 a second than at 1,000 and 2,000. The first token's added time is nearly the same, so it's paid once, before the first token, not on every token.
- **Python added 3.3 ms at 100 a second and 2.0 ms at 200,** through the fake server. It didn't keep 500: it answered 390 a second, while from its in-process fake it kept 500. Calling an upstream costs it about a fifth of its ceiling here.
- **Through llama.cpp, a backend's cost doesn't show.** llama.cpp alone took 260.8 to 286.3 ms at the median from one pass to the next; the backends' added time ranged from -11.3 to +62.4 ms. The medians of the added time, +5.2 to +6.0 ms, are within that noise. The model does the same work every time: six requests with the same seed returned the same 20 tokens.
- **Each file says `"dirty": true`:** the runner's own code wasn't committed yet when they were made, as for the check of 2026-11-10. It's the code of commit `79c9e60`.
- **The files take 376 kB,** 4.7 to 17.6 kB each: the fake server alone has the largest, since its chunks are llama.cpp's.

What building it taught:
- **A 200 isn't always an answer.** In the first check of this runner, Python through the fake server at 2,000 a second had a p50 of 1.9 ms, and an "added" time of -239 ms. Its streams answered 200 at once, then ended with an `error` event when its upstream client couldn't keep up. So each run now keeps one whole answer's size, and says whether every answer was whole; no added time is worked out from a run that wasn't. Those first runs weren't committed.
- **llama.cpp closes its connection after every stream,** though its headers say keep-alive. oha then counted the next request on that connection as failed: 14 of 30, straight to llama.cpp, in the first try. One request at a time now goes on a new connection each time ([fake server](fake-server.md#how-its-built)).

## A check of the cores, on 2026-11-16

Plan step 3.1's cores, checked on the development Mac named above, with the host busy ([0027](../spec/decisions/0027-fairness-1-cpu-and-512-mib-each-helpers-on-other-cores-production-set-ups-without-request-logs.md)). The timer probe read 2.0 to 3.3 ms late at the median, and 3.7 to 10.4 ms at the p99. One pass at 100 and 2,000 a second, from a POSIX shell:

```text
BACKEND_CPUSET=2,3 HELPER_CPUSET=0,1 docker compose run --rm runner --passes 1 --rate 100 --rate 2000
```

14 runs in about 10 minutes, `runs/20261116T180057Z-python-fastapi-fake-100rps.json` to `runs/20261116T180956Z-fake-server-alone-2000rps.json`, 80,718 bytes. The tables the runner printed:

**From each backend's in-process fake**

| Target | Load | Runs | p50, ms | p99, ms | First token p50, ms | Added p50, ms | Added first token, ms | Requests | Not 200 | Kept the load | All answers whole |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `python-fastapi` | 100/s | 1 | 245.2 | 263.0 | 54.3 | n/a | n/a | 3000 | 0 | 1 of 1 | 1 of 1 |
| `python-fastapi` | 2000/s | 1 | 338.5 | 2795.8 | 110.8 | n/a | n/a | 59998 | 34889 | 1 of 1 | 0 of 1 |
| `go-nethttp` | 100/s | 1 | 241.4 | 252.5 | 51.3 | n/a | n/a | 3000 | 0 | 1 of 1 | 1 of 1 |
| `go-nethttp` | 2000/s | 1 | 242.7 | 304.2 | 52.2 | n/a | n/a | 59999 | 0 | 1 of 1 | 1 of 1 |
| `go-gin` | 100/s | 1 | 241.3 | 252.4 | 51.2 | n/a | n/a | 3000 | 0 | 1 of 1 | 1 of 1 |
| `go-gin` | 2000/s | 1 | 243.2 | 308.6 | 52.5 | n/a | n/a | 59998 | 0 | 1 of 1 | 1 of 1 |

**Through the fake server**

| Target | Load | Runs | p50, ms | p99, ms | First token p50, ms | Added p50, ms | Added first token, ms | Requests | Not 200 | Kept the load | All answers whole |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `fake-server alone` | 100/s | 1 | 241.1 | 251.9 | 51.1 | n/a | n/a | 3000 | 0 | 1 of 1 | 1 of 1 |
| `fake-server alone` | 2000/s | 1 | 241.3 | 256.1 | 51.3 | n/a | n/a | 59998 | 0 | 1 of 1 | 1 of 1 |
| `python-fastapi` | 100/s | 1 | 244.3 | 268.2 | 53.7 | +3.2 | +2.6 | 3000 | 0 | 1 of 1 | 1 of 1 |
| `python-fastapi` | 2000/s | 1 | 835.2 | 4100.4 | 550.4 | none | none | 55497 | 18990 | 0 of 1 | 0 of 1 |
| `go-nethttp` | 100/s | 1 | 241.6 | 254.5 | 51.6 | +0.5 | +0.5 | 3000 | 0 | 1 of 1 | 1 of 1 |
| `go-nethttp` | 2000/s | 1 | 241.4 | 277.4 | 51.3 | +0.1 | +0.1 | 59999 | 0 | 1 of 1 | 1 of 1 |
| `go-gin` | 100/s | 1 | 242.1 | 260.9 | 52.0 | +0.9 | +0.9 | 3000 | 0 | 1 of 1 | 1 of 1 |
| `go-gin` | 2000/s | 1 | 250.3 | 657.6 | 57.4 | +9.0 | +6.1 | 60000 | 0 | 1 of 1 | 1 of 1 |

What the runs show:
- **Every run records its cores.** Each backend ran on cores 2 and 3, with 1 CPU of time and 536,870,912 bytes. The fake server ran on cores 0 and 1, with no other limit, and the load generator on cores 0 and 1. All 14 are schema 4, from commit `6b3acd0`, with `"dirty": false`.
- **The fake server alone kept 2,000 a second on two cores it shared with the load generator,** with a p50 of 241.3 ms and a p99 of 256.1 ms.
- **Both Go servers kept 2,000 a second from their in-process fakes,** and through the fake server. `net/http` added 0.5 ms at 100 a second and 0.1 at 2,000; Gin added 0.9 and 9.0, with a p99 of 657.6 ms at 2,000.
- **Python added 3.2 ms at 100 a second through the fake server,** and fell behind at 2,000 from both upstreams.
- **These check the settings, and aren't the step's numbers:** one pass, on a busy Mac, whose timing numbers are for development ([0015](../spec/decisions/0015-keep-docker-and-take-the-reports-timing-numbers-from-native-linux.md)). They're the first runs since the Python and Gin backends stopped logging each request.

## A check of the workloads, on 2026-12-17

Plan step 3.2's workloads and ceilings, checked with one pass on the development Mac named above, kept awake with `caffeinate`, from a POSIX shell ([0028](../spec/decisions/0028-the-workloads-whole-streamed-and-long-streams-at-fixed-rates-and-a-ceiling-by-one-rule.md)):

```text
BACKEND_CPUSET=2,3 HELPER_CPUSET=0,1 caffeinate -i -s docker compose run --rm runner --passes 1
```

194 runs, from commit `0b35b97`: `runs/20261217T141522Z-python-fastapi-fake-stream-20-100rps.json` to `runs/20261217T164356Z-fake-server-alone-stream-long-681rps.json`. The pass took 2 h 29 min 36 s, from 14:15:12 to 16:44:48 UTC. Its files take 1,161,127 bytes, 3.4 to 6.8 kB each. The check found a fault in Python's upstream client ([below](#what-the-check-found)). Once it was fixed, Python through the fake server ran again, from commit `bd16310`, with `--backend python-fastapi --upstream fake-server` added. That was 56 runs, the fake server alone's among them, `runs/20261217T175355Z-python-fastapi-fake-server-stream-20-100rps.json` to `runs/20261217T183710Z-fake-server-alone-stream-long-887rps.json`, from 17:53:39 to 18:38:00 UTC, 337,342 bytes.

Each target's ceiling, in requests a second. Where a cell has two, the second is from the re-run:

| Workload | Upstream | Python, FastAPI | Go, `net/http` | Go, Gin | The fake server alone |
|---|---|---|---|---|---|
| `stream-20` | The in-process fake | 577 | 3,500 | 5,000 | |
| `whole-20` | The in-process fake | 2,875 | 8,000 or more | 8,000 or more | |
| `stream-long` | The in-process fake | 85 | 387 | 387 | |
| `stream-20` | The fake server | below 100, then 275 | 1,937 | 2,000 | 3,875, then 4,000 |
| `whole-20` | The fake server | 609, then 193 | 7,000 | 7,500 | 8,000 or more, then 7,250 |
| `stream-long` | The fake server | 51, then below 40 | 387 | 375 | 662, then 850 |

The runner's full tables are in its output, and every number in them is in the runs' files. The rows that matter below are quoted where they're used.

### What the check found

- **Every run can be read as it was meant.**
  - All 194 are schema 5, from `0b35b97`, with `"dirty": false`; so are the re-run's 56, from `bd16310`.
  - Each backend ran on cores 2 and 3, with 1 CPU of time, 536,870,912 bytes and 65,536 open files. The fake server and the load generator ran on cores 0 and 1.
  - The load generator's ports ran from 1,024 to 65,535, with `tcp_tw_reuse` at 1.
  - `asleep_s` is 0.0 in every run, the re-run's too.
  - The timer probe read 2.0 to 3.4 ms late at the median, and 2.4 to 28.5 ms at the p99.
- **Every search ended by its rule,** after 5 to 11 runs, and the pass ran to its end. No connection failed for want of a port. Both Go servers served `whole-20` at 8,000 a second from their in-process fakes. Before the ports were fixed, nothing passed 4,375 ([0028](../spec/decisions/0028-the-workloads-whole-streamed-and-long-streams-at-fixed-rates-and-a-ceiling-by-one-rule.md#learned-while-building-it)).
- **Through the fake server, the Go servers ran out of memory at their highest rates.** In eight runs, the backend was killed at its 512 MiB, with exit 137:
  - Gin at `stream-20` 4,000 a second;
  - `net/http` at `whole-20` 7,250, 7,500 and 8,000, each within its warm-up, so oha sent nothing;
  - Gin at `whole-20` 7,750 and 8,000;
  - both at `stream-long` 1,000.

  The runner recorded each, and went on. From the in-process fake, no backend was killed. Go's garbage collector isn't told the container's limit; whether it should be is an open question ([benchmarking](benchmarking.md#open-questions)).
- **Python opened a new connection to the fake server for every stream,** against the contract ([backends](backends.md#the-upstream-client)). It was fixed in `bd16310`, but the fix didn't settle Python's numbers through the fake server:
  - In the pass, at 100 `stream-20` requests a second, Python didn't keep its load: 2,558 of 3,000 sent. Its median answer took 244 ms, but one in ten took 5.5 s or more, up to 6.1 s.
  - In the re-run, it served 275 `stream-20` requests a second. But it served only 193 `whole-20`, against 609 in the pass, and not even 40 `stream-long`, against 51. The fix doesn't touch whole answers, and the owner was using the Mac until 18:29 UTC.

  So once the Mac was idle, the old image and the fixed one were sent the same loads, alternating ([how](#how-the-two-pythons-were-compared)):
  - `stream-20` at 300 a second, three runs each: both served every request. The fix ended streams 0.6 ms sooner at the median: 242.8 to 242.9 ms, against 243.4 to 243.5.
  - `whole-20` and `stream-20` at 200 a second, once each: both served, within 0.2 ms of each other.
  - `stream-long` at 40 a second, seven runs each: each image fell behind once, with a p99 of 9 to 10 s, and served the other six.

  So the fix is the contract's, and saves a little at the median. The stalls of several seconds come with both versions. *Their likely cause was found on 2026-12-28:* httpx2's own connection pool, since replaced ([0042](../spec/decisions/0042-python-calls-its-upstream-with-httpx2-on-aiohttps-transport.md)).
- **The fake server alone served more than any backend through it:** 3,875 `stream-20` requests a second, 8,000 or more `whole-20`, and 662 `stream-long`, on two cores it shared with the load generator. So it held no backend back (R4).
- **The 10 ms margin sets some ceilings.** Past some ceilings, the median rose a few milliseconds at a time while the load was kept:
  - Gin from its in-process fake, at `stream-20`: 241.9 ms at 4,000 a second, 246.7 at 5,000, 258.0 at 5,250, 257.0 at 5,500 and 273.3 at 6,000. With a 20 ms margin its ceiling would have been 5,500 or more (computed from these runs).
  - `net/http` through the fake server, at `stream-long`: 2,541.8 ms at 300 a second, 2,544.8 at 375, 2,547.7 at 387 and 2,550.2 at 400. So 400 missed by 0.2 ms.

  Elsewhere the median jumped: `net/http` from its in-process fake went from 2,541.7 ms at 387 `stream-long` requests a second to 8,436.1 at 400. The rule is the same for every backend, and each ceiling's "p50 there" says how close it was.
- **Python's ceiling flips between passes.** Its code from the in-process fake didn't change across the three checks, which found 687, 462 and 577 `stream-20` requests a second. Within this pass, 88 `stream-long` requests a second fell far behind (p50 2,971.7 ms), and 92 nearly kept up (2,552.9 ms). Once Python falls behind, its queue grows for the rest of the run.
- **The Mac disturbed some runs.** The owner was using it until 16:09 UTC, when macOS's power log shows the display turning off.
  - Both Go servers' `stream-long` ceilings from the in-process fake were 387, at about 15:05 UTC. They were 606 and 550 in the uncommitted check of 2026-12-15.
  - Through the fake server, which costs them more, both kept 400 a second, at 16:24 and 16:31.
  - Gin through the fake server served `stream-20` at 2,000 a second, and kept its load at 3,000 (p50 271.6 ms). But at 2,062 to 2,500 it fell far behind. At 2,062, only 6,022 of 61,860 requests were sent, and the timer probe's p99 before that run was 26.2 ms.
  - The re-run was disturbed too. The fake server alone hadn't changed, but its ceilings came out at 4,000, 7,250 and 850 requests a second, against 3,875, 8,000 or more and 662 in the pass. Both times it served more than any backend through it.

  So those ceilings aren't settled. Three passes on a quiet machine settle them.
- **One pass takes about 2.5 hours on the Mac,** 46 s a run on average. So `docker compose run --rm runner`'s three passes take about 7.5 hours, and write about 580 files (computed).
- **These check the workloads, and aren't the step's numbers:** one pass, on a Mac in use, whose timing numbers are for development ([0015](../spec/decisions/0015-keep-docker-and-take-the-reports-timing-numbers-from-native-linux.md)).

### How the two Pythons were compared

By hand, on 2026-12-17 from 18:43 to 19:01 UTC, with the Mac idle and kept awake. The two images were built from commit `0b35b97`'s upstream client and from `bd16310`'s. For each load, the backend and the fake server started afresh, on the runner's cores and limits, with the fakes' pace. Then the runner's own oha command, read from a run's file, ran for 5 s and again for 30 s, measured. The loads weren't saved as runs, since the runner didn't make them.

### Go's memory limit, checked

After the check, the Go backends got `GOMEMLIMIT=460MiB`, 10% under their 512 MiB ([0030](../spec/decisions/0030-the-go-backends-set-gomemlimit-10-under-their-memory-limit-from-a-setting-in-compose.md)). They were then sent the rates that had killed them, through the fake server, from commit `c80502a`, with the same settings as the check, from a POSIX shell:

```text
docker compose run --rm runner --backend go-nethttp --backend go-gin --upstream fake-server --passes 1 --workload whole-20 --rate 7250 --rate 8000
docker compose run --rm runner --backend go-nethttp --backend go-gin --upstream fake-server --passes 1 --workload stream-20 --rate 4000
docker compose run --rm runner --backend go-nethttp --backend go-gin --upstream fake-server --passes 1 --workload stream-long --rate 1000
```

12 runs, schema 6, `runs/20261217T192001Z-go-nethttp-fake-server-whole-20-7250rps.json` to `runs/20261217T192827Z-fake-server-alone-stream-long-1000rps.json`, from 19:19:51 to 19:29:26 UTC, 72,741 bytes. Each Go run records `"go_memory_limit": "460MiB"`.

| Workload and rate | Go `net/http` | Go Gin | The fake server alone |
|---|---|---|---|
| `whole-20`, 7,250 a second | Killed at 512 MiB | Killed | Served, p50 241.1 ms |
| `whole-20`, 8,000 a second | Killed | Killed within its warm-up | Served, p50 241.2 ms |
| `stream-20`, 4,000 a second | Killed | Fell behind: 55,860 of 120,000 sent | Served, p50 241.8 ms |
| `stream-long`, 1,000 a second | Killed | Killed | Fell behind: 21,861 of 30,000 sent |

What it shows:
- **The limit didn't stop the kills.** 7 of the 8 Go runs were killed, as without it. Gin was also killed at 7,250 `whole-20` requests a second, a rate it hadn't been sent before. In the check's pass, without the limit, it served 7,500. That's one run each, on different hours.
- **Go kept its own memory lower.** The seven killed processes held 411 to 459 MiB of anonymous memory, against 459 to 474 MiB without the limit (the VM's kernel log). So memory the Go runtime doesn't manage filled the rest of the 512 MiB. The kernel's buffers for thousands of connections are the likely part, unchecked ([open questions](benchmarking.md#open-questions)).
- **The fake server alone fell behind at 1,000 `stream-long` requests a second,** right after Gin's kill. It had served that rate in the pass and in the re-run, with a p50 of 2,614.0 and 2,567.7 ms. Whether a kill leaves something behind in the VM for the next run is an open question too.

### What building it taught

Two earlier checks, on 2026-12-15, found four faults in the runner, each fixed before this check. Their 255 runs weren't committed. The details are in [0028](../spec/decisions/0028-the-workloads-whole-streamed-and-long-streams-at-fixed-rates-and-a-ceiling-by-one-rule.md#learned-while-building-it):
- **The load generator ran out of source ports** past 4,375 requests a second, so its container now has the whole range, and reuses ports in TIME-WAIT ([what a run is](#what-a-run-is)).
- **A backend killed for its memory ended the runner.** Such a run is now saved, not served, and the runner goes on.
- **When the backend was killed during the warm-up,** oha failed too: the backend's name no longer resolved. Such a run is also saved, with oha's error.
- **The Mac slept on battery,** twice, for 17 and 55 minutes. Docker's VM stopped with it, and the runs it spanned measured the pause. Each run now records `asleep_s`, how far the wall clock ran ahead of the monotonic clock, which stops during a sleep. A run the machine slept through for a second or more is made again, up to three times, and left out of the tables.

## A check of the six backends, on 2026-12-28

48 runs of `stream-20`, one pass, on the Mac below: the first with Rust, Java and Node.js. They check that every backend can be measured, and they show an order of size. They aren't the report's numbers: one run each, on a Mac ([0015](../spec/decisions/0015-keep-docker-and-take-the-reports-timing-numbers-from-native-linux.md)).

**Through the fake server,** as with a real upstream. Each answer is due at 240 ms, and the fake server alone gave p50s of 241.1 to 241.4 ms:

| Backend | At | p50, ms | p99, ms | CPUs used | CPU a request, ms | Highest memory, MiB |
|---|---|---|---|---|---|---|
| Rust, axum | 100/s | 241.5 | 247.1 | 0.18 | 1.81 | 5.3 |
| | 1,000/s | 241.4 | 246.4 | 0.58 | 0.59 | 38.5 |
| | 2,000/s | 241.6 | 246.5 | 0.70 | 0.35 | 72.2 |
| Go, `net/http` | 100/s | 241.6 | 249.7 | 0.27 | 2.77 | 12.1 |
| | 1,000/s | 241.3 | 251.8 | 0.79 | 0.80 | 82.6 |
| | 2,000/s | 241.5 | 271.5 | 0.93 | 0.47 | 162.1 |
| Go, Gin | 100/s | 241.7 | 248.1 | 0.26 | 2.66 | 14.4 |
| | 1,000/s | 241.3 | 253.2 | 0.78 | 0.79 | 91.3 |
| | 2,000/s | 241.3 | 274.0 | 0.92 | 0.47 | 182.0 |
| Node.js, Express | 100/s | 241.9 | 250.8 | 0.30 | 3.02 | 61.1 |
| | 1,000/s | 241.4 | 249.9 | 0.70 | 0.70 | 96.8 |
| | 2,000/s, late | 280.4 | 469.3 | 0.99 | 0.51 | 180.1 |
| Java, Spring Boot | 100/s, heap at 75% | 242.0 | 249.2 | 0.41 | 4.13 | 175.9 |
| | 500/s | 241.9 | 273.5 | 0.71 | 1.44 | 435.5 |
| | 1,000/s, not kept | 6,920.8 | 10,068.4 | 1.00 | 1.43 | 467.3 |
| | 2,000/s, stopped | none | none | none | none | none |
| Python, FastAPI | 100/s | 243.2 | 252.0 | 0.53 | 5.33 | 51.6 |
| | 1,000/s, not kept | 11,276.9 | 25,371.6 | 0.99 | 3.02 | 126.2 |
| | 2,000/s, not kept | 13,982.5 | 26,780.8 | 0.99 | 3.19 | 129.2 |

**From each backend's in-process fake,** Rust, both Go servers and Node.js served 2,000 a second, with p50s of 241.7 to 242.7 ms. Java served 1,000 (p50 240.6 ms, p99 336.5), and didn't keep 2,000. Python didn't keep 1,000.

**What it showed:**
- **While a backend keeps up, its language hardly shows in the median.** At 100 a second, the six added 0.4 to 2.1 ms to the fake server's own. What differs is the CPU and memory it takes, and the rate at which it stops keeping up.
- **Rust used the least of both** at each rate, and its p99 didn't move between 100 and 2,000 a second.
- **Java was killed for its settings, which were then changed.** With its heap at 75% of 512 MiB, the kernel killed it at 1,000 streams a second. At 60%, it isn't ([0041](../spec/decisions/0041-the-jvms-heap-at-60-of-the-containers-memory.md)): its memory peaks at 438 MiB from its own fake at that rate, against 435 computed. Through the fake server it then runs out of CPU instead. At 2,000 a second it ran out of heap during the warm-up, and stopped, so it has no numbers.
- **Java's memory says little below its limit:** its heap grows to its maximum before the collector works hard.
- **A client that leaves is noticed later in Java:** 20 ms at the median at 100 a second, against 0.5 to 1.2 ms for the others. Servlets give no notice, so it's seen when a later token can't be written, and a token goes out every 10 ms.

**How it ran:**
- **Machine:** an Apple M3 with 8 cores and 8 GB, on macOS 14.3, on power; Docker 29.5.2 in Colima's VM, with 4 CPUs and 5 GiB. The backends ran on cores 2 and 3, the helpers on 0 and 1.
- **Commands:** with `BACKEND_CPUSET=2,3` and `HELPER_CPUSET=0,1`, `docker compose run --rm runner --passes 1 --workload stream-20 --rate 100 --rate 1000 --rate 2000`. Then Java again, with its heap at 60%, at 500, 1,000 and 2,000, started from the [web UI](web-ui.md).
- **Files:** schema 11, all with `"dirty": false`. The 39 of the first full run, `20261228T005707Z`, are from commit `96a08d4`. The nine of Java's second are from `995441c`. Java's rows above are from the second, but for its 100 a second.

### The other workloads, later that day

24 runs of the six backends through the fake server, one pass, and four of the fake server alone, on the same Mac, on battery this time. Commit `b22b4b6`, all with `"dirty": false`. Made with `--upstream fake-server --passes 1`, and `--workload stream-long --rate 200 --rate 1000`, then `--workload whole-20 --rate 500 --rate 1000`.

| Backend | `whole-20` at 1,000/s: p50, ms | CPU a request, ms | `stream-long` at 200/s: p50, ms | CPU a request, ms | Highest memory, MiB |
|---|---|---|---|---|---|
| Rust, axum | 241.1 | 0.24 | 2,541.7 | 3.62 | 35 |
| Go, `net/http` | 241.0 | 0.40 | 2,541.5 | 4.86 | 122 |
| Go, Gin | 241.2 | 0.42 | 2,542.9 | 5.22 | 132 |
| Node.js, Express | 241.1 | 0.43 | 2,578.9, late | 5.22 | 130 |
| Java, Spring Boot | 241.1 | 0.50 | 3,069.1, late | 5.37 | 449 |
| Python, FastAPI | 8,002.0, not kept | 2.17 | 20,370.0, not kept | 18.51 | 152 |

- **At 1,000 `stream-long` a second, the fake server alone fell behind:** a p50 of 10,013 ms for answers due at 2,540. So the backends' numbers there aren't theirs, the memory kills of Rust and both Go servers included. The report leaves such rates out ([0043](../spec/decisions/0043-the-reports-tables-one-common-rate-and-no-rate-the-upstream-cant-serve-alone.md)).
- **Streaming is what costs Java:** a whole answer took it a third of the CPU a stream did, at the same 1,000 a second.

### Python's and Java's fixes, checked

Python got another connection pool ([0042](../spec/decisions/0042-python-calls-its-upstream-with-httpx2-on-aiohttps-transport.md)), and Java stopped copying fields it doesn't read. 12 runs through the fake server, one each, on the same Mac on battery, from commit `432ad5c`, beside the earlier runs where there was one:

| Backend | Load | p50 before, ms | After | CPU a request before, ms | After |
|---|---|---|---|---|---|
| Python | `stream-20`, 500/s | none | 244.5 | none | 1.88 |
| | `stream-20`, 1,000/s, not kept | 11,276.9 | 9,072.7 | 3.02 | 2.21 |
| | `stream-long`, 100/s, not kept | none | 5,296.8 | none | 11.69 |
| | `stream-long`, 200/s, not kept | 20,370.0 | 18,382.7 | 18.51 | 13.69 |
| Java | `stream-20`, 500/s | 241.9 | 241.7 | 1.44 | 1.40 |
| | `stream-20`, 1,000/s, not kept | 6,920.8 | 7,423.3 | 1.43 | 1.45 |
| | `stream-long`, 200/s, late | 3,069.1 | 2,859.1 | 5.37 | 5.30 |

- **Python spends about a quarter less CPU on a request,** and serves 500 streams a second. On 2026-12-17, its ceiling there was 275. Its p99 at 500 is 1,340 ms, so it's near its new ceiling.
- **Java's fix changed nothing that shows above the noise.** Its limit is its own: the garbage collector ([backends](backends.md#java-spring-boot)).

## Making the numbers

The numbers are made on the machine the owner names, with one command. On that machine:

1. **Get the repository,** and Docker with Compose. Docker 28.0.4 with Compose 2.38.2, and Docker 29.5.2 with Compose 5.5.1, are known to work ([gates](gates.md#in-ci)). In a clone made on Windows before 2026-11-10, run record [0021](../spec/decisions/0021-keep-lf-line-endings-on-every-system-with-a-gitattributes.md)'s four commands first, so the runs say `"dirty": false`.
2. **Copy `.env.example` to `.env`,** and describe the host in `BENCH_MACHINE`, such as `BENCH_MACHINE="Ryzen 7 7700, 8 cores, 32 GB, Ubuntu 24.04, native Docker"`. Docker can't always see its host. On a machine with cores to spare, also give the backends and the helpers cores that don't overlap, such as `BACKEND_CPUSET=2,3` and `HELPER_CPUSET=0,1` ([the limits](#what-a-run-is)). On a CPU with fast and slow cores, the backends get fast ones.
3. **Check the backends:** `docker compose run --rm conformance`. It builds every image, and prints how late the machine's timers wake.
4. **Stop everything else on the machine, keep it awake and on power, then run:** `docker compose run --rm runner`. On a Mac, `caffeinate -i -s docker compose run --rm runner` keeps it awake; a laptop needs its lid open. It takes about 15 hours and writes about 1,080 files in `runs/` (computed for six backends). Ctrl-C stops it, and `docker compose run --rm runner --resume` goes on with it, so it can take several nights. It ends with a table for each upstream and workload, each with its ceilings. Each run is saved as it ends, so an interruption loses only the closing tables.
5. **For llama.cpp too:** `docker compose up -d --wait llama-cpp`, which downloads the model the first time, then `docker compose run --rm runner --upstream llama-cpp`: 12 runs, which took 188 s on the Mac.
6. **Commit the new files in `runs/`,** and print the report's tables with `docker compose run --rm report` ([0043](../spec/decisions/0043-the-reports-tables-one-common-rate-and-no-rate-the-upstream-cant-serve-alone.md)). On Linux the files belong to root, since the runner's container runs as root; git reads them all the same.

Numbers from different machines are never compared ([0008](../spec/decisions/0008-run-anywhere-with-docker-and-record-the-machine.md)). Timing numbers from a machine whose timers wake more than 1 ms late at the median, such as a Mac, are for development ([0044](../spec/decisions/0044-the-reports-machine-the-owners-windows-laptop-by-a-rule-on-timers.md)).

### The rehearsal

About an hour on the report's machine, before its full run: 30 runs of about 51 s each, and the conformance suite (computed). After steps 1 to 4 above, up to the full run itself:

```text
docker compose run --rm runner --upstream fake-server --backend rust-axum --workload stream-long --rate 400 --rate 1000
docker compose run --rm runner --upstream fake-server --backend rust-axum --backend python-fastapi --workload stream-20 --rate 200 --rate 1000
```

Three passes each. It passes when:
1. **The timers are within 1 ms:** `docker compose run --rm report` says so for every run.
2. **The fake server alone serves** `stream-long` at 1,000 a second.
3. **The passes agree:** a backend's CPU a request, and its p50, move little from pass to pass at the rates it serves. On Windows a backend's virtual CPU may land on a fast core or a slow one.

## The upstreams' numbers, on 2026-11-16, on a Core i7-12850HX

Plan step 2.4's numbers, on the owner's second machine, the one that made [the first numbers](#the-first-numbers-on-2026-11-10-on-a-core-i7-12850hx). Each command ran three passes:
- **From both fakes,** `docker compose run --rm runner`: 105 runs, `runs/20261116T125818Z-python-fastapi-fake-100rps.json` to `runs/20261116T141339Z-go-nethttp-fake-server-2000rps.json`. The last started 75 min 21 s after the first. The files take 595,353 bytes, 5.5 to 5.9 kB each.
- **Through llama.cpp,** `docker compose run --rm runner --upstream llama-cpp`, later the same day: 12 runs, `runs/20261116T165710Z-python-fastapi-llama-cpp-30x1.json` to `runs/20261116T170048Z-go-nethttp-llama-cpp-30x1.json`. The last started 3 min 38 s after the first. The files take 66,936 bytes.

**The machine and the settings,** as every run's file records them:
- **The host and Docker** are the first numbers': "Intel Core i7-12850HX, 16 cores / 24 threads, 32 GiB RAM, Windows 11 Enterprise 25H2 (build 26200.9448), Docker Desktop (WSL 2)", from `BENCH_MACHINE`; Docker 29.7.2, as Docker Desktop, on kernel 6.18.33.2-microsoft-standard-WSL2, x86-64, with 24 CPUs and 15.4 GiB; Compose 5.1.4.
- **The timers** woke 0.11 to 0.33 ms late at the median before each run, and 0.25 to 1.24 ms at the p99.
- **The limits:** 1 CPU and 536,870,912 bytes for every backend, read back from Docker. The fake server has none.
- **The workloads:** `stream-20` as [above](#what-a-run-is), for 30 s after 5 s of warm-up, from each backend's in-process fake and through the fake server; and `llama-20` through llama.cpp, 30 requests one at a time after 3 warm-ups.
- **llama.cpp:** the pinned server, `b12242`, with Qwen3.5-0.8B and 4 slots ([0025](../spec/decisions/0025-llama-cpp-in-compose-qwen3-5-0-8b-four-slots-a-pinned-file.md)), without limits.
- **The code:** commit `671f67d` for the fakes' runs, and `40e05df` for llama.cpp's, which changed only notes and runs. Every file says `"dirty": false`: the new checkout of [0021](../spec/decisions/0021-keep-lf-line-endings-on-every-system-with-a-gitattributes.md) worked. The fakes' files name `fbf0a01`, the first commit's hash before the history was [rewritten](../runs/README.md#commits-renamed-on-2026-11-16).

Each cell is the median over the three passes, with the range. The tables are the runner's own, made again from the 105 files with `bench.runner.table`:

**From each backend's in-process fake**

| Target | Load | Runs | p50, ms | p99, ms | First token p50, ms | Added p50, ms | Added first token, ms | Requests | Not 200 | Kept the load | All answers whole |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `python-fastapi` | 100/s | 3 | 243.5 (243.3 to 243.6) | 246.9 (246.7 to 249.5) | 52.9 (52.7 to 52.9) | n/a | n/a | 9000 | 0 | 3 of 3 | 3 of 3 |
| `python-fastapi` | 200/s | 3 | 243.4 (243.4 to 243.5) | 305.9 (284.2 to 394.7) | 52.8 (52.8 to 52.8) | n/a | n/a | 18000 | 0 | 3 of 3 | 3 of 3 |
| `python-fastapi` | 500/s | 3 | 5438.2 (5272.4 to 5605.3) | 10097.2 (9490.9 to 10367.3) | 340.0 (328.4 to 345.7) | n/a | n/a | 31549 | 0 | 0 of 3 | 3 of 3 |
| `python-fastapi` | 1000/s | 3 | 11915.7 (11293.5 to 12059.3) | 21934.5 (21876.6 to 22305.8) | 841.5 (832.1 to 909.2) | n/a | n/a | 29060 | 0 | 0 of 3 | 3 of 3 |
| `python-fastapi` | 2000/s | 3 | 13996.4 (13627.4 to 14216.5) | 27006.7 (26789.6 to 27066.4) | 909.2 (791.2 to 928.8) | n/a | n/a | 31355 | 2650 | 0 of 3 | 0 of 3 |
| `go-nethttp` | 100/s | 3 | 241.0 (240.9 to 241.0) | 242.1 (242.0 to 242.2) | 50.9 (50.8 to 50.9) | n/a | n/a | 9000 | 0 | 3 of 3 | 3 of 3 |
| `go-nethttp` | 200/s | 3 | 240.9 (240.9 to 241.0) | 242.1 (242.0 to 242.1) | 50.9 (50.8 to 50.9) | n/a | n/a | 18000 | 0 | 3 of 3 | 3 of 3 |
| `go-nethttp` | 500/s | 3 | 240.9 (240.8 to 240.9) | 241.9 (241.6 to 242.1) | 50.8 (50.7 to 50.8) | n/a | n/a | 45000 | 0 | 3 of 3 | 3 of 3 |
| `go-nethttp` | 1000/s | 3 | 240.9 (240.9 to 240.9) | 242.1 (242.0 to 242.2) | 50.8 (50.8 to 50.9) | n/a | n/a | 89998 | 0 | 3 of 3 | 3 of 3 |
| `go-nethttp` | 2000/s | 3 | 241.2 (241.0 to 241.5) | 358.9 (247.6 to 1767.6) | 51.1 (51.0 to 51.4) | n/a | n/a | 179996 | 0 | 3 of 3 | 3 of 3 |
| `go-gin` | 100/s | 3 | 241.0 (241.0 to 241.0) | 242.1 (242.0 to 242.2) | 50.9 (50.8 to 50.9) | n/a | n/a | 9000 | 0 | 3 of 3 | 3 of 3 |
| `go-gin` | 200/s | 3 | 241.0 (241.0 to 241.0) | 242.1 (242.0 to 242.1) | 50.9 (50.8 to 50.9) | n/a | n/a | 18000 | 0 | 3 of 3 | 3 of 3 |
| `go-gin` | 500/s | 3 | 240.9 (240.8 to 240.9) | 242.0 (241.7 to 242.1) | 50.8 (50.8 to 50.8) | n/a | n/a | 45000 | 0 | 3 of 3 | 3 of 3 |
| `go-gin` | 1000/s | 3 | 241.0 (240.9 to 241.0) | 242.3 (241.9 to 275.0) | 50.9 (50.8 to 50.9) | n/a | n/a | 89998 | 0 | 3 of 3 | 3 of 3 |
| `go-gin` | 2000/s | 3 | 241.3 (241.2 to 307.0) | 494.9 (258.5 to 2353.3) | 51.2 (51.1 to 83.4) | n/a | n/a | 179998 | 0 | 3 of 3 | 3 of 3 |

**Through the fake server**

| Target | Load | Runs | p50, ms | p99, ms | First token p50, ms | Added p50, ms | Added first token, ms | Requests | Not 200 | Kept the load | All answers whole |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `fake-server alone` | 100/s | 3 | 240.8 (240.8 to 240.8) | 241.9 (241.9 to 242.0) | 50.8 (50.8 to 50.8) | n/a | n/a | 9000 | 0 | 3 of 3 | 3 of 3 |
| `fake-server alone` | 200/s | 3 | 240.8 (240.8 to 240.8) | 242.1 (242.0 to 242.1) | 50.8 (50.8 to 50.8) | n/a | n/a | 18000 | 0 | 3 of 3 | 3 of 3 |
| `fake-server alone` | 500/s | 3 | 240.8 (240.8 to 240.8) | 242.2 (242.2 to 242.2) | 50.8 (50.8 to 50.8) | n/a | n/a | 45000 | 0 | 3 of 3 | 3 of 3 |
| `fake-server alone` | 1000/s | 3 | 240.8 (240.7 to 240.8) | 242.1 (242.1 to 242.2) | 50.8 (50.7 to 50.8) | n/a | n/a | 90000 | 0 | 3 of 3 | 3 of 3 |
| `fake-server alone` | 2000/s | 3 | 240.8 (240.8 to 240.8) | 242.3 (242.3 to 242.4) | 50.7 (50.7 to 50.7) | n/a | n/a | 179996 | 0 | 3 of 3 | 3 of 3 |
| `python-fastapi` | 100/s | 3 | 246.3 (246.3 to 246.3) | 279.5 (275.2 to 295.5) | 55.5 (55.5 to 55.5) | +5.5 (+5.5 to +5.5) | +4.7 (+4.7 to +4.7) | 9000 | 0 | 3 of 3 | 3 of 3 |
| `python-fastapi` | 200/s | 3 | 1327.6 (1291.8 to 1450.0) | 1741.8 (1569.4 to 1906.9) | 329.6 (323.6 to 337.4) | +1086.9 (+1051.0 to +1209.2) | +278.9 (+272.8 to +286.7) | 17994 | 0 | 3 of 3 | 3 of 3 |
| `python-fastapi` | 500/s | 3 | 11744.5 (11729.4 to 11884.9) | 20676.3 (20668.9 to 21020.6) | 876.9 (873.5 to 906.6) | none | none | 15801 | 0 | 0 of 3 | 3 of 3 |
| `python-fastapi` | 1000/s | 3 | 14752.5 (14646.9 to 15183.9) | 26968.0 (26921.0 to 27157.9) | 1231.9 (1181.4 to 1246.4) | none | none | 15911 | 720 | 0 of 3 | 0 of 3 |
| `python-fastapi` | 2000/s | 3 | 16046.1 (15995.4 to 16077.7) | 28924.1 (28921.2 to 29388.3) | 1279.6 (1261.6 to 1289.0) | none | none | 18803 | 3613 | 0 of 3 | 0 of 3 |
| `go-nethttp` | 100/s | 3 | 241.4 (241.4 to 241.4) | 242.9 (242.8 to 242.9) | 51.3 (51.3 to 51.3) | +0.6 (+0.6 to +0.6) | +0.5 (+0.5 to +0.6) | 9000 | 0 | 3 of 3 | 3 of 3 |
| `go-nethttp` | 200/s | 3 | 241.2 (241.2 to 241.2) | 242.6 (242.6 to 242.6) | 51.2 (51.1 to 51.2) | +0.4 (+0.4 to +0.4) | +0.4 (+0.4 to +0.4) | 18000 | 0 | 3 of 3 | 3 of 3 |
| `go-nethttp` | 500/s | 3 | 241.0 (241.0 to 241.0) | 242.5 (242.2 to 1212.9) | 51.0 (50.9 to 51.0) | +0.3 (+0.2 to +0.3) | +0.2 (+0.1 to +0.2) | 45000 | 0 | 3 of 3 | 3 of 3 |
| `go-nethttp` | 1000/s | 3 | 241.3 (241.1 to 241.5) | 323.1 (295.2 to 326.9) | 51.3 (51.1 to 51.4) | +0.5 (+0.3 to +0.8) | +0.5 (+0.3 to +0.7) | 89999 | 0 | 3 of 3 | 3 of 3 |
| `go-nethttp` | 2000/s | 3 | 591.9 (331.8 to 6073.2) | 3965.9 (502.0 to 6617.2) | 449.7 (156.3 to 998.7) | +91.0 | +105.6 | 163493 | 0 | 1 of 3 | 3 of 3 |
| `go-gin` | 100/s | 3 | 241.5 (241.4 to 241.5) | 242.8 (242.6 to 243.0) | 51.4 (51.4 to 51.4) | +0.7 (+0.7 to +0.7) | +0.6 (+0.6 to +0.6) | 9000 | 0 | 3 of 3 | 3 of 3 |
| `go-gin` | 200/s | 3 | 241.3 (241.3 to 241.3) | 242.8 (242.4 to 242.8) | 51.3 (51.1 to 51.3) | +0.6 (+0.5 to +0.6) | +0.5 (+0.3 to +0.5) | 18000 | 0 | 3 of 3 | 3 of 3 |
| `go-gin` | 500/s | 3 | 241.1 (241.1 to 241.1) | 242.4 (242.3 to 242.4) | 51.0 (51.0 to 51.0) | +0.3 (+0.3 to +0.3) | +0.2 (+0.2 to +0.2) | 45000 | 0 | 3 of 3 | 3 of 3 |
| `go-gin` | 1000/s | 3 | 241.2 (241.2 to 273.3) | 269.4 (264.8 to 1887.3) | 51.2 (51.1 to 86.0) | +0.5 (+0.4 to +32.5) | +0.4 (+0.4 to +35.3) | 89878 | 0 | 3 of 3 | 3 of 3 |
| `go-gin` | 2000/s | 3 | 2503.5 (1567.2 to 9194.4) | 4621.8 (3378.9 to 11764.8) | 894.8 (884.0 to 1050.8) | none | none | 148760 | 0 | 0 of 3 | 3 of 3 |

What the runs show:
- **The fake server alone kept every rate in every pass,** with a p50 of 240.7 to 240.8 ms, a p99 of 242.4 ms at most, and every answer whole. On this machine it isn't what limits a backend (R4).
- **From their in-process fakes, both Go servers kept every rate,** with a median p50 of 240.9 to 241.3 ms. At 2,000 a second each had one pass with a long tail: `net/http`'s p99 was 1,767.6 ms in pass 1, and Gin's p50 was 307.0 ms and its p99 2,353.3 ms in pass 3.
- **Through the fake server, both Go servers added 0.3 to 0.7 ms up to 1,000 a second,** with every answer whole. The first token's added time is nearly the same, 0.2 to 0.6 ms, so it's paid before the first token. Gin added 0.1 to 0.2 ms more than `net/http` at 100 and 200 a second, and the same at 500 and 1,000. One of Gin's passes at 1,000 a second was disturbed: a p50 of 273.3 ms, 32.5 ms over the fake server's.
- **Neither Go server kept 2,000 a second through the fake server.** `net/http` reached 1,644 and 1,806 a second in two passes. In the third it kept the rate, but its median stream ended at 331.8 ms. Gin reached 1,304 to 1,866 a second. Both kept 2,000 from their in-process fakes in every pass. So on this machine, under 1 CPU, calling an upstream puts Go's ceiling between 1,000 and 2,000 a second.
- **Python added 5.5 ms over the fake server at 100 a second,** in every pass, and 4.7 ms to the first token. From its in-process fake its p50 was 243.5 ms, 3.5 ms past due, against Go's 1.0.
- **Calling an upstream halves Python's ceiling here.** From its in-process fake it kept 200 a second, and at 500 it reached 345 to 359 a second. Through the fake server, at 500 a second, it reached 175 to 177. At 200 it was already past its ceiling: the load generator sent every request, but they queued inside the backend, and its median stream ended at 1.29 to 1.45 s.
- **Two rows kept their load past a ceiling:** Python at 200 a second, and `net/http`'s third pass at 2,000. Their added times, +1,086.9 and +91.0 ms, measure a queue, not what each request costs ([reading a table](#reading-a-table-of-runs)).
- **The only errors were timeouts,** past Python's ceiling: requests with no answer within 30 s. There were 863 to 916 a run from its in-process fake at 2,000 a second, and 233 to 247 and 1,201 to 1,210 through the fake server at 1,000 and 2,000. Every other request got a 200 and a whole answer.
- **The added time is as steady as the backend's own median, not steadier.** The fake server alone moved by 0.08 ms at most from one pass to the next, so taking it away changes little. Where a backend kept up, the two ranges were within 0.1 ms of each other (our reading of the 105 files).

**Through llama.cpp**

| Target | Load | Runs | p50, ms | p99, ms | First token p50, ms | Added p50, ms | Added first token, ms | Requests | Not 200 | Kept the load | All answers whole |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `llama-cpp alone` | 30, one at a time | 3 | 372.8 (359.3 to 378.4) | 442.2 (392.1 to 609.3) | 31.0 (29.9 to 32.1) | n/a | n/a | 90 | 0 | 3 of 3 | 3 of 3 |
| `python-fastapi` | 30, one at a time | 3 | 534.7 (357.0 to 550.2) | 712.5 (391.5 to 727.4) | 59.3 (32.1 to 60.7) | +161.9 (-2.3 to +171.8) | +28.2 (+2.1 to +28.6) | 90 | 0 | 3 of 3 | 3 of 3 |
| `go-nethttp` | 30, one at a time | 3 | 363.4 (356.0 to 384.8) | 511.2 (386.0 to 659.4) | 31.4 (31.1 to 33.0) | -3.3 (-15.0 to +12.0) | +1.2 (-0.7 to +1.9) | 90 | 0 | 3 of 3 | 3 of 3 |
| `go-gin` | 30, one at a time | 3 | 396.6 (386.5 to 519.5) | 478.0 (422.5 to 1492.8) | 34.3 (33.2 to 54.6) | +27.2 (+23.9 to +141.1) | +3.2 (+3.2 to +22.5) | 90 | 0 | 3 of 3 | 3 of 3 |

What these runs show:
- **Every request got a 200 and a whole answer.** Each backend's 30 answers came to the same bytes in every pass, so the seed held: 911 bytes each from Python and `net/http`, and 869 from Gin, whose events leave out the space after each colon, as the event-stream format allows (our run of both servers).
- **Through llama.cpp, a backend's cost doesn't show here either.** llama.cpp alone took 359.3 to 378.4 ms at the median, and the backends' added time ranged from -15.0 to +171.8 ms. Through the fake server, no backend added more than 5.5 ms where it kept up.
- **Three runs were slower for most of their requests:** Python's passes 2 and 3, and Gin's pass 3. Their p50 was 519.5 to 550.2 ms, and their first token 54.6 to 60.7 ms, against 356.0 to 396.6 ms and 31.1 to 34.3 ms in the other runs. Their fastest requests took 343.4 to 361.4 ms, near the other runs' 335.6 to 348.4, so the slowdown came during each run. A slowdown that large, first token included, is the model's own, not the backend's. Why it slowed isn't known: these runs, made before plan step 3.4, don't record the machine's load.

Beside the first numbers, made on the same machine six days before:
- **From their in-process fakes, both Go servers are where they were,** within 0.2 ms at every rate both runs measured.
- **Python's p50 at 100 a second is 0.3 ms later:** 243.5 ms, against 243.2. The fix to its fake's clock predicted about 0.5 ms (computed) ([0022](../spec/decisions/0022-the-python-fake-keeps-time-on-the-systems-monotonic-clock-not-uvloops.md)).
- **Python's ceiling from its in-process fake is higher:** 345 to 359 a second at 500, against 281 to 317. Why isn't known: these runs, made before plan step 3.4, don't record the backend's CPU.

What these numbers are:
- **For development.** Docker Desktop runs its containers in a VM, WSL 2, so its timing numbers don't reach the report ([0015](../spec/decisions/0015-keep-docker-and-take-the-reports-timing-numbers-from-native-linux.md)).
- **Not compared with the Mac's check above** ([0008](../spec/decisions/0008-run-anywhere-with-docker-and-record-the-machine.md)).
- **Under provisional limits and rates,** which plan steps 3.1 and 3.2 set.
- **With Python opening a new connection for every stream** through the fake server, a fault found and fixed on 2026-12-17 ([backends](backends.md#the-upstream-client)). Its numbers for streams through the fake server include that cost. On the idle Mac, the fix saved 0.6 ms at the median at 300 `stream-20` requests a second, and changed nothing that Python served ([below](#what-the-check-found)). How much it moved Python's ceiling here isn't known. llama.cpp's runs weren't affected: it closes its connection after each stream anyway.

## The first numbers, on 2026-11-10, on a Core i7-12850HX

Plan step 1.8's numbers: `docker compose run --rm runner`, the whole ladder, on the owner's second machine. The 36 runs are `runs/20261110T115536Z-python-fastapi-100rps.json` to `runs/20261110T122007Z-go-nethttp-2000rps.json`. The last started 24 min 31 s after the first. The files take 197,511 bytes, 5.4 to 5.6 kB each.

**The machine and the settings,** as every run's file records them:
- **The host,** from `BENCH_MACHINE`: "Intel Core i7-12850HX, 16 cores / 24 threads, 32 GiB RAM, Windows 11 Enterprise 25H2 (build 26200.9448), Docker Desktop (WSL 2)".
- **Docker** 29.7.2, as Docker Desktop, on kernel 6.18.33.2-microsoft-standard-WSL2, x86-64, with 24 CPUs and 15.4 GiB. Compose 5.1.4, the runner's own.
- **The timers** woke 0.10 to 0.17 ms late at the median before each run, and 0.22 to 0.77 ms at the p99.
- **The limits:** 1 CPU and 536,870,912 bytes for every backend, read back from Docker.
- **The workload:** `stream-20` as [above](#what-a-run-is), for 30 s after 5 s of warm-up, against the in-process fake.
- **The code:** commit `0fe92be`, with `"dirty": true` in every file ([below](#why-every-file-says-dirty)).

Each cell is the median over the three passes, with the range. The table is the runner's own, made again from the 36 files with `bench.runner.table`:

| Backend | Rate | Runs | p50, ms | p99, ms | Requests | Not 200 | Kept the rate |
|---|---|---|---|---|---|---|---|
| `python-fastapi` | 100/s | 3 | 243.2 (243.0 to 243.3) | 246.6 (246.0 to 258.0) | 9000 | 0 | 3 of 3 |
| `python-fastapi` | 500/s | 3 | 6922.2 (6003.9 to 8066.0) | 13181.9 (11936.4 to 14091.5) | 26860 | 0 | 0 of 3 |
| `python-fastapi` | 1000/s | 3 | 12042.2 (11442.1 to 12356.1) | 25044.4 (23730.6 to 25306.7) | 25743 | 0 | 0 of 3 |
| `python-fastapi` | 2000/s | 3 | 14781.7 (13295.0 to 16955.6) | 27798.1 (27169.7 to 27895.5) | 25246 | 3160 | 0 of 3 |
| `go-nethttp` | 100/s | 3 | 240.9 (240.9 to 240.9) | 241.7 (241.7 to 241.8) | 9000 | 0 | 3 of 3 |
| `go-nethttp` | 500/s | 3 | 240.8 (240.8 to 240.8) | 241.8 (241.7 to 241.8) | 45000 | 0 | 3 of 3 |
| `go-nethttp` | 1000/s | 3 | 240.9 (240.8 to 839.5) | 241.9 (241.7 to 5811.6) | 89595 | 0 | 2 of 3 |
| `go-nethttp` | 2000/s | 3 | 241.0 (241.0 to 241.6) | 244.1 (243.2 to 2081.5) | 179994 | 0 | 3 of 3 |
| `go-gin` | 100/s | 3 | 241.0 (240.9 to 241.0) | 241.8 (241.8 to 241.8) | 9000 | 0 | 3 of 3 |
| `go-gin` | 500/s | 3 | 240.8 (240.8 to 240.8) | 241.8 (241.7 to 276.1) | 45000 | 0 | 3 of 3 |
| `go-gin` | 1000/s | 3 | 240.9 (240.9 to 241.0) | 242.0 (242.0 to 283.9) | 89999 | 0 | 3 of 3 |
| `go-gin` | 2000/s | 3 | 241.3 (241.3 to 241.4) | 345.8 (298.6 to 412.9) | 179996 | 0 | 3 of 3 |

What the runs show:
- **Both Go servers kept their rate in 23 runs of 24,** with a p50 of 240.8 to 241.6 ms against the 240 ms due, and no error in any run.
- **One stretch of pass 1 was disturbed.**
  - `go-nethttp` at 1,000 a second, started at 11:59:54Z, sent 29,596 of the 30,000 requests due, with a p50 of 839.5 ms and a p99 of 5,811.6 ms.
  - The next run, at 2,000 a second, kept its rate and its p50, 241.6 ms, but its p99 was 2,081.5 ms.
  - In passes 2 and 3, the same two runs had a p99 of 244.1 ms at most.
  - The timer probe before each read as in the other runs: 0.12 and 0.13 ms at the median.
  - The cause is unknown: these runs, made before plan step 3.4, don't record the backend's CPU or the machine's load. The medians leave the stretch out, and the ranges show it.
- **At 2,000 a second, Gin's p99 was 298.6 to 412.9 ms in all three passes,** against 243.2 and 244.1 ms for `net/http` in its two undisturbed passes. Below that rate nothing separates the two: the medians of their p50 and of their p99 are within 0.1 ms of each other.
- **Python kept 100 a second only.** There its p50 was 243.2 ms, 2.2 to 2.3 ms above Go's. Its first byte came at 52.2 to 52.4 ms at the median, against 50.8 to 50.9 ms for Go, due at 50 ms.
- **Above that, Python answered about 300 streams a second:** 281 to 317 at 500 a second, and 284 to 290 at 1,000. The rest waited in oha: at 500 a second the p50 was 6.0 to 8.1 s. At 2,000 a second, 981 to 1,135 requests in each run had no answer after 30 s. No run had a connection error. These runs' percentiles leave out the requests never sent ([reading a failed run](#a-check-of-the-ladder-on-2026-11-10)).
- **The ladder's steps are too wide for Python on this machine:** it runs out somewhere between 100 and 500 a second. Plan step 3.2's rates need points in between.

What these numbers are:
- **For development.** Docker Desktop runs its containers in a VM, WSL 2, so its timing numbers don't reach the report ([0015](../spec/decisions/0015-keep-docker-and-take-the-reports-timing-numbers-from-native-linux.md)). This VM's timers woke within 0.2 ms at the median, though.
- **Not compared with the Mac's check above** ([0008](../spec/decisions/0008-run-anywhere-with-docker-and-record-the-machine.md)).
- **Under provisional limits and rates,** which plan steps 3.1 and 3.2 set.
- **Made before the Python fake's clock was fixed.** Its tokens could then leave up to 2 ms before their time, so Python's latencies here are slightly flattering, by about 0.5 ms on average (computed). The Go fakes weren't affected ([0022](../spec/decisions/0022-the-python-fake-keeps-time-on-the-systems-monotonic-clock-not-uvloops.md)).

### Why every file says dirty

Every one of the 36 files has `"dirty": true`, which says a tracked file differed from commit `0fe92be`. The cause, reproduced on the Mac on 2026-11-10 and confirmed on that machine (below):
- **Git for Windows checks text files out with CRLF line endings,** from a `core.autocrlf` it sets in its system-wide config, outside the repository.
- **The runner reads the repository from inside a container,** where that setting can't be seen. So each file's CRLF content looks like a change.
- **A clone made that way read as dirty,** in 180 of its 183 tracked files, at commit `5f11cb7`. The same clone with the setting in its own config, and a clone with LF endings, read as clean.

**Checked on that machine by the owner, 2026-11-10:** `git status` says the tree is clean, and `git config --show-origin core.autocrlf` says `true`. That fits the cause, and the file that sets it is `C:/Program Files/Git/etc/gitconfig`, Git for Windows' system-wide config, outside the repository.

**The fix** is a `.gitattributes` that keeps LF endings on every system ([0021](../spec/decisions/0021-keep-lf-line-endings-on-every-system-with-a-gitattributes.md)). A clone made before it needs checking out again, with the four commands in that record. On the Mac, a clone made the way Git for Windows makes one then had no CRLF file, and read as clean. The 36 runs stay as they are. The 105 runs made there on 2026-11-16, after the four commands, all say `"dirty": false` ([above](#the-upstreams-numbers-on-2026-11-16-on-a-core-i7-12850hx)).
