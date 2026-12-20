# 0032. A token closer than 1 ms to the one before counts as joined

- Status: Accepted
- Date: 2026-12-20
- Supersedes, in part: [0031](0031-stream-behaviour-a-probe-of-our-own-rides-on-every-streamed-run-and-leaves-are-timed-on-the-monotonic-clock.md), its joined token

## Context

[0031](0031-stream-behaviour-a-probe-of-our-own-rides-on-every-streamed-run-and-leaves-are-timed-on-the-monotonic-clock.md) counted a token as joined, a sign the backend buffers, when it came in the same read as the one before. The probe reads each stream with httpx2, which yields one piece for each HTTP chunk, not for each read from the socket. Every backend writes each event as a chunk of its own. So in the check of 2026-12-17, the share read 0.0 in all 125 runs, even where the median gap was 0.02 ms ([runner](../../docs/runner.md#the-check-on-2026-12-17)). The sketch before it had read the socket itself, and saw joins.

## Decision

A token that comes less than 1 ms after the one before counts as joined: a tenth of the fakes' 10 ms gap. The share is still `timed.joined`, and run files with this meaning are schema 8. Schema 7's runs can be read again from their histograms of gaps, whose bins below 10 hold the gaps under 1 ms.

## Alternatives considered

| Option | Why we didn't choose it |
|---|---|
| The probe reads the socket itself, with its own HTTP parsing | More code to get right, and a new check run. The gaps say the same thing a client sees. |

## Consequences

- The 125 runs of the check keep their meaning: their joined share is read from their histograms ([runner](../../docs/runner.md#the-check-on-2026-12-17)).
- A threshold decides what's joined. A backend 1.1 ms behind on one token and on time on the next isn't counted.

## Assumptions to verify

- [ ] 1 ms is far enough above the probe's own spread: the fake server alone joined 0 to 0.5% of its tokens at the rates it served up to 500/s, in the check.

## Sources

- The check of 2026-12-17: [runner](../../docs/runner.md#the-check-on-2026-12-17).
- httpx2 2.13.1's `Response.aiter_raw`, read through the probe's tests ([`test_probe.py`](../../bench/tests/test_probe.py)).
