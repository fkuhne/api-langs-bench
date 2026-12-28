# 0038. The Java backend: Spring Boot on virtual threads, with Apache HttpClient

- Status: Accepted
- Date: 2026-12-28

## Context

Java is the last language added before the first report ([0033](0033-rust-java-and-javascript-before-the-first-report-the-remote-upstream-and-conversations-after.md)). It needs a web framework, an HTTP client for the upstream, and gates as strict as the others' ([0013](0013-gates-equally-strict-for-every-language.md)), in the ecosystem's documented production set-up ([0027](0027-fairness-1-cpu-and-512-mib-each-helpers-on-other-cores-production-set-ups-without-request-logs.md)).

## Decision

[`backends/java/`](../../backends/java/), the service `java-spring`, on `127.0.0.1:8005`:
- **Spring Boot 4.2.1, with Spring MVC on Tomcat 11.0.30,** on Java 25, a release with long-term support.
- **A virtual thread for each request,** with `spring.threads.virtual.enabled`. The code blocks and stays simple, and a waiting stream holds no thread of the system's.
- **Apache HttpClient 5.6.5** for the upstream. Its pool bounds the open connections with one setting. A stream stopped early aborts its request: closing the response alone first reads the rest of it (its `ChunkedInputStream`), so the model would go on.
- **The JVM's heap at 75% of the container's memory,** through `JDK_JAVA_OPTIONS` in Compose, from `JAVA_HEAP_PERCENT`, as Microsoft's guide to Java in containers advises. The JVM's default is a quarter. It's the counterpart of Go's `GOMEMLIMIT` ([0030](0030-the-go-backends-set-gomemlimit-10-under-their-memory-limit-from-a-setting-in-compose.md)).
- **`-XX:+ExitOnOutOfMemoryError`,** which the Paketo buildpacks that Spring Boot builds images with set. Without it, a JVM out of heap stayed up and stopped answering (our run).
- **The garbage collector the JVM picks:** the serial one, under 1 CPU.
- **The gates:** google-java-format, through Spotless; javac's warnings, Error Prone and NullAway, all as errors; and the tests, with 90% of lines covered, by JaCoCo.
- **The conformance suite warms every backend up before it times its pace:** 100 rounds of short requests, from 10 clients. The tolerance stays as it was.

## Alternatives considered

| Option | Why we didn't choose it |
|---|---|
| Spring WebFlux | The reactive style, for the same waiting that virtual threads now do with plain code |
| Quarkus, Micronaut, Helidon | One framework per language for now, and Spring Boot is the usual choice (unchecked: no survey was read) |
| The JDK's own `HttpClient` | No setting for how many HTTP/1.1 connections it opens |
| The AOT cache | Spring Boot's guide offers it as an addition, for a faster start. It's no part of the plain image |
| A wider tolerance for the pace | At 20 ms, one gap, a fake one token late would pass |

## Consequences

- **Tomcat holds about 105 KB of heap for each open request** (computed from a histogram: 133 MB with 1,000 open). A 384 MiB heap then holds about 3,000 to 3,500, and past that the backend stops. The runner reports it, as when Go's servers are killed.
- **Tomcat's other defaults stay:** 8,192 connections, and a connection closed after 100 requests.
- **Maven has no lockfile.** Spring Boot's parent and `pom.xml` name an exact version for everything.
- **A client that leaves is noticed at the next write,** since the Servlet API doesn't say so earlier.

## Assumptions to verify

- [x] A quarter of the memory is enough for all but the heap. *It isn't:* the backend was killed at its limit at 1,000 streams a second, and the heap is now 60% ([0041](0041-the-jvms-heap-at-60-of-the-containers-memory.md)).

## Sources

- [Spring Boot's Dockerfiles](https://docs.spring.io/spring-boot/reference/packaging/container-images/dockerfiles.html) and [properties](https://docs.spring.io/spring-boot/appendix/application-properties/index.html); [Microsoft on Java in containers](https://learn.microsoft.com/en-us/azure/developer/java/containers/overview); [Paketo's Liberica buildpack](https://github.com/paketo-buildpacks/bellsoft-liberica); [HttpCore's `ChunkedInputStream`](https://github.com/apache/httpcomponents-core/blob/rel/v5.4.4/httpcore5/src/main/java/org/apache/hc/core5/http/impl/io/ChunkedInputStream.java). All read on 2026-12-27 and 28.
- Our own runs, on the same days: 31 tests, 95.6% of lines covered. The conformance suite caught one fault: `5e0` was sent on as `5`. Before the warm-up, the pace checks failed on a JVM still compiling; after it, they passed three times out of three.
