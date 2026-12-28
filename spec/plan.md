# Plan

The work, as small steps in order. Each step names the decision records it depends on or will create; see the [decision index](decisions/README.md). Each step ends in a few small commits.

**How we work through it**
- One step at a time. Before a step with design choices, the agent lays out the options, the evidence and a recommendation; the owner picks.
- A new decision gets its record first, in its own commit. A Proposed record becomes Accepted in the commit that implements it.
- Guesses go into the matching record's "Assumptions to verify", ticked with evidence once checked.
- Tick the step here in the commit that finishes it.

**What a step leaves behind.** A step that measures something writes down the number, the command that produced it, and the settings and machine it ran on, in `docs/`. A number that lives only in a terminal is lost.

**A thin slice first.** Phase 1 runs Python and Go against their in-process fakes, measured end to end with one workload, before the upstreams, the workloads and the database grow. The sibling projects started the same way.

## Phase 0: The spec

- [x] 0.1 The product spec, the requirements, this plan and the first records ([0001](decisions/0001-work-from-a-spec-and-record-every-decision.md) to [0009](decisions/0009-publish-as-a-public-github-repository.md)). Also a first pass of the notes, from the prior art, the load tools and the upstreams' documentation ([`docs/benchmarking.md`](../docs/benchmarking.md))
- [x] 0.2 The owner reviews the spec, the records and the notes, and picks the name and the licence. The first commit, and the public GitHub repository

## Phase 1: A thin slice

- [x] 1.1 **The contract.** ai-bootstrap's chat, written down as the one API every backend implements: the endpoints, the body, the stream's events and the errors. Also the fakes' behaviour: which tokens, the time to the first, the gap between them, and the settings that change them ([0003](decisions/0003-every-backend-implements-ai-bootstraps-chat-api.md), [0004](decisions/0004-three-local-upstreams-llama-cpp-a-fake-server-and-an-in-process-fake.md)). *Picked* ([0010](decisions/0010-the-contract-ai-bootstraps-chat-in-text-paced-fakes-and-openapi-3-2.md)): ai-bootstrap's chat cut to text, with its `reasoning` events and free `parameters`; both fakes paced from one token file; OpenAPI 3.2 and a page, in [`contract/`](../contract/README.md).
- [x] 1.2 **The repository's layout and the gates.** Where each backend, the evaluation tool and the fake server live, beside `contract/`; one Compose file, with the contract's settings in `.env.example`; each language's gates in Docker, and a lint of `contract/openapi.yaml`, falling back to OpenAPI 3.1 if no linter takes 3.2 ([0008](decisions/0008-run-anywhere-with-docker-and-record-the-machine.md), [0010](decisions/0010-the-contract-ai-bootstraps-chat-in-text-paced-fakes-and-openapi-3-2.md)). *Picked:* the layout by role ([0011](decisions/0011-lay-the-repository-out-by-role.md)); the evaluation tool in Python, apart from the load generator ([0012](decisions/0012-write-the-evaluation-tool-in-python-apart-from-the-load-generator.md)); gates equally strict, golangci-lint for Go ([0013](decisions/0013-gates-equally-strict-for-every-language.md)). OpenAPI 3.2 lints, so no fallback to 3.1.
- [x] 1.3 **The Python backend:** FastAPI, chat whole and streamed, readiness, errors, and the in-process fake. *Picked* ([0014](decisions/0014-the-python-backend-fresh-from-the-contract-on-uvicorn-standard-and-fastapis-sse.md)): written fresh from the contract with ai-bootstrap's pieces that fit, on `uvicorn[standard]` and FastAPI's own SSE.
- [x] 1.4 **The Go backends:** the same API and fake, on the standard library's `net/http` and on Gin, in one module in `backends/go/` ([0016](decisions/0016-two-go-backends-net-http-and-gin-in-one-module.md)). Built in two halves: `net/http` with the shared parts first, measured; then Gin, measured. *Picked* ([0016](decisions/0016-two-go-backends-net-http-and-gin-in-one-module.md)): both, as the owner asked; Gin over Echo, Fiber and chi; everything but the HTTP layer shared. Also kept: Docker, with the report's timing numbers from native Linux ([0015](decisions/0015-keep-docker-and-take-the-reports-timing-numbers-from-native-linux.md)).
- [x] 1.5 **The conformance suite:** every backend answers the same requests the same way, and its fake keeps the contract's pace, within a tolerance taken from a measurement of the machine's timers ([0015](decisions/0015-keep-docker-and-take-the-reports-timing-numbers-from-native-linux.md)). *Picked* ([0017](decisions/0017-the-conformance-suite-pytest-that-drives-compose-and-a-pace-rule-from-the-machines-timers.md)): pytest that drives Compose over Docker's socket; a pace rule of three checks, with the timer probe's p99 plus 10 ms as its tolerance. 288 checks pass ([conformance](../docs/conformance.md)).
- [x] 1.6 **The first runner:** one workload at a fixed arrival rate, open-loop; latency and errors; each run saved once as JSON, with the machine it ran on. The load generator is measured on its own first. *Picked* ([0018](decisions/0018-the-first-runner-oha-as-the-load-generator-one-streamed-workload-and-runs-committed-as-json.md)): oha as the load generator, with what times each event of a stream left to step 3.3; one streamed workload at 100 requests a second; runs committed in [`runs/`](../runs/README.md). Measured in [runner](../docs/runner.md).
- [x] 1.7 **CI:** each language's gates, and the conformance suite against the in-process fakes, on every push. *Picked* ([0019](decisions/0019-ci-on-github-actions-five-jobs-on-x86-64-with-the-runners-own-docker.md)): GitHub Actions, five jobs on x86-64 with the runner's own Docker, the suite whole, no cache. Every job passed three times out of three, in 2 min 15 s at most ([gates](../docs/gates.md#in-ci)).
- [x] 1.8 **The first numbers:** every backend, under the same limits, written down in `docs/` with the command, the settings and the machine. *Picked* ([0020](decisions/0020-the-first-numbers-a-ladder-of-rates-under-provisional-limits-three-passes.md)): 1 CPU and 512 MiB each, provisional; `stream-20` at 100, 500, 1,000 and 2,000 requests a second; connections sized to the rate; three passes. *Built and checked* with one pass on the development Mac ([runner](../docs/runner.md#a-check-of-the-ladder-on-2026-11-10)). *Made* on 2026-11-10 on the owner's Core i7-12850HX, with Docker Desktop on Windows: 36 runs. Both Go servers kept every rate, but for one disturbed run; Python kept 100 a second only ([runner](../docs/runner.md#the-first-numbers-on-2026-11-10-on-a-core-i7-12850hx)). They're development numbers: Docker runs in a VM there.

## Phase 2: The local upstreams

- [x] 2.1 **The fake upstream server:** shaped like llama.cpp's OpenAI-compatible chat API, streaming the contract's tokens at its pace. It's written once, and measured on its own to show it isn't the bottleneck ([0004](decisions/0004-three-local-upstreams-llama-cpp-a-fake-server-and-an-in-process-fake.md)). *Picked* ([0023](decisions/0023-the-fake-upstream-server-go-in-its-own-module-shaped-as-llama-cpps-chunks.md)): Go, in its own module; llama.cpp's chunks, field for field; a `fake_error` shown as llama.cpp shows a failure. Built in [`fake-server/`](../fake-server/), with 33 checks of its own in the conformance suite. Alone on the Mac, it kept 12,000 paced streams a second ([fake server](../docs/fake-server.md)).
- [x] 2.2 **Each backend's upstream client:** the OpenAI-compatible call, whole and streamed, with ai-bootstrap's error mapping. *Picked* ([0024](decisions/0024-each-backends-upstream-client-its-plain-http-client-one-pool-setting-no-retries.md)): each ecosystem's plain HTTP client, httpx2 for Python; one pool setting for every backend; no retries; an error inside a stream mapped by its code. Built in [`app/upstream/`](../backends/python-fastapi/app/upstream/) and [`internal/upstream/`](../backends/go/internal/upstream/). The conformance suite runs every backend from both upstreams: 627 checks ([backends](../docs/backends.md#the-upstream-client)).
- [x] 2.3 **llama.cpp in Compose:** the pinned server image, one small model on CPU, and readiness. *Picked* ([0025](decisions/0025-llama-cpp-in-compose-qwen3-5-0-8b-four-slots-a-pinned-file.md)): Qwen3.5-0.8B at Q4_K_M, pinned by its commit; 4 slots; started only when named. 21 checks through it, run with `-m llama_cpp` ([llama.cpp](../docs/llama-cpp.md)).
- [x] 2.4 **Runs against the three local upstreams,** and the time each backend adds over its upstream. *Picked* ([0026](decisions/0026-runs-against-the-local-upstreams-the-upstream-alone-as-the-baseline.md)): the added time against a run of the upstream alone; a rung at 200 a second; llama.cpp one request at a time. *Built and checked* with one pass on the development Mac: Go added 0.2 to 0.9 ms over the fake server, Python 2.0 to 3.3 ms, and through llama.cpp no backend's cost showed ([runner](../docs/runner.md#a-check-of-the-upstreams-runs-on-2026-11-13)). *Made* from both fakes on 2026-11-16, on the owner's Core i7-12850HX, with Docker Desktop on Windows: 105 runs. The fake server alone kept every rate. Go added 0.3 to 0.7 ms over it up to 1,000 a second, and fell behind at 2,000. Calling it halved Python's ceiling, to about 175 a second. Through llama.cpp, 12 runs: no backend's cost showed, since the model's own median moved from 356 to 550 ms between runs ([runner](../docs/runner.md#the-upstreams-numbers-on-2026-11-16-on-a-core-i7-12850hx)).

## Phase 3: Measuring

- [x] 3.1 **Fairness:**
  - each backend's CPU and memory limits, and the load generator's cores;
  - warm-up, repeats, and the order the backends run in;
  - the rule for each ecosystem's documented production set-up, such as uvicorn's workers or Go's `GOMAXPROCS` in a container.

  *Picked* ([0027](decisions/0027-fairness-1-cpu-and-512-mib-each-helpers-on-other-cores-production-set-ups-without-request-logs.md)): 1 CPU of time and 512 MiB, final; the backends and the helpers on cores of their own when the machine names them; each ecosystem's documented production set-up, with one process per CPU of the limit and no log line per request. Warm-up, passes, order, the upstream pool and Compose's network stay as they were. *Built:* uvicorn without its access log, and Gin on `gin.New()`; a conformance check that no backend logs a request, for 633 checks; `BACKEND_CPUSET` and `HELPER_CPUSET`, recorded in each run (schema 4) ([backends](../docs/backends.md#the-rule-they-all-follow)). *Checked* on the Mac with the cores set: 14 runs, each with its cores ([runner](../docs/runner.md#a-check-of-the-cores-on-2026-11-16)).
- [x] 3.2 **The workloads:** whole and streamed requests at fixed rates; a ramp to the ceiling, by a written rule; many open streams at once.

  *Picked* ([0028](decisions/0028-the-workloads-whole-streamed-and-long-streams-at-fixed-rates-and-a-ceiling-by-one-rule.md)): `stream-20`, `whole-20`, and `stream-long` at 250 tokens, each at five fixed rates. A ceiling at the highest rate whose median ends within 10 ms of its due time, searched by halving the gap to 5%. An upstream pool of 10,000. Also 65,536 open files for every backend ([0029](decisions/0029-every-backend-may-open-65-536-files-set-in-compose.md)). *Built:* the workloads and the search in the runner, with `--workload`, schema 5. Also the load generator's ports widened, a stopped backend recorded, and a run the machine slept through made again ([runner](../docs/runner.md#the-ceiling)). *Checked* on the Mac, after two checks that found four faults in the runner: 194 runs in one pass of 2.5 hours. It found a fault in Python's upstream client, which opened a connection for every stream. Fixed, it saved 0.6 ms at the median on the idle Mac. Python's stalls of several seconds, with or without the fix, are still to explain ([runner](../docs/runner.md#a-check-of-the-workloads-on-2026-12-17)).
- [x] 3.3 **Stream behaviour:** the jitter a backend adds, whether it buffers, and how fast a client's leaving stops the upstream; how each is measured. *Picked* ([0031](decisions/0031-stream-behaviour-a-probe-of-our-own-rides-on-every-streamed-run-and-leaves-are-timed-on-the-monotonic-clock.md), [0032](decisions/0032-a-token-closer-than-1-ms-to-the-one-before-counts-as-joined.md)): a probe of our own rides on every streamed run, timing each event of 10 streams a second; through the fake server, half leave after three tokens, and the fake server logs when it saw each leave, on the monotonic clock; a token less than 1 ms after the one before counts as joined. *Checked* with one pass on the Mac, 125 runs: Go passes on a leave within a millisecond at the median; Python left up to 15 of 150 leaving streams running; tokens pile up near each Go server's ceiling ([runner](../docs/runner.md#the-check-on-2026-12-17)).
- [x] 3.4 **Resources:** memory, CPU, image size and start-up time, and how they're sampled. *Picked* ([0034](decisions/0034-resources-read-from-dockers-api-in-every-run-and-a-short-command-for-start-up.md)): Docker's API, read ten times a second in every run, for memory by kind, the CPU time of a request, and how often the CPU limit held a backend back; and a command of its own, `footprint`, for the rest. *Checked* on the Mac, with 13 runs: the numbers agree with `docker stats`; a request's CPU time falls as the rate rises, so backends compare at the same rate only; and what fills a Go server's container is the kernel's memory on top of Go's ([runner](../docs/runner.md#the-check-on-2026-12-27), [backends](../docs/backends.md#start-up-idle-memory-and-image-size)).
- [x] 3.5 **The runner, complete:** every backend, upstream and workload, resumable, each run saved once with what it ran on. *Picked* ([0035](decisions/0035-a-stopped-full-run-goes-on-with-resume-from-what-its-own-files-say.md)): `--resume` goes on with the last full run, from what its own files say; the method stays as it is, and a full run is made over several nights. *Checked* on the Mac: stopped in its second run, it made that one only.

The phases below run in the order they're written, not by number: the new languages, then the web UI and the first report ([0033](decisions/0033-rust-java-and-javascript-before-the-first-report-the-remote-upstream-and-conversations-after.md)). The numbers stay, since the records and notes use them.

## Phase 7: More languages

One backend per language, each passing the conformance suite and its own gates, under the same limits. *Choices,* at each step: the framework, the HTTP client and the gates' tools, from the ecosystem's own documentation.

- [ ] 7.1 **The `add-language` skill:** what a new backend needs, written from what Python and Go taught.
- [x] 7.2 **Rust.** *Picked* ([0036](decisions/0036-the-rust-backend-axum-on-tokio-with-reqwest.md)): axum on tokio, with reqwest, in [`backends/rust/`](../backends/rust/). 200 conformance checks pass.
- [ ] 7.3 **Java.**
- [x] 7.4 **JavaScript,** on Node.js 26. *Picked* ([0037](decisions/0037-the-nodejs-backend-express-in-typescript-with-undici.md)): Express in TypeScript, with undici, in [`backends/node/`](../backends/node/). 200 conformance checks pass.

## Phase 6: The web UI and the report

- [ ] 6.1 **The web UI:** the runs, one run, and the backends compared with charts; starting a run through the same runner, and staying quiet during it ([0007](decisions/0007-a-web-ui-that-runs-the-benchmark-and-shows-its-results.md)). *Choices:* its stack; how it starts a run.
- [ ] 6.2 **The first full run and the report,** on five languages: every number with its run and its machine, run on two machines. The timing numbers come from native Linux ([0015](decisions/0015-keep-docker-and-take-the-reports-timing-numbers-from-native-linux.md)).

## After the first report

Phases 4 and 5, below, then, in an order picked then:
- **C++.**
- **More than one framework or runtime per language.**
- **The developer's side:** lines of code, dependencies, build time, what was hard.
- **The post,** on LinkedIn and X.

## Phase 4: A remote upstream

- [ ] 4.1 **The imitation:** the fake server over HTTPS behind a network emulator, with the latency, jitter and bandwidth of a remote API ([0006](decisions/0006-a-remote-upstream-ollama-cloud-beside-a-local-imitation.md)). The emulator is measured on its own first. *Choices:* the emulator, such as Toxiproxy; and its settings, perhaps taken from Ollama Cloud's own timings.
- [ ] 4.2 **Ollama Cloud:** one free model, at low rates, with the backends interleaved and repeated; its limits checked on ollama.com first.
- [ ] 4.3 **The imitation's numbers beside Ollama Cloud's,** and what they agree on.

## Phase 5: Conversations

- [ ] 5.1 **The contract, extended:** ai-bootstrap's conversations in text, and one schema in plain SQL, shared by every backend ([0005](decisions/0005-conversations-on-postgresql-as-version-1s-last-backend-phase.md)). *Choices:* what of ai-bootstrap's conversations to keep; how the migrations run.
- [ ] 5.2 **PostgreSQL in Compose,** pinned and sized, measured on its own to show it isn't the bottleneck, and reset and seeded before each run.
- [ ] 5.3 **Every backend's store,** and the conformance suite extended. *Choices:* each language's driver, and whether to use an ORM.
- [ ] 5.4 **The conversation workloads:** the history's read before the first token, storing the turn after it, more streams than database connections, and listing conversations as a plain-database baseline.
