# Isolated test groups at C4

The [exploratory trial](https://github.com/ticoteam/runner-blood/actions/runs/52330234880)
completed on 2026-12-28. **Four groups finished in 360 seconds versus 1,022 seconds
serially**, including checkout, setup and artifact handling. That is 2.84 times
as fast in this single observation. It took 1,357 worker seconds versus 1,022
(+32.8%) and 719.32 measured CPU seconds versus 332.97 (+116%). I would use
groups when review latency matters and retain the serial [C4](checkpoint-ci.md)
series for comparing implementations.

| Arm | From commit s | From run creation s | Job span s | Sum of jobs s | Setup and pair CPU s | Largest single RSS KiB | Sum of observed tree peaks KiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Serial | 1029 | 1026 | 1022 | 1022 | 332.97 | 690500 | 731024 |
| Four groups | 367 | 364 | 360 | 1357 | 719.32 | 690296 | 2942088 |

All five jobs entered the queue at 15:51:15 UTC and started at 15:51:18.
The commit clock was 15:51:11, run creation 15:51:14. The slowest group
finished at 15:57:18 and the serial job at 16:08:20. GitHub reported zero
billable Ubuntu milliseconds for the public run. Cost in currency is unknown.
The commit clock approximates push time. The two arms ran in one matrix.

| Worker | CPU | Drivers per leg | Setup s | Pair s | Cold drivers s | Restored drivers s | Job s | User + system CPU s | Single RSS KiB | Tree RSS KiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| [serial](https://github.com/ticoteam/runner-blood/actions/runs/52330234880/job/161847121193) | AMD EPYC 7763 | 32 | 16.093 | 998.989 | 443.158 | 442.663 | 1022 | 271.81 + 61.16 | 690500 | 731024 |
| [A](https://github.com/ticoteam/runner-blood/actions/runs/52330234880/job/161847121599) | Intel(R) Xeon(R) 6975P-C | 5 | 38.451 | 302.128 | 110.386 | 110.109 | 352 | 161.20 + 14.57 | 666552 | 683296 |
| [B](https://github.com/ticoteam/runner-blood/actions/runs/52330234880/job/161847121780) | Intel(R) Xeon(R) 6975P-C | 7 | 34.936 | 289.805 | 105.595 | 105.428 | 336 | 170.31 + 18.89 | 665936 | 770580 |
| [C](https://github.com/ticoteam/runner-blood/actions/runs/52330234880/job/161847121561) | AMD EPYC 9V45 | 9 | 12.295 | 289.921 | 108.117 | 110.972 | 309 | 144.17 + 29.89 | 688156 | 702712 |
| [D](https://github.com/ticoteam/runner-blood/actions/runs/52330234880/job/161847121591) | Intel(R) Xeon(R) 6975P-C | 11 | 42.667 | 305.468 | 109.586 | 110.387 | 360 | 163.87 + 16.42 | 690296 | 785500 |

## What changed

* The [workflow](../.github/workflows/grouped.yml) at [221157e](https://github.com/ticoteam/runner-blood/commit/221157e1bdff3b1a910d6c867879b5cd028cabfe) checks out [c0b7630](https://github.com/ticoteam/runner-blood/commit/c0b76300d2fae10f223e3b88831762f2908ddd67) in each job. Each Ubuntu 24.04 x64 VM has four cores, its own compiler bootstrap, source copy, temporary files, HOME, cache, reference blobs and model checker. No test deadline changed. Tests inside one job run serially. No fork or pull request content enters the trial.
* [Assignments](../ci/grouping.py) use the first C4 worker's driver durations, assigning the longest remaining driver to the shortest group. Both legs verified the 32-driver union, no duplicate and no omission. The sum of driver times was 433.684 s cold and 436.896 s restored across groups, close to 443.158 and 442.663 s serially. The wall saving comes from overlapping those waits.
* Every worker repeated the native tests (201/201 per leg), model checks, builds, behavior edit and binary checks with the pre-edit snapshot protocol. Blood 0.0.25 produced 9,259,048-byte debug and 4,594,960-byte optimized binaries on all workers. All 308 measured commands exited zero, including the outer measurements. There were no failed variants. Group D took longest, including 42.667 s of setup. Groups A, B and D each took longer to set up than serial. Hardware differed, so this observation cannot isolate the scheduling effect from machine variation.

## Reading the data

[Raw data](evidence/grouped/) includes assignment lists, clocks, exit codes, hardware,
CPU, I/O, switches, RSS and [job times](evidence/grouped/jobs.json). Each resources
file begins with setup and the whole pair. Sum only those two rows for total
measured CPU, including the sampler and waited-for children. Inner rows overlap.
GitHub's checkout, upload and service overhead are outside that CPU measure.
GNU time reports the largest single process. The [100 ms sampler](../ci/tree_sample.py)
walks the timed command and descendants, excluding itself. It may miss short peaks
and counts shared pages more than once. The sum of per-worker observed maxima
is a noncoincident envelope. Simultaneous physical memory use is unknown.
