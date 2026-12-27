# 0035. A stopped full run goes on with `--resume`, from what its own runs' files say

- Status: Accepted
- Date: 2026-12-27

## Context

A pass took 2 h 30 min for three backends: 194 runs, 46 s each on average ([runner](../../docs/runner.md#a-check-of-the-workloads-on-2026-12-17)). With six backends there are 13 targets in a pass, against 7, so a pass takes about 4.6 hours and three about 14 (computed). A run that long gets stopped: the machine is needed, or a load fails. Each run was saved as it ended, but nothing said which full run it belonged to, so a stopped one had to start over.

## Decision

- **`docker compose run --rm runner --resume` goes on with the last full run.** Each run's file names its full run, by the time it started, and the options it was asked with (schema 10). `--resume` takes those options, and no other.
- **The files are the only record of progress.** A full run's work follows from its options and its runs' results, the ceilings' searches included. So the runner goes through it from the start, takes each saved run in place of a new one, and makes the first that's missing. The run that was under way when it stopped is made again.
- **It refuses if what it measures has changed:** the schema, a backend's or an upstream's image, their limits, the load generator's cores, or the machine. The runs still missing would measure something else.
- **The method doesn't change to save time:** runs of 30 s, and a ceiling searched from scratch in each pass. A full run is made over several nights instead, stopped with Ctrl-C and resumed.

## Alternatives considered

| Option | Why we didn't choose it |
|---|---|
| Skip whatever is already saved, without being asked | A deliberate repeat and a resume would look the same |
| A file of progress | A second record, which could disagree with the runs |
| Measure for 20 s, about 22% shorter | Python's stalls last seconds, and would weigh more in a short run |
| Start passes 2 and 3 from the first pass's ceiling, about 17% shorter (computed) | The passes would no longer be independent |

## Consequences

- `--resume` on a full run that ended prints its tables again, and runs nothing.
- A full run made over several nights spans several states of the machine. Each run still records its own timers and load.
- Rebuilding an image, even without a change of code, may give it a new ID, and end the chance to resume.

## Sources

- Our own check, on 2026-12-27, on the development Mac: a full run of two runs, stopped with SIGINT in the second. `--resume` made that one only, and its table held both; a second `--resume` ran nothing.
