---
name: add-language
description: Add a backend to the benchmark, in a new language or on another framework of one it has - the choices to check, the code, the image, the gates, Compose, the evaluation tool, CI, the record and the docs, then the checks it must pass. Use when the owner asks to add a language or a framework, such as C++.
---

# Add a backend

Written from adding Rust, Java and Node.js. The newest backend is the best model: read its commit (`git log --oneline -- backends/`, then `git show --stat`).

## 1. Choose, from sources

Read each one's current documentation, and note its URL and the date for the record:
- **The framework:** the ecosystem's usual one, by a number such as downloads.
- **The upstream's HTTP client:** it must bound its open connections, time out each wait and not the whole answer, and have its retries off.
- **The production set-up its documentation gives:** processes and threads for 1 CPU, the release mode, and the runtime's memory. If a heap must be told the container's limit, it's a setting in Compose, as `GO_MEMORY_LIMIT` is.
- **The gates,** as strict as the others': a formatter, a linter or static checker with warnings as errors, and tests with 90% of lines covered.
- **Exact versions,** the latest stable ones, with a lockfile where the ecosystem has one.

Nothing is tuned that the documentation doesn't name for production.

## 2. Write it, in `backends/<language>/`

Follow [`contract/README.md`](../../../contract/README.md). What went wrong in earlier backends:
- **Numbers are sent on as given.** 5.0, 5e0 and 30-digit integers must keep their text.
- **`null` isn't the same as left out,** for `parameters` and for `after_tokens`.
- **Every invalid body is a 422,** not the framework's own 400 or 415. No number is taken for a text or a role.
- **The stream's headers go out at once,** before the first token, and each event is flushed.
- **Each token waits for its own time on the monotonic clock,** not one gap after the last one.
- **A client that leaves closes the upstream's connection.** Check it with an endless upstream: some clients read the rest of an answer before they close it.
- **After `[DONE]`, read to the end,** or the connection isn't used again.
- **No log line per request,** and an invalid setting stops the start.
- **SIGTERM** lets open requests finish, for 10 s at most.
- **A `healthcheck` command** in the image asks `/api/health/ready`.

The image has stages: one that builds, `runtime` with only what runs, as a user that isn't root, and `dev` with the gates' tools and every dependency, so the checks need no network.

## 3. Wire it in

1. [`compose.yaml`](../../../compose.yaml): the service, on the next port of `127.0.0.1`, with the limits every backend has; `<language>-checks`; a service that rewrites the lockfile; and in both `conformance` and `runner`, `depends_on`, the port and any memory setting.
2. [`.env.example`](../../../.env.example): the port and any memory setting.
3. [`bench/bench/backends.py`](../../../bench/bench/backends.py): its name in `BACKENDS`. If its runtime takes options from a variable, add it to `RUNTIME_OPTIONS` in [`compose.py`](../../../bench/bench/compose.py), so every run records them.
4. [`.github/workflows/ci.yml`](../../../.github/workflows/ci.yml): a job for its gates.

## 4. Check it

1. `docker compose run --rm <language>-checks` and `docker compose run --rm bench-checks`.
2. `docker compose build conformance runner`, then `docker compose run --rm conformance -k <service>`: all 200 pass. If one fails, find the cause; don't widen the tolerance.
3. `docker compose run --rm runner --backend <service> --passes 1 --rate 100 --rate 1000`: no request fails, and the run records its memory setting.

## 5. Write it down, in the same commit

- A record, with the [`decide`](../decide/SKILL.md) skill: what was chosen, the numbers and pages behind it, and what the checks caught.
- [`docs/backends.md`](../../../docs/backends.md): its section, and the page's first sentence. [`docs/gates.md`](../../../docs/gates.md): its row. The counts in [`docs/conformance.md`](../../../docs/conformance.md), [`docs/runner.md`](../../../docs/runner.md) and [`README.md`](../../../README.md).
- [`AGENTS.md`](../../../AGENTS.md): its commands. [`spec/plan.md`](../../../spec/plan.md): its step, ticked.
