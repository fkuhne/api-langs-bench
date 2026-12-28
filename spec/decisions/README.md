# Decision records

This folder records every decision that shapes the project, one file per decision. Each record states:
- the context;
- what we chose;
- the alternatives, and why we rejected them;
- the consequences;
- the assumptions we still have to verify.

**Statuses**
- **Proposed**: planned, but not yet confirmed by the owner or proven by an implementation. The commit that implements it flips it to Accepted, amending it if the implementation taught us something.
- **Accepted**: in force.
- **Superseded**: replaced by a later record, which it links to. It's kept for history.

**Adding a record**
1. Copy [`decision-template.md`](decision-template.md) to the next free number, e.g. `0002-short-title.md`.
2. Fill it in and add a row to the table below.
3. Commit it on its own, before or together with the change it justifies.

Don't rewrite a record to change its decision. Write a new record and mark the old one superseded. Ticking assumptions and adding evidence is fine. Never renumber: commits and other records cite records by number.

| # | Decision | Status | Date |
|---|---|---|---|
| [0001](0001-work-from-a-spec-and-record-every-decision.md) | Work from a spec and record every decision | Accepted | 2026-11-06 |
| [0002](0002-start-with-python-and-go-then-add-languages-one-at-a-time.md) | Start with Python and Go, then add languages one at a time | Superseded by [0033](0033-rust-java-and-javascript-before-the-first-report-the-remote-upstream-and-conversations-after.md) | 2026-11-06 |
| [0003](0003-every-backend-implements-ai-bootstraps-chat-api.md) | Every backend implements ai-bootstrap's chat API | Accepted | 2026-11-06 |
| [0004](0004-three-local-upstreams-llama-cpp-a-fake-server-and-an-in-process-fake.md) | Three local upstreams: llama.cpp, a fake server and an in-process fake | Proposed | 2026-11-06 |
| [0005](0005-conversations-on-postgresql-as-version-1s-last-backend-phase.md) | Conversations on PostgreSQL, as version 1's last backend phase | Proposed | 2026-11-06 |
| [0006](0006-a-remote-upstream-ollama-cloud-beside-a-local-imitation.md) | A remote upstream: Ollama Cloud, beside a local imitation | Proposed | 2026-11-06 |
| [0007](0007-a-web-ui-that-runs-the-benchmark-and-shows-its-results.md) | A web UI that runs the benchmark and shows its results | Accepted | 2026-11-06 |
| [0008](0008-run-anywhere-with-docker-and-record-the-machine.md) | Run anywhere with Docker, and record the machine | Proposed | 2026-11-06 |
| [0009](0009-publish-as-a-public-github-repository.md) | Publish as a public GitHub repository | Accepted | 2026-11-06 |
| [0010](0010-the-contract-ai-bootstraps-chat-in-text-paced-fakes-and-openapi-3-2.md) | The contract: ai-bootstrap's chat in text, paced fakes, and OpenAPI 3.2 | Accepted | 2026-11-06 |
| [0011](0011-lay-the-repository-out-by-role.md) | Lay the repository out by role | Accepted; Go's folder superseded by 0016 | 2026-11-06 |
| [0012](0012-write-the-evaluation-tool-in-python-apart-from-the-load-generator.md) | Write the evaluation tool in Python, apart from the load generator | Accepted | 2026-11-06 |
| [0013](0013-gates-equally-strict-for-every-language.md) | Gates equally strict for every language | Accepted | 2026-11-06 |
| [0014](0014-the-python-backend-fresh-from-the-contract-on-uvicorn-standard-and-fastapis-sse.md) | The Python backend: fresh from the contract, on uvicorn[standard] and FastAPI's SSE | Accepted | 2026-11-06 |
| [0015](0015-keep-docker-and-take-the-reports-timing-numbers-from-native-linux.md) | Keep Docker, and take the report's timing numbers from native Linux | Accepted | 2026-11-09 |
| [0016](0016-two-go-backends-net-http-and-gin-in-one-module.md) | Two Go backends, net/http and Gin, in one module | Accepted | 2026-11-09 |
| [0017](0017-the-conformance-suite-pytest-that-drives-compose-and-a-pace-rule-from-the-machines-timers.md) | The conformance suite: pytest that drives Compose, and a pace rule from the machine's timers | Accepted | 2026-11-09 |
| [0018](0018-the-first-runner-oha-as-the-load-generator-one-streamed-workload-and-runs-committed-as-json.md) | The first runner: oha as the load generator, one streamed workload, and runs committed as JSON | Accepted | 2026-11-09 |
| [0019](0019-ci-on-github-actions-five-jobs-on-x86-64-with-the-runners-own-docker.md) | CI on GitHub Actions: five jobs on x86-64, with the runner's own Docker | Accepted | 2026-11-09 |
| [0020](0020-the-first-numbers-a-ladder-of-rates-under-provisional-limits-three-passes.md) | The first numbers: a ladder of rates under provisional limits, in three passes | Accepted | 2026-11-10 |
| [0021](0021-keep-lf-line-endings-on-every-system-with-a-gitattributes.md) | Keep LF line endings on every system, with a `.gitattributes` | Accepted | 2026-11-10 |
| [0022](0022-the-python-fake-keeps-time-on-the-systems-monotonic-clock-not-uvloops.md) | The Python fake keeps time on the system's monotonic clock, not uvloop's | Accepted | 2026-11-10 |
| [0023](0023-the-fake-upstream-server-go-in-its-own-module-shaped-as-llama-cpps-chunks.md) | The fake upstream server: Go, in its own module, shaped as llama.cpp's chunks, field for field | Accepted | 2026-11-10 |
| [0024](0024-each-backends-upstream-client-its-plain-http-client-one-pool-setting-no-retries.md) | Each backend's upstream client: its plain HTTP client, one pool setting, no retries | Accepted | 2026-11-10 |
| [0025](0025-llama-cpp-in-compose-qwen3-5-0-8b-four-slots-a-pinned-file.md) | llama.cpp in Compose: Qwen3.5-0.8B, four slots, and a model file pinned by its commit | Accepted | 2026-11-10 |
| [0026](0026-runs-against-the-local-upstreams-the-upstream-alone-as-the-baseline.md) | Runs against the local upstreams: the upstream alone as the baseline, a rung at 200, and llama.cpp one request at a time | Accepted | 2026-11-13 |
| [0027](0027-fairness-1-cpu-and-512-mib-each-helpers-on-other-cores-production-set-ups-without-request-logs.md) | Fairness: 1 CPU and 512 MiB each, the helpers on other cores, and production set-ups without request logs | Accepted | 2026-11-16 |
| [0028](0028-the-workloads-whole-streamed-and-long-streams-at-fixed-rates-and-a-ceiling-by-one-rule.md) | The workloads: whole, streamed and long streams at fixed rates, and a ceiling by one rule | Accepted | 2026-12-15 |
| [0029](0029-every-backend-may-open-65-536-files-set-in-compose.md) | Every backend may open 65,536 files, set in Compose | Accepted | 2026-12-15 |
| [0030](0030-the-go-backends-set-gomemlimit-10-under-their-memory-limit-from-a-setting-in-compose.md) | The Go backends set GOMEMLIMIT 10% under their memory limit, from a setting in Compose | Accepted | 2026-12-17 |
| [0031](0031-stream-behaviour-a-probe-of-our-own-rides-on-every-streamed-run-and-leaves-are-timed-on-the-monotonic-clock.md) | Stream behaviour: a probe of our own rides on every streamed run, and leaves are timed on the monotonic clock | Accepted; superseded in part by [0032](0032-a-token-closer-than-1-ms-to-the-one-before-counts-as-joined.md) | 2026-12-17 |
| [0032](0032-a-token-closer-than-1-ms-to-the-one-before-counts-as-joined.md) | A token closer than 1 ms to the one before counts as joined | Accepted | 2026-12-20 |
| [0033](0033-rust-java-and-javascript-before-the-first-report-the-remote-upstream-and-conversations-after.md) | Rust, Java and JavaScript before the first report, the remote upstream and conversations after | Accepted | 2026-12-27 |
| [0034](0034-resources-read-from-dockers-api-in-every-run-and-a-short-command-for-start-up.md) | Resources: read from Docker's API in every run, and a short command for start-up | Accepted | 2026-12-27 |
| [0035](0035-a-stopped-full-run-goes-on-with-resume-from-what-its-own-files-say.md) | A stopped full run goes on with `--resume`, from what its own runs' files say | Accepted | 2026-12-27 |
| [0036](0036-the-rust-backend-axum-on-tokio-with-reqwest.md) | The Rust backend: axum on tokio, with reqwest | Accepted | 2026-12-27 |
| [0037](0037-the-nodejs-backend-express-in-typescript-with-undici.md) | The Node.js backend: Express in TypeScript, with undici | Accepted | 2026-12-27 |
| [0038](0038-the-java-backend-spring-boot-on-virtual-threads-with-apache-httpclient.md) | The Java backend: Spring Boot on virtual threads, with Apache HttpClient | Accepted | 2026-12-28 |
| [0039](0039-ten-seconds-of-warm-up-for-every-backend.md) | Ten seconds of warm-up for every backend | Accepted | 2026-12-28 |
| [0040](0040-the-web-ui-starlette-and-a-page-without-a-build-starting-the-runner-as-a-process.md) | The web UI: Starlette and a page without a build, starting the runner as a process | Accepted | 2026-12-28 |
| [0041](0041-the-jvms-heap-at-60-of-the-containers-memory.md) | The JVM's heap at 60% of the container's memory | Accepted | 2026-12-28 |
| [0042](0042-python-calls-its-upstream-with-httpx2-on-aiohttps-transport.md) | Python calls its upstream with httpx2, on aiohttp's transport | Accepted | 2026-12-28 |
| [0043](0043-the-reports-tables-one-common-rate-and-no-rate-the-upstream-cant-serve-alone.md) | The report's tables: one common rate, and no rate the upstream can't serve alone | Accepted | 2026-12-28 |
| [0044](0044-the-reports-machine-the-owners-windows-laptop-by-a-rule-on-timers.md) | The report's machine: the owner's Windows laptop, by a rule on timers | Accepted | 2026-12-28 |
