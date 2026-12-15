# 0028. The workloads: whole, streamed and long streams at fixed rates, and a ceiling by one rule

- Status: Proposed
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

- [ ] Past a ceiling, the median ends far more than 10 ms late within 30 s, so the margin's value hardly moves the ceiling. So far, below every ceiling within 6.3 ms, and past it 52 ms or more. To check with this step's runs.
- [ ] The search finds the same ceiling from pass to pass, within its 5%, on the machine that makes the numbers. To check with the first full run.
- [ ] The load generator keeps 8,000 requests a second on the helpers' cores, with up to 9,920 connections for `stream-20` and 28,320 for `stream-long` (computed).
- [ ] A `stream-long` run holds its answers due open for most of its 30 s. Each run starts with none open, and they build up over its first 2.54 s (computed).
- [ ] 10,000 upstream connections bind no backend before its own ceiling.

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
