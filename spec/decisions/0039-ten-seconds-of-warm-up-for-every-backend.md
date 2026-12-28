# 0039. Ten seconds of warm-up for every backend

- Status: Accepted
- Date: 2026-12-28

## Context

Each run sends its workload for 5 s before it counts anything ([0018](0018-the-first-runner-oha-as-the-load-generator-one-streamed-workload-and-runs-committed-as-json.md), [0028](0028-the-workloads-whole-streamed-and-long-streams-at-fixed-rates-and-a-ceiling-by-one-rule.md)). A JVM compiles its code as it runs, on the same CPU that serves. Were 5 s enough for it?

**Measured on 2026-12-28,** with the Java backend in a new container, 1 CPU and 512 MiB, sent 5 s of load after 5 s of load, on the Mac (Apple M3, Docker in Colima's VM with 4 CPUs). Each cell is the p99 in milliseconds, and the CPU used:

| Load | 0–5 s | 5–10 s | 10–15 s | 15–20 s | 20–25 s | 25–30 s | 30–35 s |
|---|---|---|---|---|---|---|---|
| Streams, 100 a second, due at 580 ms | 866, 66% | 603, 54% | 707, 50% | 666, 51% | 602, 42% | 635, 46% | 607, 45% |
| Streams, 500 a second, due at 580 ms | 1,389, 89% | 613, 69% | 629, 67% | 656, 62% | 638, 67% | 623, 63% | 614, 62% |
| Whole answers, 1,000 a second, due at 240 ms | 1,091, 84% | 1,273, 57% | 271, 49% | 307, 60% | 2,801, 104% | 759, 54% | 333, 47% |

One series each, on a Mac in use. The window at 20–25 s of the last row isn't explained: nothing says whether it's Java or the machine.

## Decision

**Every run's warm-up lasts 10 s,** for every backend, workload and rate. Each run's file records it, as `warmup_s`.

## Alternatives considered

| Option | Why we didn't choose it |
|---|---|
| Keep 5 s | At 1,000 a second, the second window's p99 was as high as the first's, and it would count |
| Longer for Java alone | No backend is treated alone ([0027](0027-fairness-1-cpu-and-512-mib-each-helpers-on-other-cores-production-set-ups-without-request-logs.md)) |
| 30 s | It would add about 2.5 hours to each pass (computed), for a few points of CPU |

## Consequences

- **A pass takes about 5 hours with six backends,** 51 s a run, and three take about 15 (computed). `--resume` spreads them.
- **Java's CPU still falls slowly after 10 s,** by a few points, so its CPU in a run is slightly high. The report says so.
- **Runs made before** had 5 s, and all are of Python and Go, which don't compile as they run.

## Assumptions to verify

- [ ] 10 s are enough on a quiet machine. Check in the full run: the p99 of Java's runs across the three passes.

## Sources

- Our own runs, above, not saved as runs.
