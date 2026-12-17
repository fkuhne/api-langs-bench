# 0028. The workloads: whole, streamed and long streams at fixed rates, and a ceiling by one rule

- Status: Accepted
- Date: 2026-12-15

## Context

Plan step 3.2 sets the workloads: whole and streamed requests at fixed rates (R7), a ramp to each backend's ceiling by a written rule (R10), and many streams open at once ([product](../product.md#what-it-is)). Until now the runner sent one workload, `stream-20`, at 100 to 2,000 requests a second, rates left provisional by [0020](0020-the-first-numbers-a-ladder-of-rates-under-provisional-limits-three-passes.md) and [0026](0026-runs-against-the-local-upstreams-the-upstream-alone-as-the-baseline.md). A backend's ceiling was known only to lie between two of them. And keeping the load isn't a ceiling: Python at 200 a second through the fake server sent every request, while they queued inside it, 1,086.9 ms at the median ([runner](../../docs/runner.md#the-upstreams-numbers-on-2026-11-16-on-a-core-i7-12850hx)).

What was read on 2026-12-15:
- **k6's breakpoint-testing guide** ramps the load "slowly", continuously, with its `ramping-arrival-rate` executor, and stops the test on a threshold, with `abortOnFail`. It gives no threshold values: what counts as failing varies by team, such as degraded response times, timeouts or errors.
- **wrk2's README** counts a request's latency from when it should have been sent, as oha's `--latency-correction` does. It gives no rule for a ceiling.
- **oha 1.16.0's README:** `-q` sends at a fixed rate; bursts are ignored when a rate is set. It has no ramp.
- **uvicorn 0.54.0's settings:** `--timeout-keep-alive` closes a connection idle for 5 s by default.
- **Go 1.27.3's `net/http`:** at `MaxConnsPerHost`, "dials will block".
- **Not read:** Gil Tene's QCon 2015 slides, on throughput sustained within latency requirements, refused the download (403). No page read gave hosted models' tokens per second: OpenRouter's model pages showed prices, and Artificial Analysis showed time per task and time to the first token.

What was measured:
- **Below a ceiling the median stays close; past it, it runs away.** On the owner's Windows machine on 2026-11-16, every backend that kept up ended within 6.3 ms of the due time at the median, Python at 100 a second through the fake server the latest. Past a ceiling, from 52 ms to seconds.
- **The p99 is noisy there:** at 2,000 a second from its in-process fake, `net/http`'s p99 ranged from 247.6 to 1,767.6 ms over three passes, while its median moved by 0.5 ms.
- **Long streams on the Mac,** on 2026-11-16, not saved as runs: 250 tokens, one every 20 ms, due at 5,030 ms. Python's median ended 6.9 ms late with about 100 streams open, 5.0 with 200, 52.0 with 400 and 929.2 with 600. Go's `net/http` 2.9 ms with 1,000 and 7.4 with 2,000; with 4,000, 4,575 of 16,000 requests failed, and Docker logged an out-of-memory event for its container.
- **llama.cpp's own pace,** the median less the first token, over 19 tokens: about 13 ms a token on the Mac on 2026-11-13, and 18 ms on the Windows machine on 2026-11-16 (computed from the runs' medians).

## Decision

The runner sends three workloads at fixed rates, and finds each target's ceiling by one rule: the highest rate whose median answer ends within 10 ms of its due time, searched by halving the gap to within 5%.

**The workloads,** each from both fakes, with the fakes' first token at 50 ms and one more every 10 ms:

| Name | Request | Due | Rates, requests a second | Answers open at once |
|---|---|---|---|---|
| `stream-20` | `POST /api/chat/stream`, 20 tokens | 240 ms | 100, 200, 500, 1,000, 2,000 | 24 to 480 |
| `whole-20` | `POST /api/chat`, 20 tokens | 240 ms: the whole answer comes when its last token would have ([0010](0010-the-contract-ai-bootstraps-chat-in-text-paced-fakes-and-openapi-3-2.md)) | 100, 200, 500, 1,000, 2,000 | 24 to 480 |
| `stream-long` | `POST /api/chat/stream`, 250 tokens | 2,540 ms | 40, 100, 200, 400, 1,000 | about 100 to 2,540 |

`stream-long` keeps `stream-20`'s pace, so the two differ only in length. Through llama.cpp, `llama-20` stays as [0026](0026-runs-against-the-local-upstreams-the-upstream-alone-as-the-baseline.md) has it.

**A rate is served** when:
- the load generator sent 99% of the requests due;
- every answer was a 200, and whole;
- the median answer ended within 10 ms of its due time.

It's measured against the timetable, not a run of the upstream alone. The fake server's own lateness then costs every backend the same, and the search's rates need no run of the upstream alone.

**The ceiling** is the highest rate served below the lowest rate not served. In each pass, for each target and workload:
1. the workload's rates run, lowest first, as before;
2. if every one was served, the rate doubles, to 8,000 a second at most. Served there too, the ceiling reads "8,000 or more";
3. the gap between the highest rate served and the lowest not served is halved, with a run at its middle, until it's 5% of the lower rate or less;
4. if the lowest rate isn't served, the ceiling reads "below" it.

Each run is made as before: a fresh container, 5 s of warm-up, 30 s measured. The upstream alone gets its ceiling found too, which shows how far the fake server is from its own (R4). The table gives each target's ceiling as the median of the passes and its range, beside the streams open at it, the ceiling times the due time, and the p99 there.

**The connections:** the answers due open, plus one second of requests: the rate times the due time plus 1 s. Each connection then waits about a second between answers, whatever their length, under uvicorn's 5 s idle timeout. At 2,000 a second of `stream-20`, that's 2,480 connections, against 1,920 before.

**The upstream pool:** `LLM_MAX_CONNECTIONS` defaults to 10,000, not 1,000, in the contract, both backends and Compose. Go's client blocks a new connection at the limit, so 1,000 would hold every backend to 1,000 streams through the fake server.

**The command:**
- `--workload` names a workload, and may be given more than once. Without it, all three run.
- `--rate` sends only the rates it names, and searches no ceiling.
- **By default,** every workload's rates and ceiling, from both fakes, in three passes: about 8.5 hours, an overnight run (computed). One pass takes about 2.8 hours.

**A run's file** names its workload: `runs/<start>-<target>-<workload>-<load>.json`. It records whether its rate was one of the workload's, one the search chose, or one asked for with `--rate`. Its `schema` becomes 5.

## Alternatives considered

| Option | Why we didn't choose it |
|---|---|
| The p99 within 50 ms of the due time | The slowest users' view. But one disturbed pass moved a p99 by 1.5 s here, and the ceiling would move with it |
| The median within 10% of the due time | It scales with the answer's length, but allows 254 ms on a long stream |
| One slow, continuous ramp, as k6's guide advises | oha sends only fixed rates, so it needs k6 as a second load generator; and a queue built at one rate carries into the next |
| The rate up by 25% at a time, to the first failure | 10 to 20 runs a target, for 25% precision |
| More fixed rates, and no search | Ten rates double the time, for 50% precision |
| `stream-long` at 20 ms a token, a hosted model's pace | Unchecked: no page read gave hosted models' speeds, and our llama.cpp ran 13 to 18 ms |
| Slow streams, one token a second | Only the cost of holding a stream open; memory is plan step 3.4's anyway |
| A fixed number of streams, each client sending again when one ends | Exactly N open, but a closed loop hides waiting (R7) |
| Connections at four times the answers open | A connection would wait about 7.6 s between `stream-long`'s answers, past uvicorn's 5 s. In step 1.8, Python closed idle connections and lost 717 of 3,750 requests ([0020](0020-the-first-numbers-a-ladder-of-rates-under-provisional-limits-three-passes.md)) |
| `stream-20` alone by default | About 2.7 hours, but the default command wouldn't make every number (R14) |
| Ceilings only when asked | About 4 hours, for the same reason |

## Consequences

- A full run takes about 8.5 hours, against 72 minutes. Each run is saved as it ends, so an interruption loses only the closing table; plan step 3.5 makes the runner resumable.
- A full run writes about 690 files, about 4 MB (computed, at 5.7 kB a file).
- Runs made before this record have `schema` 4 or less, and no workload in their names.
- The contract's default pool changes, so both backends and their tests change with it.
- It answers [0010](0010-the-contract-ai-bootstraps-chat-in-text-paced-fakes-and-openapi-3-2.md)'s "the workloads set the pace", [0018](0018-the-first-runner-oha-as-the-load-generator-one-streamed-workload-and-runs-committed-as-json.md)'s "plan step 3.2 sets the real workloads", and the rates and connections [0020](0020-the-first-numbers-a-ladder-of-rates-under-provisional-limits-three-passes.md) and [0026](0026-runs-against-the-local-upstreams-the-upstream-alone-as-the-baseline.md) left provisional.

## Assumptions to verify

- [x] Past a ceiling, the median ends far more than 10 ms late within 30 s, so the margin's value hardly moves the ceiling. So far, below every ceiling within 6.3 ms, and past it 52 ms or more. To check with this step's runs. *2026-12-17: it didn't hold everywhere. In the check on the Mac, past some ceilings the median rose a few milliseconds at a time, with the load kept. Gin's `stream-20` from its in-process fake ended 1.9 ms late at 4,000 a second, 6.7 at 5,000, 17.0 at 5,500 and 33.3 at 6,000. With a 20 ms margin, its ceiling would have been 5,500 or more, not 5,000 (computed from the runs). Elsewhere the median jumped, as assumed: `net/http` from its in-process fake ended 1.7 ms late at 387 `stream-long` requests a second, and 5,896 ms at 400. So the margin is part of what a ceiling means: the highest rate served with at most 10 ms added at the median ([runner](../../docs/runner.md#what-the-check-found)). The owner kept 10 ms on 2026-12-17: one rule for every backend, with each ceiling's median beside it.*
- [ ] The search finds the same ceiling from pass to pass, within its 5%, on the machine that makes the numbers. To check with the first full run. *2026-12-17: on the Mac, in use, it didn't, from one check to the next. With the same code, Python's `stream-20` ceiling from its in-process fake came out at 687, 462 and 577 requests a second, and `net/http`'s `stream-long` at 643, 606 and 387.*
- [ ] The load generator keeps 8,000 requests a second on the helpers' cores, with up to 9,920 connections for `stream-20` and 28,320 for `stream-long` (computed). *2026-12-17: half checked. It kept 8,000 `whole-20` requests a second with 9,920 connections: 239,994 of 240,000 sent, to the fake server alone. No target served `stream-20` at 8,000, and `stream-long` never went past 1,000 a second, 3,540 connections, so neither was tested.*
- [ ] A `stream-long` run holds its answers due open for most of its 30 s. Each run starts with none open, and they build up over its first 2.54 s (computed).
- [x] 10,000 upstream connections bind no backend before its own ceiling. *2026-12-17: none came near. The most answers open at a ceiling through the fake server was 1,800: Gin's, at 7,500 `whole-20` requests a second (computed from the rate and the due time). The Go servers ran out of their 512 MiB first, at 7,250 to 8,000 a second.*

## Learned while building it

The first check, on the Mac on 2026-12-15, one pass from the in-process fake and `stream-long` through the fake server, from commit `8cd05b7`, found two faults in the runner. Its 110 runs weren't committed, as with plan step 2.4's first check.
- **The load generator ran out of source ports past 4,375 requests a second.** Both Go servers failed 18,166 to 41,783 requests a run from 4,500 to 8,000 a second, of `stream-20` and of `whole-20`, with "Cannot assign requested address (os error 99)". Each run's warm-up and measurement close all their connections when oha ends. Each then waits about 60 s in TIME-WAIT, runs come every 40 s, and each new backend container gets the same address. So two or three runs' connections held more than the runner's 28,232 ports, 32,768 to 60,999: 31,000 at 4,500 a second, after 6,000 and 5,000 (computed). Alone, oha at 4,500 a second held 11,160 sockets and failed nothing. The runner's container now reuses a port in TIME-WAIT, `net.ipv4.tcp_tw_reuse=1`, and takes its ports from 1,024 to 65,535, in its own network namespace only. So set, `go-nethttp` served `whole-20` at 4,500, 5,000, 6,000 and 8,000 a second, every answer whole. The default range couldn't have held `stream-long` at 8,000 a second anyway: 28,320 connections.
- **A backend killed for its memory ended the run.** At 1,000 `stream-long` requests a second through the fake server, about 2,540 streams open each way, `go-nethttp` went past its 512 MiB: Docker logged an `oom` event, and exit 137. The runner read its limits after the load, from a container no longer there, and stopped. It now reads them before, records whether each container stopped, with its exit code and whether its memory limit killed it, and goes on. Such a run isn't served.
- **Go's garbage collector doesn't know the container's memory limit.** Go's GC guide advises `GOMEMLIMIT` for "a web service into containers with a fixed amount of available memory", and no release note from Go 1.25 to 1.27 sets it from the container. Our Go backends don't set it. Whether they should is [0027](0027-fairness-1-cpu-and-512-mib-each-helpers-on-other-cores-production-set-ups-without-request-logs.md)'s rule to apply, and the owner's to decide.

The second check, on the Mac on 2026-12-15, a full pass from commit `bc5a481`, found two more faults. Its 137 runs weren't committed either.
- **A backend killed during the warm-up failed the load generator too.** At 8,000 `whole-20` requests a second through the fake server, `go-nethttp` went past its memory within the warm-up. oha then stopped with "DNS error: no records found for go-nethttp", since the name had gone with the container. The runner took that for its own error, and stopped. Now a failed load with a stopped backend or upstream is saved, and not served, and the runner goes on. With both running, it still stops.
- **The Mac slept, on battery,** from 20:14 to 20:31 and from 21:24 to 22:19 UTC, by macOS's power log, and Docker's VM slept with it. The runs those spanned measured the pause. The fake server alone at 4,000 `stream-20` requests a second sent 67,669 of 120,000, with a p50 of 15 s. Each run now records `asleep_s`: how far the wall clock ran ahead of the monotonic clock, which stops while the VM sleeps. A run with 1 s or more is made again, up to three times, and left out of the tables. The check after it ran under `caffeinate`, on power, and no run slept.

The third check, on 2026-12-17, one pass from commit `0b35b97`, is in [the runner's notes](../../docs/runner.md#a-check-of-the-workloads-on-2026-12-17), with its runs. It found a fault in a backend, not in the runner:
- **Python opened a new connection to the fake server for every stream,** against the contract. It stopped reading at `[DONE]`, before the body's end, and httpx2 closes a connection whose answer wasn't read to the end. At 100 `stream-20` requests a second through the fake server, one answer in ten took 5.5 s or more. Fixed in `bd16310` as the OpenAI SDK does it, by reading on after `[DONE]` ([backends](../../docs/backends.md#the-upstream-client)). Every Python stream through the fake server before it paid for a new connection, in plan step 2.4 too. On the idle Mac, the fix ended streams 0.6 ms sooner at the median, at 300 `stream-20` requests a second, and both versions served that rate. Both also stalled for several seconds now and then, at 40 `stream-long` requests a second, for a reason not yet known.
- **One pass took 2 h 29 min 36 s:** 194 runs, 46 s each on average. So three passes take about 7.5 hours and write about 580 files, about 3.5 MB (computed). That's less than the 8.5 hours and 690 files computed above.

## Sources

- [k6's breakpoint testing](https://grafana.com/docs/k6/latest/testing-guides/test-types/breakpoint-testing/), read on 2026-12-15.
- [wrk2's README](https://github.com/giltene/wrk2/blob/master/README.md), read on 2026-12-15.
- [oha 1.16.0's README](https://github.com/hatoo/oha/blob/v1.16.0/README.md), read on 2026-12-15.
- [uvicorn 0.54.0's settings](https://github.com/encode/uvicorn/blob/0.54.0/docs/settings.md), read on 2026-12-15.
- [Go 1.27.3's `net/http/transport.go`](https://github.com/golang/go/blob/go1.27.3/src/net/http/transport.go), `MaxConnsPerHost`, read on 2026-12-15.
- Tried and not read, on 2026-12-15: [Gil Tene's QCon SF 2015 slides](https://videog.infoq.com/downloads/pdfdownloads/presentations/QConSF2015-GilTene-HowNOTtomeasureLatency.pdf) (403); [OpenRouter's gpt-oss-120b page](https://openrouter.ai/openai/gpt-oss-120b) and [Artificial Analysis's gpt-oss-120b providers](https://artificialanalysis.ai/models/gpt-oss-120b/providers), for tokens per second.
- The owner's runs of 2026-11-16, and the Mac's of 2026-11-13 ([runner](../../docs/runner.md)).
- Sketches on the Mac on 2026-11-16, with long streams.
- The owner's picks, 2026-12-15.
- Read on 2026-12-17, for the fault the third check found: openai-python's [`_streaming.py`](https://github.com/openai/openai-python/blob/main/src/openai/_streaming.py), `AsyncStream`, on its `main` branch; Go's [`net/http`](https://pkg.go.dev/net/http), `Client.Do` and `Response.Body`, for go1.27.5; and `_response_closed` in httpcore2 2.13.1's `_async/http11.py`, in the Python backend's image.
- macOS's power log, `pmset -g log`, read after the second and third checks.
- Read on 2026-12-15, for the faults the first check found: the kernel's [`include/net/tcp.h`](https://raw.githubusercontent.com/torvalds/linux/master/include/net/tcp.h), `TCP_TIMEWAIT_LEN`; the kernel's [ip-sysctl page](https://docs.kernel.org/networking/ip-sysctl.html), `tcp_tw_reuse` and `ip_local_port_range`, through a summary of the page; [Compose's `sysctls`](https://docs.docker.com/reference/compose-file/container-spec/) and [`docker run --sysctl`](https://docs.docker.com/reference/cli/docker/container/run/), through a summary; [Go's GC guide](https://go.dev/doc/gc-guide), its memory limit; and the release notes of [Go 1.25](https://go.dev/doc/go1.25), [1.26](https://go.dev/doc/go1.26) and [1.27](https://go.dev/doc/go1.27).
