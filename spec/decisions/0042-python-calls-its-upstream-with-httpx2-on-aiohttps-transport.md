# 0042. Python calls its upstream with httpx2, on aiohttp's transport

- Status: Accepted
- Date: 2026-12-28

## Context

[0024](0024-each-backends-upstream-client-its-plain-http-client-one-pool-setting-no-retries.md) gave the Python backend httpx2 with its own connection pool, and turned aiohttp down as "reputed faster (unchecked)". Since then, Python has stalled for several seconds in some runs through the fake server, at rates it served in others, and the cause wasn't known ([runner](../../docs/runner.md#what-the-check-found)).

**The likely cause is the pool.** For each request, and again as each answer ends, httpcore2 2.13.1 goes through every connection it holds, and asks the system whether each idle one is still open (`_assign_requests_to_connections`, read in our image). So a request costs more as connections grow, and a short delay opens more of them. The queue then feeds itself.

**Measured on 2026-12-28,** on the owner's M3 in Colima's VM: `stream-20` through the fake server, 10 s of warm-up and then the seconds shown, one run each:

| Rate | Transport | p50, ms | p99, ms | CPU a request, ms |
|---|---|---|---|---|
| 200/s, 12 s | httpx2's own | 243.5 | 299.6 | 3.5 |
| | aiohttp's | 243.4 | 362.2 | 3.4 |
| 350/s, 10 s | httpx2's own | 1,085.0 | 3,153.2 | 3.9 |
| | aiohttp's | 242.5 | 333.5 | 2.2 |

The CPU a request is computed from the container's counter over the run. At 150 a second under a profiler, the pool's walk took 17% of the time.

**What the ecosystem says:** the OpenAI SDK's README: "For improved concurrency performance, you may also use `aiohttp` as the HTTPX2 transport."

## Decision

**The Python backend keeps httpx2, and gives it aiohttp's transport,** from `httpx-aiohttp` 0.3.0 on aiohttp 3.14.5, with the pool still bounded by `LLM_MAX_CONNECTIONS`. The rest of 0024 stands.

- **It's the ecosystem's documented set-up for this load,** which is [0027](0027-fairness-1-cpu-and-512-mib-each-helpers-on-other-cores-production-set-ups-without-request-logs.md)'s rule. Java and Node.js also call their upstream with a client picked for many connections: Apache HttpClient and undici.
- **The code that reads the answer doesn't change:** only the transport does.

## Alternatives considered

| Option | Why we didn't choose it |
|---|---|
| httpx2's own pool | The run would measure its walk through the connections, which the SDK's own documentation says how to avoid |
| aiohttp's client, without httpx2 | One layer less. But the code would be rewritten, and further from what the SDK runs on |
| A smaller pool | The walk gets shorter, but streams wait for a connection: it caps what Python serves |

## Consequences

- Python's numbers through an upstream from before this record aren't its numbers now. Those from its in-process fake stand.
- Twelve more packages in the lockfile. `httpx-aiohttp` also needs the first httpx, which the backend doesn't use.

## Assumptions to verify

- [x] It behaves the same. *Checked* on 2026-12-28: the backend's 154 tests and the conformance suite pass.
- [ ] The stalls are gone at every rate it serves. Check in the full run: its ceilings agree from pass to pass, within the search's 5%.

- [x] The gain holds in the runner's own runs. *Checked* on 2026-12-28: at 1,000 `stream-20` requests a second, the CPU a request went from 3.02 to 2.21 ms, and it now serves 500 ([runner](../../docs/runner.md#pythons-and-javas-fixes-checked)).

## Sources

- [The OpenAI SDK's README](https://github.com/openai/openai-python/blob/main/README.md), "With aiohttp", and PyPI's pages for `openai` 3.76.1, `aiohttp` and `httpx-aiohttp`, read on 2026-12-28.
- [NVIDIA NeMo Gym's note on aiohttp and httpx](https://docs.nvidia.com/nemo/gym/infrastructure/engineering-notes/aiohttp-vs-httpx), read on 2026-12-28: the same pool, in the first httpx, slowed with the requests waiting.
- Our measurements above, not saved as runs.
