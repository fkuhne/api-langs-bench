# 0030. The Go backends set GOMEMLIMIT 10% under their memory limit, from a setting in Compose

- Status: Accepted
- Date: 2026-12-17

## Context

Every backend runs under 512 MiB ([0027](0027-fairness-1-cpu-and-512-mib-each-helpers-on-other-cores-production-set-ups-without-request-logs.md)), in its ecosystem's documented production set-up, with "no setting for the garbage collector, buffers or threads that the documentation doesn't name for production". Go's garbage collector isn't told the container's limit, and Go's runtime doesn't read it from the container: no release note from Go 1.25 to 1.27 says so (read on 2026-12-15).

What the check of plan step 3.2's workloads saw, on the development Mac on 2026-12-17 ([runner](../../docs/runner.md#what-the-check-found)):
- **The Go servers were killed at their 512 MiB eight times,** all through the fake server: Gin at 4,000 `stream-20` requests a second; `net/http` at 7,250 to 8,000 `whole-20`, within the warm-up; Gin at 7,750 and 8,000 `whole-20`; both at 1,000 `stream-long`. From their in-process fakes, neither was.
- **The killed process held 459 to 474 MiB of anonymous memory,** in the four kills the VM's kernel log still held. The rest of the 512 MiB went to memory the Go runtime doesn't manage.

What was read on 2026-12-17:
- **Go's GC guide,** "Memory limit": the limit is "soft", and covers "the _total amount of memory that the Go runtime can use_". Its first suggested use is "the deployment of a web service into containers with a fixed amount of available memory", where "a good rule of thumb is to leave an additional 5-10% of headroom" "to account for memory sources the Go runtime is unaware of". It warns not to "set a memory limit to avoid out-of-memory conditions when a program is already close to its" limit, since that "effectively replaces an out-of-memory risk with a risk of severe application slowdown": thrashing.
- **Go's `runtime` package,** go1.27.5: "The GOMEMLIMIT variable sets a soft memory limit for the runtime." Its value is "a numeric value in bytes with an optional unit suffix", such as MiB. By default, no limit.
- **Python's `gc` module,** 3.15.3: collection starts when "the number of allocations minus the number of deallocations exceeds _threshold0_". It has no memory limit to set. Our backend runs Python 3.14.8.

## Decision

The Go backends run with `GOMEMLIMIT=460MiB`, 10% under their 512 MiB, set in Compose from a new setting, `GO_MEMORY_LIMIT`. Each run records it.

- **10%, the top of the guide's 5-10%,** since the killed process left 38 to 53 MiB of its limit to memory Go doesn't manage.
- **A setting beside `BACKEND_MEMORY`,** in `.env.example`, to change with it. Compose can't work out 90% of another setting.
- **Set by the deployment, not the code,** as the guide's environment variable, and as [0029](0029-every-backend-may-open-65-536-files-set-in-compose.md) sets the open files.
- **Python gets nothing:** its runtime has no such setting, and its documentation names none for production.
- **Recorded in each run,** beside the backend's other limits, from the container's settings: `go_memory_limit`, null for any other backend. A run's file becomes schema 6.

## Alternatives considered

| Option | Why we didn't choose it |
|---|---|
| No limit, as before | The guide names the limit for this very deployment, and 0027's rule follows the documentation. Without it, a Go server is killed where its garbage could have been collected |
| 5% headroom, 486 MiB | The killed process held up to 474 MiB, and left at least 38 MiB to memory Go doesn't manage |
| Each Go server reads the container's limit at start-up, and sets 90% of it in code, as libraries such as automemlimit do | It follows `BACKEND_MEMORY` by itself, but it's code in one backend that the documentation doesn't ask for, or a dependency |

## Consequences

- **Past its ceiling, a Go server may now slow down instead of being killed,** as the guide warns. Either way that rate isn't served, so no ceiling's rule changes. The runs show which one happened: a stopped backend, or a late median.
- **Changing `BACKEND_MEMORY` means changing `GO_MEMORY_LIMIT` too.** `.env.example` says so.
- **A run's file gains `go_memory_limit`** in each container's limits (schema 6). The runs made before it, schema 5 and earlier, ran without the limit.
- It applies [0027](0027-fairness-1-cpu-and-512-mib-each-helpers-on-other-cores-production-set-ups-without-request-logs.md)'s production set-up rule. Nothing of 0027 changes.

## Assumptions to verify

- [x] Each Go server runs with its limit at 460 MiB. To check from the runs' `go_memory_limit`, and by the next check's kills, or their absence. *2026-12-17: every Go run of the check below records `460MiB`. In its seven kills, the killed process held 411 to 459 MiB of anonymous memory, against 459 to 474 MiB without the limit (the VM's kernel log).*
- [x] With the limit, a Go server killed at 512 MiB in the check of 2026-12-17 isn't killed at the same rate. To check with those rates in this step. *2026-12-17: it didn't hold. On the Mac, through the fake server, from commit `c80502a`, 7 of the 8 Go runs at those rates were still killed at 512 MiB: `net/http` at 7,250 and 8,000 `whole-20` requests a second, 4,000 `stream-20` and 1,000 `stream-long`; Gin at 7,250 and 8,000 `whole-20` and 1,000 `stream-long`. Gin at 4,000 `stream-20` fell behind instead. The runtime kept to its limit, so what filled the rest of the container was memory it doesn't manage: most likely the kernel's buffers for thousands of connections, unchecked. So the limit doesn't change how a Go server fails past its ceiling; it stays because the documentation names it ([runner](../../docs/runner.md#gos-memory-limit-checked)).*
- [ ] Below their ceilings, the limit changes neither Go server's numbers: the collector works harder only near the limit. *2026-12-17: one run hints otherwise, and proves nothing. Gin was killed at 7,250 `whole-20` requests a second with the limit, while without it, in the check's pass, it served 7,500. To check with the first full run.*

## Sources

- [Go's GC guide](https://go.dev/doc/gc-guide), "Memory limit" and "Suggested uses", read on 2026-12-15 and 2026-12-17.
- [Go's `runtime` package](https://pkg.go.dev/runtime), "Environment Variables", go1.27.5, read on 2026-12-17.
- The release notes of [Go 1.25](https://go.dev/doc/go1.25), [1.26](https://go.dev/doc/go1.26) and [1.27](https://go.dev/doc/go1.27), read on 2026-12-15.
- [Python's `gc` module](https://docs.python.org/3/library/gc.html), 3.15.3, read on 2026-12-17.
- The check of the workloads on the Mac, 2026-12-17, its runs, and the VM's kernel log ([runner](../../docs/runner.md#a-check-of-the-workloads-on-2026-12-17)).
- The owner's pick, 2026-12-17.
