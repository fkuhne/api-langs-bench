# 0033. Rust, Java and JavaScript before the first report, the remote upstream and conversations after

- Status: Accepted
- Date: 2026-12-27
- Supersedes: [0002](0002-start-with-python-and-go-then-add-languages-one-at-a-time.md), and the timing in [0005](0005-conversations-on-postgresql-as-version-1s-last-backend-phase.md) and [0006](0006-a-remote-upstream-ollama-cloud-beside-a-local-imitation.md)

## Context

By 2026-12-20, plan steps 0.1 to 3.3 were done, and 11 were left before the first report. Seven of those were the remote upstream (phase 4) and conversations on PostgreSQL (phase 5). The report would still have compared only Python and Go, since [0002](0002-start-with-python-and-go-then-add-languages-one-at-a-time.md) left the other languages for after version 1.

The owner found the work slow and costly, and wants Rust, Java and JavaScript in the comparison (2026-12-27). What a new language needs is in place: the contract, the conformance suite, the fakes, the runner and the fairness rules have been proven on three backends.

## Decision

The first report compares five languages: Python, Go, Rust, Java and JavaScript, on stateless chat and the local upstreams.
- **The order:** resources and the complete runner (3.4, 3.5), the new languages (phase 7), then the web UI and the report (phase 6).
- **After the first report:** the remote upstream (phase 4), conversations (phase 5), and C++.
- **The phases keep their numbers,** which the records and notes use. The plan's order is the order on its page.
- **One backend per new language,** on one framework, picked at its step from its ecosystem's documentation.
- **JavaScript runs on Node.js 26,** the newest long-term support line, supported until 2029-04-30.
- **The `add-language` skill comes before them,** written from what Python and Go taught.

## Alternatives considered

| Option | Why we didn't choose it |
|---|---|
| Keep the order: phases 4 and 5, then a report on Python and Go | 11 steps, for a report on two languages |
| Report on Python and Go right after phase 3, then add languages | Sooner, but it leaves out the languages the owner wants compared |
| Two backends per new language, as for Go | Twice the work. More than one framework per language is already planned for later. |
| Bun or Deno for JavaScript | Not compared. Either can be added later as a second runtime. |

## Consequences

- Eight steps to the first report, in place of 11.
- The first report says nothing of a remote API or a database, and says so.
- Conversations will have to be added to every backend at once. 0005 put them before any new language to avoid that.
- A full run grows with each backend. Step 3.5 has to keep its length in hand.

## Assumptions to verify

- [x] Three backends in two languages were enough to find the harness's mistakes. Carried over from 0002. *Not quite:* Rust and Node.js changed nothing but the list of backends, and tests that named three. Java changed the method twice, on 2026-12-28: the conformance suite warms each backend up before timing it ([0038](0038-the-java-backend-spring-boot-on-virtual-threads-with-apache-httpclient.md)), and a run's warm-up went from 5 to 10 s ([0039](0039-ten-seconds-of-warm-up-for-every-backend.md)).
- [ ] One framework per language is a fair picture of that language. The two Go backends say how far a framework alone moves the numbers.

## Sources

- The owner's requests, 2026-12-27.
- [Node.js's release schedule](https://github.com/nodejs/Release), read 2026-12-27: version 26 became long-term support on 2026-10-28.
