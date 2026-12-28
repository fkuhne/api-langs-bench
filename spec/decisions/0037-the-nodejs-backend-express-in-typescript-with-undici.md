# 0037. The Node.js backend: Express in TypeScript, with undici

- Status: Accepted
- Date: 2026-12-27

## Context

JavaScript on Node.js 26 is one of the languages before the first report ([0033](0033-rust-java-and-javascript-before-the-first-report-the-remote-upstream-and-conversations-after.md)). It needs a web framework, an HTTP client for the upstream, and gates as strict as the others' ([0013](0013-gates-equally-strict-for-every-language.md)), in the ecosystem's documented production set-up ([0027](0027-fairness-1-cpu-and-512-mib-each-helpers-on-other-cores-production-set-ups-without-request-logs.md)).

**The frameworks' use,** from npm's downloads from 2026-11-27 to 2026-12-26: Express 923 million, Hono 526 million, Fastify 107 million, Koa 43 million. Downloads also count indirect use.

## Decision

[`backends/node/`](../../backends/node/), the service `node-express`, on `127.0.0.1:8006`:
- **Express 5.3.0, in TypeScript 6.0.3,** compiled to JavaScript in the image, on Node.js 26.15.1.
- **undici 8.14.1** for the upstream: the client Node.js's own `fetch` is made of. Its `Pool` bounds the connections with one setting, which `fetch` doesn't have.
- **Zod 4.6.7** checks the request and the upstream's answers.
- **`NODE_ENV=production`,** as Express's guide asks, and one process, for 1 CPU.
- **V8's heap at 75% of the container's memory,** through `NODE_OPTIONS` in Compose, from `NODE_HEAP_PERCENT`. Left alone, V8 stops at 268 MiB in 512 MiB (our run). Node.js's documentation shows the option with 50% and 75%. It's the counterpart of Go's `GOMEMLIMIT` ([0030](0030-the-go-backends-set-gomemlimit-10-under-their-memory-limit-from-a-setting-in-compose.md)).
- **Every run records it,** in `backend.runtime_options`, so the runs' schema becomes 11.
- **The gates:** Prettier; ESLint with typescript-eslint's strict, type-checked rules; `tsc`; and the tests on Node.js's own runner, with 90% of lines covered.

## Alternatives considered

| Option | Why we didn't choose it |
|---|---|
| Fastify | Known for its speed, but with about a ninth of Express's downloads. The benchmark compares what teams use |
| Hono | Made first for edge runtimes; on Node.js it runs through an adapter |
| `fetch` for the upstream | No setting for how many connections it opens |
| TypeScript 6.1 | typescript-eslint 8.77.0 doesn't support it yet |
| V8's default heap | It leaves almost half of the container's memory unused before the process stops for lack of it |

## Consequences

- A body over 2 MB gets a 413. Express's own limit, 100 kB, would refuse a long conversation, so it's raised to the size axum allows.
- A parameter's number keeps its digits: `JSON.parse` would turn 5.0 into 5. Its `reviver` reads each number's source text, and `JSON.rawJSON` writes it back.

## Assumptions to verify

- [ ] 75% of the memory for the heap leaves enough for the connections at the highest rates. Check in the full run.

## Sources

- [Express's production practices](https://expressjs.com/en/advanced/best-practice-performance.html), [Node.js 26.15.1's options](https://github.com/nodejs/node/blob/v26.15.1/doc/api/cli.md), [npm's download counts](https://api.npmjs.org/downloads/point/last-month/express). All read on 2026-12-27.
- Our own runs, on 2026-12-27: 28 tests, 99.65% of lines covered; 200 conformance checks passed.
