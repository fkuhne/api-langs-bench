# The web UI

It shows the saved runs, compares the backends, and starts a full run through the [runner](runner.md) ([0040](../spec/decisions/0040-the-web-ui-starlette-and-a-page-without-a-build-starting-the-runner-as-a-process.md)). The words used here are explained in [the guide](README.md#the-words-used-here).

```text
docker compose up -d --wait web
```

Then open `http://127.0.0.1:8030`. `WEB_PORT` in `.env` changes the port. If you change `BENCH_MACHINE` or a limit in `.env`, run the command again, since the runs it starts take the settings it was started with.

- **Compare:** one full run at a time, for one workload and one upstream: the median and the p99 past the due time, the CPU a request took, the highest memory, and each ceiling, if the run searched for them. The table below the charts has every number. A backend without a point at a rate didn't keep up with it, or stopped.
- **Runs:** every run saved, found by its file's name, such as `go-gin stream-20`. A run's own page has its whole file, without the load generator's output.
- **Start a run:** the backends, the upstreams, the workloads, the rates and the passes, as the runner's options, with about how long it takes. While it's on, the page shows what the runner prints. **Stop the run** does what Ctrl-C does, and **Go on with the last one** is `--resume`.

**While a run is on, leave the page alone.** An open page asks every 5 s how far the runner has got, and the server reads no other file. Whether that changes a run hasn't been measured yet. Stopping the service, or `docker compose down`, stops its run first.

**Checked on 2026-12-28,** on the Mac: it reads the 669 runs in `runs/`, back to the first schema, in 1.2 s, once. A run started from it, then stopped after a few seconds, ended with code 130, saved nothing, and left every backend running, as Ctrl-C does in a terminal. Nine runs started from it have the same files, commands and limits as those started from a terminal.
