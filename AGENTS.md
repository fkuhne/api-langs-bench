# AGENTS.md

Instructions for coding agents working in this repository. Keep this file short: detail belongs in `spec/` and `docs/`, read when a step needs it.

## What this is

A benchmark of the same AI backend written in several programming languages: Python and Go first, then Rust, Java, JavaScript and C++. Every backend serves one chat API, taken from [ai-bootstrap](https://github.com/fkuhne/ai-bootstrap), whole and streamed. Behind it sits an LLM: llama.cpp locally, Ollama Cloud remotely, or fakes that isolate the backend's own cost. An evaluation tool sends every backend the same load, and records its latency, its stream's behaviour, its throughput and its resources.

What the project covers is in [`spec/product.md`](spec/product.md). What we know about benchmarking an AI backend, with sources, is in [`docs/benchmarking.md`](docs/benchmarking.md). The notes' guide, with the project's words explained, is [`docs/README.md`](docs/README.md).

## Read before acting

1. [`spec/product.md`](spec/product.md): what we do and what we don't. It's the source of truth for scope.
2. [`spec/requirements.md`](spec/requirements.md): each requirement, how it's met and how it's verified.
3. [`spec/plan.md`](spec/plan.md): the steps, in order. The next step is the first unticked one.
4. [`spec/decisions/README.md`](spec/decisions/README.md): the decision records that touch the step.
5. [`docs/benchmarking.md`](docs/benchmarking.md): the notes, for the sections the step relies on.

## How we work

- **One plan step at a time.** Before a step with design choices, lay out the options, the evidence and a recommendation, and let the owner pick. Don't decide a whole step alone.
- **Show evidence the owner can see:** real output and real numbers, such as scores, time, peak memory and disk use. Not just "it ran".
- **Write down what a step measures,** in `docs/`, with its command, its settings and the machine it ran on.
- **Source every claim in the notes:** a paper's section or table, a model card, a config, the code, a vendor page, or our own run. A number worked out but not yet run is marked "computed". A claim from memory is marked "unchecked".
- **A record for every decision**, from [`spec/decisions/decision-template.md`](spec/decisions/decision-template.md), committed on its own or with the change it justifies.
  - Proposed becomes Accepted in the commit that implements it.
  - A reversed decision gets a new record, and the old one is marked superseded.
- **Guesses go under "Assumptions to verify"**, ticked with evidence once checked.
- **Small commits.** Each one is a coherent increment, and none references files that only arrive later. Tick the plan step in the commit that finishes it.
- **A change of scope starts in `spec/product.md`.** When the work departs from the plan, update the plan in the same change.
- **After a step,** explain what was built or learned and why, with links to the lines, before moving on.
- **Skills** run these routines:
  - [`next-step`](.agents/skills/next-step/SKILL.md) prepares the plan's next step;
  - [`decide`](.agents/skills/decide/SKILL.md) writes a record;
  - [`add-language`](.agents/skills/add-language/SKILL.md) adds a backend.

  They live in `.agents/skills/`; `.claude/skills/` points Claude Code to them.

## Commands

Every command is a Docker command, the same in PowerShell, cmd and POSIX shells. What each gate runs, and how long it takes, is in [`docs/gates.md`](docs/gates.md); each backend's set-up and measurements are in [`docs/backends.md`](docs/backends.md).
- `docker compose up -d --wait python-fastapi` starts the Python backend on `127.0.0.1:8001`, `go-nethttp` the Go backend on `net/http` on `127.0.0.1:8002`, `go-gin` the one on Gin on `127.0.0.1:8003`, `rust-axum` the Rust one on `127.0.0.1:8004`, `java-spring` the Java one on `127.0.0.1:8005`, and `node-express` the Node.js one on `127.0.0.1:8006`; `fake-server` starts the fake upstream server on `127.0.0.1:8010` ([`docs/fake-server.md`](docs/fake-server.md)); `llama-cpp` starts llama.cpp with a small model on `127.0.0.1:8020`, downloading it the first time ([`docs/llama-cpp.md`](docs/llama-cpp.md)); `docker compose down` stops everything.
- `docker compose run --rm conformance` checks the fake server alone, then every backend against the contract, from its in-process fake and through the fake server ([`docs/conformance.md`](docs/conformance.md)). It restarts them through Docker's socket. `-m llama_cpp` runs the checks through llama.cpp instead, once it's started. After a backend's code changes, run `docker compose build` first.
- `docker compose run --rm runner` sends three workloads to each backend in turn, from its in-process fake and through the fake server, at five rates each, then searches each one's ceiling, in three passes, and saves each run once in `runs/`; in each streamed run, a probe times each event of 10 streams a second; and every run records the memory and CPU used ([`docs/runner.md`](docs/runner.md)). It takes about 15 hours; keep the machine awake and on power; `--upstream fake-server`, `--workload stream-20`, `--backend go-gin`, `--passes 1` and `--rate 100`, which searches no ceiling, narrow it, and `--upstream llama-cpp` runs through llama.cpp, once it's started. Ctrl-C stops it, and `--resume` goes on with it later. Set `BENCH_MACHINE` in `.env` first, to describe the host, and on a machine with cores to spare, `BACKEND_CPUSET` and `HELPER_CPUSET`.
- `docker compose up -d --wait web` starts the web UI on `127.0.0.1:8030`: the runs, the backends compared, and a full run started or stopped ([`docs/web-ui.md`](docs/web-ui.md)).
- `docker compose run --rm footprint` measures each backend's start-up time, idle memory and image size, in about 3 minutes, and saves them in one file in `runs/` ([`docs/backends.md`](docs/backends.md#start-up-idle-memory-and-image-size)).
- `docker compose run --rm report` prints the report's tables from the last full run, or from the sets named with `--set` ([0043](spec/decisions/0043-the-reports-tables-one-common-rate-and-no-rate-the-upstream-cant-serve-alone.md)).
- `docker compose run --rm contract-checks` lints the contract's OpenAPI file.
- `docker compose run --rm python-fastapi-checks` runs the Python backend's gates: ruff, ruff format, `mypy --strict`, and pytest with 90% coverage.
- `docker compose run --rm go-checks` runs the Go backends' gates: golangci-lint, then `go test -race` with 90% coverage.
- `docker compose run --rm rust-checks` runs the Rust backend's gates: rustfmt, clippy, and the tests with 90% coverage.
- `docker compose run --rm java-checks` runs the Java backend's gates: google-java-format, Error Prone, and the tests with 90% coverage. `docker compose run --rm mvn spotless:apply` formats its code.
- `docker compose run --rm node-checks` runs the Node.js backend's gates: Prettier, ESLint, `tsc`, and the tests with 90% coverage.
- `docker compose run --rm fake-server-checks` runs the fake server's gates, the same as the Go backends'.
- `docker compose run --rm bench-checks` runs the evaluation tool's gates, the same as the Python backend's.
- `docker compose run --rm python-lock <folder>`, such as `bench`, rewrites a Python project's `uv.lock` after its dependencies change. Rebuild its checks afterwards, with `docker compose build <name>-checks`.
- `docker compose run --rm go-mod tidy` does the same for the Go module, after a `require` line in `backends/go/go.mod` changes. Rebuild `go-checks` afterwards. `cargo update --workspace` does it for the Rust backend's `Cargo.lock`; rebuild `rust-checks`. `npm install --package-lock-only` does it for the Node.js backend's `package-lock.json`; rebuild `node-checks`. `fake-server-mod tidy` does it for the fake server's module; rebuild `fake-server` and `fake-server-checks` afterwards.

## Conventions

- **English everywhere:** code, notes, records.
- **Resources are stated, not assumed.** Each step says what it needs: memory, disk, time and money. Each measurement names the machine it ran on.
- **Pin dependencies to exact versions,** with a lockfile.
- **Nothing large in git.** Models, datasets and checkpoints stay out of it. Report disk use after a step that writes data.
- **No money is spent without a record:** hardware, rented compute and paid APIs.
- **One contract for every backend,** in [`contract/`](contract/README.md) ([0003](spec/decisions/0003-every-backend-implements-ai-bootstraps-chat-api.md), [0010](spec/decisions/0010-the-contract-ai-bootstraps-chat-in-text-paced-fakes-and-openapi-3-2.md)). A change to it changes every backend and the conformance suite in the same commit.
- **Fair by construction:**
  - every backend is written as a competent engineer would, following its ecosystem's documented production set-up;
  - none is tuned alone;
  - all run under the same limits: 1 CPU of time, 512 MiB and 65,536 open files, on cores of their own when the machine names them; Go's collector is told 460 MiB;
  - one process per CPU of the limit, and no log line per request.

  The rules are [0027](spec/decisions/0027-fairness-1-cpu-and-512-mib-each-helpers-on-other-cores-production-set-ups-without-request-logs.md)'s, [0029](spec/decisions/0029-every-backend-may-open-65-536-files-set-in-compose.md)'s and [0030](spec/decisions/0030-the-go-backends-set-gomemlimit-10-under-their-memory-limit-from-a-setting-in-compose.md)'s.
- **The upstream is a setting,** the same for every backend, never a code path of its own ([0004](spec/decisions/0004-three-local-upstreams-llama-cpp-a-fake-server-and-an-in-process-fake.md)).
- **Every helper is measured alone first,** to show it isn't the bottleneck: the fake server, the network emulator, PostgreSQL and the load generator ([0004](spec/decisions/0004-three-local-upstreams-llama-cpp-a-fake-server-and-an-in-process-fake.md)).
- **Measurements:**
  - a run's results are written once, with a timestamp, and never edited;
  - every number in a doc names its run, its upstream and its machine;
  - numbers from different machines are never compared ([0008](spec/decisions/0008-run-anywhere-with-docker-and-record-the-machine.md)).
- **Runs anywhere with Docker** ([0008](spec/decisions/0008-run-anywhere-with-docker-and-record-the-machine.md)):
  - commands are Docker commands, the same in PowerShell, cmd and POSIX shells;
  - settings come from environment variables with working defaults, each in `.env.example`;
  - ports are published on `127.0.0.1` only;
  - text files keep LF line endings in every checkout ([0021](spec/decisions/0021-keep-lf-line-endings-on-every-system-with-a-gitattributes.md)).
- **Public** ([0009](spec/decisions/0009-publish-as-a-public-github-repository.md)):
  - keys stay in `.env`, never in git;
  - links to the owner's other projects point to their public repositories, never to a local folder.
