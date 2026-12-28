# 0040. The web UI: Starlette and a page without a build, starting the runner as a process

- Status: Accepted
- Date: 2026-12-28

## Context

[0007](0007-a-web-ui-that-runs-the-benchmark-and-shows-its-results.md) asks for a simple web UI: the runs, one run, the backends compared with charts, and a way to start a run through the same runner. It must stay quiet during a run. Its stack, and how it starts a run, were left to plan step 6.1.

## Decision

A Compose service, `web`, on `127.0.0.1:8030`, in the evaluation tool's own package:
- **The server:** Starlette 1.10.0 on uvicorn 0.54.0, the versions the Python backend has ([`web.py`](../../bench/bench/web.py)). It reads `runs/`, with nothing else stored.
- **The page:** HTML, CSS and one JavaScript module, as they're written, with the charts drawn as SVG ([`page/`](../../bench/bench/page/)). No library, and no build.
- **A run is started as `python -m bench.runner`,** with the options a person would type. The service extends the runner's, so the process has the same image, cores, open files and network settings. Its Stop button sends Ctrl-C's signal, and `--resume` goes on from there.
- **During a run, it reads no run's file.** A page that's open asks every 5 s how far the runner has got.
- **What's compared** is one full run at a time, or one day, commit and machine for the runs made before full runs had a name. Runs of two machines are never put together ([0008](0008-run-anywhere-with-docker-and-record-the-machine.md)).
- **A rate a backend didn't keep up with has no point in the charts,** since its latency is the load generator's queue. The table says so.
- **Another site can't use it.** The service holds Docker's socket, so it answers only to `127.0.0.1` and `localhost`, and starts nothing without a JSON body, which a browser doesn't let another site send.

## Alternatives considered

| Option | Why we didn't choose it |
|---|---|
| Python's `http.server` | Its documentation says it isn't recommended for production |
| React or Svelte, with a chart library | A second toolchain, for four pages |
| `docker compose run` from inside the service | The repository's folder is at another path inside, so the runner's mounts would point nowhere |

## Consequences

- A runner typed in a terminal and one started here can't run together: the page refuses, and the terminal's doesn't check.
- Stopping the service stops its run, which can be resumed.
- The page's JavaScript has no gate of its own yet: only the server's code is linted, typed and tested.

## Assumptions to verify

- [ ] The page's progress doesn't measurably change a run. Check with the same run, the page open and closed. Carried over from 0007.

## Sources

- [Starlette's middleware](https://github.com/Kludex/starlette/blob/1.10.0/docs/middleware.md) and [test client](https://github.com/Kludex/starlette/blob/1.10.0/docs/testclient.md), read on 2026-12-28.
