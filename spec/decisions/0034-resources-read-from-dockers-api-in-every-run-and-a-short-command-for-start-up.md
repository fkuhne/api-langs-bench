# 0034. Resources: read from Docker's API in every run, and a short command for start-up

- Status: Accepted
- Date: 2026-12-27

## Context

R11 asks for each backend's memory, idle and peak, its CPU, its image's size and its start-up time. Until now a run held none of them, so several notes end in "why isn't known". Two decisions already shape the answer:
- every backend has 1 CPU and 512 MiB ([0027](0027-fairness-1-cpu-and-512-mib-each-helpers-on-other-cores-production-set-ups-without-request-logs.md)), so what matters is how much of that each request takes, and when the limit holds a backend back;
- it has to work on any machine with Docker ([0008](0008-run-anywhere-with-docker-and-record-the-machine.md)).

Tried on the Mac on 2026-12-27:

| Way to read | Time for one reading | Highest memory |
|---|---|---|
| Docker's Engine API, over the socket the runner already holds | 0.6 ms at the median, 2.1 ms at most | The highest reading |
| The kernel's own files, from a mount of `/sys/fs/cgroup` | 0.02 ms | Exact: `memory.peak` |
| `docker stats --no-stream` | 2.1 s | The highest reading |

**The healthchecks got in the way.** Compose checks each container's health every 30 s, by running a process inside it. Read over 35 s with no load, one check cost Python about 180 ms of CPU and 12.7 MiB of memory while it lasted, and Gin 17.5 ms and 0.1 MiB. One would fall in most 30 s runs.

## Decision

**In every run,** with no added running time ([`resources.py`](../../bench/bench/resources.py)):
- **Read through Docker's API,** ten times a second while the load is sent: the backend, and the upstream when it's a container of its own.
- **Memory** is counted as `docker stats` does: usage less the inactive file cache. A run keeps the first reading, the median and the highest, and splits the highest into the process's own memory, files, sockets' buffers and the rest.
- **CPU** comes from the kernel's counters, at the start and the end: the CPU time, the CPUs used on average, and the CPU time of each answer given, the probe's included. A backend killed during a run is measured over the time it lived.
- **The CPU limit's hold** comes from the same counters: the 100 ms periods in which the container ran, those in which it was held back, and for how long.
- **The whole machine's CPU,** from `/proc/stat`: how busy it was, and what its host kept from it.
- **No healthcheck during a run.** `HEALTHCHECK_INTERVAL` is a setting in Compose, 30 s by default. The runner sets 24 h, for every backend and the fake server. Docker still checks each second until the container is up, so `--wait` works as before.

**In a command of its own,** `docker compose run --rm footprint` ([`footprint.py`](../../bench/bench/footprint.py)), since none of it depends on the load:
- **Start-up:** each backend starts 10 times, each in a new container. The time runs from asking Docker to start it until `/api/health/ready` first answers 200, asked every 2 ms. Docker answers the request to start once the process runs, so the file gives that moment too, and the table what each backend took after it.
- **Idle memory:** read 5 s after it's ready, in the last three starts.
- **Image:** the bytes of `docker export`, so unpacked. `docker image inspect` gives a compressed size with one of Docker's image stores and an unpacked one with the other.
- One file in `runs/` holds it all, named `…-footprint.json`.

Run files with this are schema 9.

## Alternatives considered

| Option | Why we didn't choose it |
|---|---|
| The kernel's files | Exact, but they need a mount of the host's `/sys/fs/cgroup`, whose layout depends on Docker's cgroup driver. Not tried on Docker Desktop. |
| `docker stats` | One reading takes 2 s, so a 30 s run would get about 14. |
| CPU as a percentage alone | It says little at different rates. The CPU time of a request, given beside it, compares backends at the same rate. |
| Start-up in every run | Each run starts a new container, so it would come free. But Compose's own work and its one-second health polling would be in it. |
| The runner takes the healthchecks' cost off | It differs by backend and by run, and a peak can't be corrected. |

## Consequences

- A spike in memory between two readings, 100 ms apart, is missed. A backend killed for its memory is still told by its exit.
- **A request's CPU time depends on the rate,** so backends compare only at the same one. Python's fell from 8.1 ms at 50 streams a second to 3.2 ms at 200 ([runner](../../docs/runner.md#the-check-on-2026-12-27)).
- A new language's healthcheck may be as costly as it likes: it no longer counts, except in the first second of a start.
- Runs before schema 9 have no such numbers, and ran with a healthcheck inside most of them.

## Assumptions to verify

- [x] The numbers agree with `docker stats`. To check once by hand (R11). *2026-12-27: memory within 0.2 MiB, and CPU within 4.2 points of a CPU's 100, over four runs ([runner](../../docs/runner.md#the-check-on-2026-12-27)).*
- [ ] Reading ten times a second doesn't change what a run measures. Docker's daemon does the work, on no pinned core.
- [ ] Docker Desktop on Windows gives the same fields. It runs cgroup v2 in WSL 2; the code needs cgroup v2, and fails at the first reading without it.

## Sources

All read on 2026-12-27:
- Docker's Engine API, v1.51: `GET /containers/{id}/stats`, with `one-shot`, and the note that `max_usage` is missing on cgroup v2.
- Docker's `docker container stats` page: on cgroup v2, the CLI takes `inactive_file` off the usage.
- The kernel's [cgroup v2 documentation](https://docs.kernel.org/admin-guide/cgroup-v2.html): `memory.stat`, `memory.peak`, and `cpu.stat`'s `nr_periods`, `nr_throttled` and `throttled_usec`.
- Our own readings on the Mac, given above.
