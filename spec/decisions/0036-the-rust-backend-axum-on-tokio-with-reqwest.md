# 0036. The Rust backend: axum on tokio, with reqwest

- Status: Accepted
- Date: 2026-12-27

## Context

Rust is the first language added after Python and Go ([0033](0033-rust-java-and-javascript-before-the-first-report-the-remote-upstream-and-conversations-after.md)). It needs a web framework, an HTTP client for the upstream, and gates as strict as the others' ([0013](0013-gates-equally-strict-for-every-language.md)), in the ecosystem's documented production set-up ([0027](0027-fairness-1-cpu-and-512-mib-each-helpers-on-other-cores-production-set-ups-without-request-logs.md)).

**The frameworks' use,** from crates.io's downloads in the last 90 days, read on 2026-12-27: axum 221 million, actix-web 15 million, Rocket 2 million. Downloads also count indirect use, and no recent survey of Rust's frameworks was found.

## Decision

[`backends/rust/`](../../backends/rust/), the service `rust-axum`, on `127.0.0.1:8004`:
- **axum 0.8.9 on tokio 1.55.1,** with axum's own server-sent events, on Rust 1.100.1.
- **reqwest 0.13.5** for the upstream. It bounds the connections kept idle, not those open, so a semaphore of `LLM_MAX_CONNECTIONS` bounds them. Its own retries are off.
- **serde_json, with each parameter kept as its JSON text,** so it's sent on unchanged.
- **Tokio's default threads:** a worker for each CPU that `std::thread::available_parallelism` counts, which reads the container's CPU limit: 1.
- **`TCP_NODELAY` on every connection,** as axum's documentation shows for a listener. axum leaves the system's default, which holds a small write back until the last one is acknowledged. Go's, Node.js's and asyncio's servers set it themselves.
- **Cargo's release profile as it comes:** no link-time optimization, one allocator, the C library's.
- **The gates:** rustfmt; clippy with its pedantic group, warnings as errors; and the tests, with 90% of lines covered, by cargo-llvm-cov.

## Alternatives considered

| Option | Why we didn't choose it |
|---|---|
| actix-web | Fewer downloads, by a factor of 15, and a runtime of its own style, a thread for each core |
| hyper alone, as Go has `net/http` alone | axum is, by its own documentation, a thin layer on it. One backend per language for now |
| Link-time optimization, one codegen unit, jemalloc | Common advice for speed, but no part of a documented default, and nothing is tuned for one backend alone |

## Consequences

- A body over 2 MB gets a 413, axum's own limit. The contract says nothing of a body's size.
- `cargo-llvm-cov` is compiled from source when the checks image is built.

## Assumptions to verify

- [ ] The C library's allocator doesn't let the memory grow under load. Check in the full run.

## Sources

- [axum](https://docs.rs/axum/0.8.9/axum/), its [SSE](https://docs.rs/axum/latest/axum/response/sse/index.html) and [`serve`](https://docs.rs/axum/latest/axum/fn.serve.html); [reqwest's `ClientBuilder`](https://docs.rs/reqwest/latest/reqwest/struct.ClientBuilder.html); [tokio's runtime](https://docs.rs/tokio/latest/tokio/runtime/struct.Builder.html); [`available_parallelism`](https://doc.rust-lang.org/std/thread/fn.available_parallelism.html); [Cargo's profiles](https://doc.rust-lang.org/cargo/reference/profiles.html); [clippy's groups](https://doc.rust-lang.org/clippy/lints.html). All read on 2026-12-27.
- Our own runs, on 2026-12-27: 24 tests, 91.9% of lines covered; 200 conformance checks. The suite caught one fault: `after_tokens: null` was taken for one that wasn't sent.
