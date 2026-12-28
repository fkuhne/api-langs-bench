# 0043. The report's tables: one common rate, and no rate the upstream can't serve alone

- Status: Accepted
- Date: 2026-12-28

## Context

Plan step 6.2 writes the report. The runner's tables list every run, which suits checking a run and not reading a comparison. Drafting the report before the full run shows whether a measurement is missing while it's cheap to add.

A check on 2026-12-28 also showed a trap. At 1,000 `stream-long` requests a second, the fake server alone fell behind on the Mac: a p50 of 10,013 ms, for answers due at 2,540. Every backend failed there too, and three were killed at their memory limit. Those numbers say nothing about the backends (R4).

## Decision

**`docker compose run --rm report` prints the report's tables from the saved runs** ([`report.py`](../../bench/bench/report.py)). For each workload and upstream, it answers three questions, and a last table gives the footprint:

1. **How much it serves:** the ceiling, or the highest rate served when none was searched for.
2. **What it adds:** the times less the upstream's own, at one common rate, the highest that every backend served in every pass. A backend past its ceiling is slow for that reason alone, so its times there compare nothing.
3. **What it costs:** the CPU a request and the highest memory, at each rate it served.

**Rates the upstream alone didn't serve are left out,** and the table says so. A ceiling at such a rate or past it is marked.

It takes the last full run, or the sets it's given, and refuses sets of different machines ([0008](0008-run-anywhere-with-docker-and-record-the-machine.md)).

## Alternatives considered

| Option | Why we didn't choose it |
|---|---|
| The runner's tables, copied | Every rate of every backend: the reader does the comparison |
| Tables written by hand | They can't be made again from the runs, and a slip isn't seen |
| A rate for each backend, such as half its ceiling | Each at the same strain. But the times would come from different loads |

## Consequences

- The slowest backend sets the common rate. The table of costs shows the others further up.
- On a machine whose fake server serves less than a backend, the ceiling isn't known, only a floor for it. The report's machine needs helpers' cores enough for the fake server to serve every workload's rates alone.

## Assumptions to verify

- [ ] The report's machine serves every workload's fixed rates from the fake server alone. Check before its full run, with `docker compose run --rm runner --upstream fake-server --workload stream-long --rate 1000 --passes 1`.

## Sources

- The run `20261228T043841Z-fake-server-alone-stream-long-1000rps`.
