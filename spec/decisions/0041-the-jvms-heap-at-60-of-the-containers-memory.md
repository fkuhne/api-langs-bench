# 0041. The JVM's heap at 60% of the container's memory

- Status: Accepted
- Date: 2026-12-28

## Context

[0038](0038-the-java-backend-spring-boot-on-virtual-threads-with-apache-httpclient.md) set the Java backend's heap at 75% of its 512 MiB, from Microsoft's guide, and assumed the other quarter was enough. It wasn't. In the check of six backends on 2026-12-28, the kernel killed it at its memory limit twice (exit 137): at 2,000 streams a second from its own fake, and at only 1,000 through the fake server, a rate Go, Rust and Node.js served.

**What the JVM holds beyond its heap,** measured with its native memory tracking under 700 streams a second (our run, 2026-12-28): 101 MiB of code, classes, threads and compiler, and the container held 26 MiB more than the JVM counts. So about 127 MiB, and with a full heap of 384 MiB, 511 of the 512.

Go had the same problem, and got a limit 10% under the container's ([0030](0030-the-go-backends-set-gomemlimit-10-under-their-memory-limit-from-a-setting-in-compose.md)).

## Decision

**`JAVA_HEAP_PERCENT` is 60:** a heap of 307 MiB, and about 435 MiB in all when it's full (computed), within the 460 MiB Go is told. The rest of 0038 stands.

## Alternatives considered

| Option | Why we didn't choose it |
|---|---|
| Keep 75% | A backend killed for its settings says nothing about its language |
| 65% | About 460 MiB when full, with nothing left for the upstream's connections |
| Paketo's memory calculator | It keeps 240 MiB for code and 1 MiB for each of 250 threads (unchecked), which leaves no heap in 512 MiB |

## Consequences

- The heap fills sooner, so past its ceiling the backend stops for lack of heap (exit 3) instead of being killed.

## Assumptions to verify

- [x] It isn't killed at the rates it serves. *Checked* on 2026-12-28 with nine runs: at 1,000 streams a second from its own fake it peaked at 438 MiB, and through the fake server at 467, out of CPU but not killed ([runner](../../docs/runner.md#a-check-of-the-six-backends-on-2026-12-28)).

## Sources

- The runs `20261228T010755Z-java-spring-fake-stream-20-2000rps` and `20261228T012141Z-java-spring-fake-server-stream-20-1000rps`, and the measurement above, not saved as a run.
