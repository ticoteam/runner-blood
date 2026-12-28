# Paired loopback measurements on four workers

[Hosted run 52297524209](https://github.com/ticoteam/runner-blood/actions/runs/52297524209) used the [paired workflow](../.github/workflows/variance.yml) at 3f23d05. Each standard Ubuntu 24.04 x64 worker built both frozen revisions with separate caches and one compiler. Each ran adaptive HTTP at 30 turns and then at one turn. All 80 elapsed rounds passed exact content checks on disk and at the hub. See the [workload and process boundaries](loopback.md) and [raw per-round results and build costs](evidence/variance).

The earlier 87.316 to 2.362 ms change in scheduled first delta at 30 turns **does not reproduce as a consistent revision improvement**. On three workers revision B was slower. On worker 3 both were near 2 ms. Worker 4 also showed 165.165 ms scheduled control latency on B. The results leave substantial variation within and across machines. These observations cannot identify a cause or isolate a CPU model effect.

| Worker | CPU | Order at each load |
|---|---|---|
| 1 | AMD EPYC 7763 | A then B |
| 2 | Intel Xeon Platinum 8573C | B then A |
| 3 | Intel Xeon 6975P-C | A then B |
| 4 | AMD EPYC 9V45 | B then A |

A is 6371cfb and B is 726408a. All workers had four logical CPUs. Table entries are medians of five round results. Each latency in ms uses nearest-rank p95 within each round. At one turn first text has one sample and **control p95 is the maximum of ten events**. At 30 turns the counts are 30 and 300. Scheduled latency runs from due time to hub ingress before the shared writer lock. Wait covers due time to actual emission. Emitted latency runs from emission to ingress. Quantiles do not add. CPU seconds and peak RSS KiB apply to the Blood process with native adapters. Separate hub and driver costs, commit latency, I/O, context switches and individual rounds are in the raw files.

| Worker | Revision | Turns | First scheduled | Wait | Emitted | Control scheduled | Wait | Emitted | Uploads/turn | CPU s | RSS KiB |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 1 | 6371cfb | 1 | 1.464 | 0.217 | 1.280 | 1.753 | 0.513 | 1.429 | 383.0 | 0.65 | 15428 |
| 1 | 6371cfb | 30 | 44.336 | 10.724 | 39.913 | 30.856 | 2.179 | 29.809 | 44.0 | 5.60 | 18992 |
| 1 | 726408a | 1 | 1.555 | 0.294 | 1.321 | 3.058 | 0.498 | 2.556 | 383.0 | 0.67 | 15312 |
| 1 | 726408a | 30 | 44.806 | 10.028 | 38.146 | 28.867 | 2.200 | 28.235 | 44.0 | 5.63 | 18884 |
| 2 | 6371cfb | 1 | 1.652 | 0.167 | 1.471 | 2.710 | 0.537 | 2.592 | 383.0 | 0.62 | 15460 |
| 2 | 6371cfb | 30 | 51.963 | 11.256 | 43.808 | 27.425 | 1.781 | 26.916 | 43.9 | 3.79 | 18964 |
| 2 | 726408a | 1 | 1.476 | 0.052 | 1.459 | 4.623 | 0.491 | 4.298 | 383.0 | 0.61 | 15500 |
| 2 | 726408a | 30 | 57.420 | 13.032 | 44.796 | 28.086 | 1.863 | 27.430 | 43.9 | 3.77 | 19224 |
| 3 | 6371cfb | 1 | 1.171 | 0.176 | 0.992 | 1.551 | 0.520 | 1.208 | 385.0 | 0.35 | 15420 |
| 3 | 6371cfb | 30 | 2.374 | 0.828 | 1.729 | 28.134 | 0.680 | 27.676 | 43.6 | 2.35 | 18804 |
| 3 | 726408a | 1 | 1.230 | 0.188 | 0.999 | 1.576 | 0.556 | 1.205 | 385.0 | 0.35 | 15508 |
| 3 | 726408a | 30 | 2.088 | 0.790 | 1.592 | 28.406 | 0.672 | 27.986 | 43.7 | 2.34 | 18964 |
| 4 | 6371cfb | 1 | 1.461 | 0.381 | 1.094 | 1.492 | 0.455 | 1.132 | 386.0 | 0.39 | 15544 |
| 4 | 6371cfb | 30 | 17.366 | 3.437 | 14.258 | 29.699 | 0.939 | 29.174 | 43.9 | 2.57 | 19028 |
| 4 | 726408a | 1 | 1.581 | 0.480 | 1.134 | 3.994 | 0.504 | 3.853 | 386.0 | 0.41 | 15680 |
| 4 | 726408a | 30 | 37.806 | 10.627 | 33.143 | 165.165 | 7.736 | 139.810 | 43.3 | 2.51 | 20212 |
