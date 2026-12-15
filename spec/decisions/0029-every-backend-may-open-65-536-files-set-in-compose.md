# 0029. Every backend may open 65,536 files, set in Compose

- Status: Accepted
- Date: 2026-12-15

## Context

Every backend runs under the same limits (R5). [0027](0027-fairness-1-cpu-and-512-mib-each-helpers-on-other-cores-production-set-ups-without-request-logs.md) set its CPU and memory. Preparing plan step 3.2's many open streams ([0028](0028-the-workloads-whole-streamed-and-long-streams-at-fixed-rates-and-a-ceiling-by-one-rule.md)) showed a limit it left out: how many files a backend's process may open. Each connection is one, and through the fake server each stream holds a second, to the upstream.

What was seen on 2026-11-16, on the development Mac, Docker 29.5.2 in Colima's VM, from each process's `/proc/1/limits`:
- **Python's uvicorn may open 1,024 files,** with a hard limit of 524,288.
- **Each Go server may open 524,287,** with the same hard limit.

What was read:
- **Go 1.19's release notes** (read on 2026-11-16): "Go programs that import package os now automatically increase the open file limit (`RLIMIT_NOFILE`) to the maximum allowed value; that is, they change the soft limit to match the hard limit."
- **Docker's `docker run --ulimit`** (read on 2026-12-15): with no values, a container's limits "are inherited from the default `ulimits` set on the daemon". **`dockerd`'s `--default-ulimit`** defaults to none. So a container's limit depends on each machine's Docker set-up.
- **Compose's container spec** (read on 2026-12-15): `ulimits` overrides a container's default limits, with a soft and a hard value. This is from a reader's summary of the page, not its own words.
- **Lennart Poettering, "File Descriptor Limits"** (2021-05-19, read on 2026-12-15): the soft limit stays at 1,024 for programs that still use `select()`. A program that needs many files should raise its soft limit to the hard one early in its start-up.
- **uvicorn 0.54.0's settings and deployment pages** (read on 2026-12-15) don't mention file limits.

What was run on the Mac, on 2026-11-16, not saved as runs: 200 streams a second of 10 tokens one second apart, about 1,800 open at once, with up to 3,000 connections:
- **Python failed 1,812 of 3,000 requests,** and 1,805 when run again. Its open files stayed at 1,024 for 7 s.
- **With 65,536,** set through Compose, it served all 3,000, with up to 2,824 files open.
- **Go's `net/http` served all 3,000** as it was.

## Decision

Every backend's container may open 65,536 files, soft and hard, set in Compose. Each run records the limit as Docker holds the container to it.

- **The same value as the runner's,** which [0020](0020-the-first-numbers-a-ladder-of-rates-under-provisional-limits-three-passes.md) set. At 8,000 requests a second of `stream-long`, the most [0028](0028-the-workloads-whole-streamed-and-long-streams-at-fixed-rates-and-a-ceiling-by-one-rule.md)'s search sends, a backend needs 28,320 connections from the load generator, and up to 10,000 to the upstream (computed).
- **Set by the deployment, not by the code,** so every backend gets the same limit on every machine, whatever its Docker inherits.
- **The helpers keep theirs:** the runner 65,536, and the fake server whatever Go raises it to.

## Alternatives considered

| Option | Why we didn't choose it |
|---|---|
| Each container's default | Python's results would measure each machine's Docker set-up, not Python: 1,024 on the Mac |
| Python raises its own limit at start-up, as Poettering advises and Go does | A change to one backend's code, and the limit would still be each machine's hard limit |
| A larger value, such as 1,048,576 | Nothing needs it: 65,536 covers the most connections the search sends, and memory runs out first |

## Consequences

- Python's process may now hold more than 1,000 connections. Go's starts with its soft limit at the hard one, so its own raise has nothing to do.
- A run's file records each backend's open-files limit, beside its CPUs, memory and cores (schema 5, with [0028](0028-the-workloads-whole-streamed-and-long-streams-at-fixed-rates-and-a-ceiling-by-one-rule.md)).
- It extends [0027](0027-fairness-1-cpu-and-512-mib-each-helpers-on-other-cores-production-set-ups-without-request-logs.md)'s limits; nothing of 0027 changes.

## Assumptions to verify

- [x] Every backend's process runs with 65,536 files, soft and hard. To check by hand in this step, from each process's `/proc/1/limits`. *2026-12-15, on the Mac: each backend's `/proc/1/limits` read 65,536 soft and 65,536 hard, and `docker inspect` gave the same. The fake server, left as it was, read 524,287 soft and 524,288 hard: Go's own raise.*
- [ ] 65,536 files bind no backend before its CPU or memory does.

## Sources

- [Go 1.19's release notes](https://go.dev/doc/go1.19), "Runtime", read on 2026-11-16.
- [Docker's `docker run` reference](https://docs.docker.com/reference/cli/docker/container/run/), "Set ulimits in container (--ulimit)", and [`dockerd`'s reference](https://docs.docker.com/reference/cli/dockerd/), "Default ulimit settings", read on 2026-12-15.
- [Compose's container spec](https://docs.docker.com/reference/compose-file/container-spec/), `ulimits`, read on 2026-12-15 through a summary.
- [Lennart Poettering, "File Descriptor Limits"](https://0pointer.net/blog/file-descriptor-limits.html), 2021-05-19, read on 2026-12-15.
- [uvicorn 0.54.0's settings](https://github.com/encode/uvicorn/blob/0.54.0/docs/settings.md) and [deployment](https://github.com/encode/uvicorn/blob/0.54.0/docs/deployment/index.md) pages, read on 2026-12-15.
- Our runs on the Mac, 2026-11-16.
- The owner's picks, 2026-12-15.
