# Benchmark against the production Rust runner

This compares the Rust runner Tico ships with Blood's real mode. The older
studies in this folder, including [measurements](measurements.md), used a
separate Rust rewrite and Blood's synthetic mode. Their numbers do not answer
this question.

**There is no result yet.** The one full run waits for the final revisions of
both runners. So far one small run has proved the harness; see below.

## Run it

`ci/bench.json` names the builds by full commit. A push that changes it starts
`real-bench.yml` on `mchusma/prod-bench` or `mchusma/runner-blood`, and nothing
else does. Put `[no bench]` in the head commit message to merge without a run.

For the final comparison, replace the file with this and fill in two commits.
Both must be pushed to their public repositories.

```json
{
  "builds": [
    {"label": "rust-base", "kind": "rust", "sha": "975f3542995bfadd5a729e461fe0a5568e2b037e"},
    {"label": "rust-final", "kind": "rust", "sha": "FULL COMMIT OF TICO"},
    {"label": "blood-final", "kind": "blood", "sha": "FULL COMMIT OF RUNNER-BLOOD"}
  ],
  "compare": [["rust-final", "rust-base"], ["blood-final", "rust-base"], ["blood-final", "rust-final"]],
  "workers": 6,
  "passes": 2,
  "build_repeats": 3
}
```

It should take about 23 minutes: 3 to build and 19 to 20 to measure, worked out
from the timings of the small run. At most nine jobs run at once. The table is in
the log and summary of the `table` job. The `benchmark` artifact holds it with
the raw JSON. To print it again:

```sh
gh run download RUN -n benchmark -D results
python3 ci/bench/table.py results --short
```

`table.py` reads the labels from `ci/bench.json`, so use the revision that ran.

## What is measured

Every build is an optimized build of its own commit on `ubuntu-24.04` x64. Both
runners talk plain HTTP on loopback to one hub stand-in (`ci/bench/hub.py`) and
start one stand-in Pi written in C (`ci/bench/pi.c`). No model, account or live
hub is involved.

- 1, 10 and 30 turns at once, text only and with a tool call every 50 fragments.
  Each turn writes a fragment every 10 ms, as Pi does, repeating the message so far.
- Delay from the write in the provider to the arrival at the hub, on one clock.
- Runner CPU, memory (PSS), descriptors and threads from `/proc`, without the
  provider. fsync calls are counted by the kernel's tracepoints.
- Cold start, a restart after a kill with ten turns streaming and a state
  database of about 120 MiB, and three idle minutes with 30 bots.
- Clean build time without a cache, and binary size.

A trial counts only when every fragment and tool event arrived once and in
order, the answer is the last message, and the runner stopped cleanly. Otherwise
it is listed as failed and gives no numbers, and the job fails.

Six workers cover all six orders of three builds. The second pass reverses the
order. Differences are taken inside a worker first, because hosted machines have
different processors. `=` marks a difference with the same sign in every worker.
With six workers chance alone does that about once in 32 rows, so a small
difference marked `=` on one row proves little.

## Is the harness the limit?

The table ends with rows that answer this for each cell: how long an unrelated
request to the hub waits, hub CPU, how late the provider writes, and how busy the
machine is.

[Run 52527505014](https://github.com/ticoteam/runner-blood/actions/runs/52527505014)
was the small run: two workers, one pass, Rust `975f354` and `bd2b4f8`, Blood
`366ab92`. All 60 trials passed, with 760,800 fragments and 14,544 tool events.
At 30 turns the hub used under 5% of a core, an unrelated request took 0.5 ms at
p95, the provider was 0.08 ms late at p95 and the machine was at most 12% busy.
Two workers are too few to compare the runners.

That run also showed two faults of the harness, corrected since and not run
again: the first trial on a new machine read high, so each build now runs once
unrecorded first, and four routes that a real hub answers with an empty list
answered 404.

## Read it with care

- "All text" is mostly policy. Both runners send the first text and tool events
  at once and hold later text back, longer with more turns, to spare the hub.
  Compare it together with uploads a turn.
- Hosted disks sometimes stall for hundreds of milliseconds. Both runners sync
  before they upload, so a stall lands in a p95. The range shows it.
- With one turn at once, p95 is the worst of five turns.
- Rust reserves a start place and asks for a GitHub token before each provider
  start; Blood does neither here. That is part of "claim to provider start".
- Blood uses the system's SQLite and libcurl. Rust carries its own, so the binary
  sizes do not cover the same code.
- Rust keeps a provider for each finished conversation, Blood keeps fewer. The
  runner's memory leaves providers out; the table counts them in its own row.
- Bots are plain folders. Refreshing a Git checkout, isolation between bots, TLS
  and other providers than Pi are not measured.
