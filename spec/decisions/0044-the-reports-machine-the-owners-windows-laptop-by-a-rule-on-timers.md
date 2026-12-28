# 0044. The report's machine: the owner's Windows laptop, by a rule on timers

- Status: Accepted
- Date: 2026-12-28

## Context

[0015](0015-keep-docker-and-take-the-reports-timing-numbers-from-native-linux.md) takes the report's timing numbers from native Linux only, because a Mac's Docker VM wakes its timers several milliseconds late, and later when idle than when busy. The owner has no machine that runs Linux natively.

The reason was the timers, not the VM. The owner's second machine, a Core i7-12850HX laptop on Windows 11 with Docker Desktop, runs containers in a VM too, and before each run on 2026-11-16 its timers woke 0.11 to 0.33 ms late at the median, and 0.25 to 1.24 ms at the p99 ([runner](../../docs/runner.md#the-upstreams-numbers-on-2026-11-16-on-a-core-i7-12850hx)). There the fake server alone kept 2,000 `stream-20` requests a second.

**What Windows doesn't promise is the core.** Since Windows 10 version 1803, client Windows uses Hyper-V's root scheduler, where "the NT scheduler manages all aspects of assigning work to system logical processors". WSL's settings give the VM a number of processors, and no way to name them. So `BACKEND_CPUSET` pins a backend to a virtual CPU, and Windows may run it on a fast core or a slow one, of which this CPU has eight each.

## Decision

- **The rule is the timers', not the system's:** a machine's times can be the report's when, before each run, its timers wake within 1 ms at the median. Every run already measures and records it. `docker compose run --rm report` says whether every run is within it. This replaces "native Linux only" in 0015; the rest of 0015 stands.
- **The report's machine is that laptop,** and the report says it runs Docker in a VM on Windows.
- **A rehearsal of about an hour comes first** ([runner](../../docs/runner.md#the-rehearsal)). It must show that the timers are within the rule, that the fake server alone serves every workload's fixed rates, and that a load's CPU a request agrees over three passes. If it doesn't agree, the cores are why, and the machine is chosen again.

## Alternatives considered

| Option | Why we didn't choose it |
|---|---|
| A rented server with 8 dedicated CPUs, about EUR 3 for 15 hours before VAT (computed) | It costs money, it's a VM too, with timers not yet measured, and it was shown as unavailable |
| GitHub's runners | Free. But a job ends after 6 hours, and a new machine each time isn't one machine |
| The Mac | Its timers wake 2 to 7 ms late |

## Consequences

- The report's numbers include Docker Desktop's VM, the same for every backend.
- The Mac stays the second machine, for what doesn't depend on timers.

## Assumptions to verify

- [ ] The laptop passes the rehearsal's three checks.
- [ ] Its timers stay within 1 ms through the whole full run, on power and with the lid open.

## Sources

- Microsoft: [Hyper-V's scheduler types](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/manage/manage-hyper-v-scheduler-types), and [WSL's settings](https://learn.microsoft.com/en-us/windows/wsl/wsl-config), read on 2026-12-28.
- [Hetzner's general-purpose servers](https://www.hetzner.com/cloud/general-purpose): 8 vCPUs at EUR 0.1891 an hour, and [GitHub's limits](https://docs.github.com/en/actions/reference/limits), read on 2026-12-28.
- The 105 runs of 2026-11-16.
