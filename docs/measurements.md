# Measurement evidence

## Provisional stream comparison

[Run 52289462050](https://github.com/ticoteam/runner-blood/actions/runs/52289462050)
used revision `69c9874`, Blood 0.0.25 with `--release`, Ubuntu 24.04 x64 and
a 2,596,016-byte executable excluding dynamic libraries. All three streaming
jobs passed. The independent CI sample was incomplete. See the [raw data](evidence/initial/).

Each cell shows the median of five round results, with the minimum and maximum
in parentheses. Latencies are nearest-rank p95 within each round in milliseconds.
Each turn has one first delta and ten controls. Emission is the scheduled time,
commit is the return from the durable append. This first exercise models a shared
writer and network arrival using a single event loop. SQLite WAL, FULL commits,
serialization, the C binding and acknowledgement are real. See [workload](storage.md).

| Mode | Turns | Policy | Uploads per turn | First from emission | First from commit | Control from emission | Control from commit | Events/s wall |
|---|---:|---|---:|---:|---:|---:|---:|---:|
| live | 1 | fixed | 381.0 (381.0–381.0) | 46.736 (46.668–46.813) | 46.386 (46.182–46.454) | 51.859 (51.183–52.268) | 51.600 (50.792–51.924) | 100.1 (100.1–100.1) |
| live | 1 | adaptive | 389.0 (389.0–389.0) | 3.383 (3.336–3.684) | 3.113 (3.111–3.149) | 7.000 (6.886–7.113) | 6.833 (6.728–6.947) | 100.1 (100.1–100.1) |
| simulated | 1 | fixed | 382.0 (382.0–382.0) | 46.090 (46.090–46.090) | 46.090 (46.090–46.090) | 54.760 (54.760–54.760) | 54.760 (54.760–54.760) | 10534.2 (9015.2–11403.1) |
| simulated | 1 | adaptive | 390.0 (390.0–390.0) | 3.015 (3.015–3.015) | 3.015 (3.015–3.015) | 6.495 (6.495–6.495) | 6.495 (6.495–6.495) | 10089.0 (9070.3–11247.6) |
| accelerated | 1 | adaptive | 21.0 (21.0–21.0) | — | — | — | — | 151414.8 (138357.9–165815.1) |
| live | 10 | fixed | 381.0 (380.6–381.0) | 48.016 (47.399–48.925) | 47.547 (47.009–48.515) | 56.198 (52.880–57.449) | 56.001 (52.653–57.229) | 997.7 (996.8–997.8) |
| live | 10 | adaptive | 47.4 (47.2–47.6) | 3.662 (3.643–5.391) | 3.255 (3.200–4.961) | 18.309 (18.268–18.587) | 18.083 (17.986–18.375) | 998.0 (998.0–998.1) |
| simulated | 10 | fixed | 381.4 (381.4–381.4) | 46.240 (46.240–46.240) | 46.240 (46.240–46.240) | 55.625 (55.625–55.625) | 55.625 (55.625–55.625) | 5401.9 (5242.5–5549.9) |
| simulated | 10 | adaptive | 47.1 (47.1–47.1) | 3.030 (3.030–3.030) | 3.030 (3.030–3.030) | 19.910 (19.910–19.910) | 19.910 (19.910–19.910) | 6530.6 (6276.5–6692.3) |
| accelerated | 10 | adaptive | 21.0 (21.0–21.0) | — | — | — | — | 94476.5 (91372.7–96741.0) |
| live | 30 | fixed | 206.1 (165.2–206.4) | 114.381 (110.735–123.642) | 106.298 (98.117–113.785) | 141.251 (137.568–152.786) | 140.617 (137.296–152.573) | 2963.8 (2961.2–2966.4) |
| live | 30 | adaptive | 37.8 (37.5–38.3) | 23.532 (21.527–34.444) | 12.924 (12.189–25.574) | 88.640 (85.612–96.775) | 88.044 (84.253–96.271) | 2972.9 (2972.1–2973.2) |
| simulated | 30 | fixed | 206.3 (206.3–206.3) | 120.700 (120.700–120.700) | 120.700 (120.700–120.700) | 142.175 (142.175–142.175) | 142.175 (142.175–142.175) | 4928.8 (4465.9–4981.5) |
| simulated | 30 | adaptive | 37.1 (37.1–37.1) | 3.030 (3.030–3.030) | 3.030 (3.030–3.030) | 92.655 (92.655–92.655) | 92.655 (92.655–92.655) | 5332.4 (4915.2–5387.9) |
| accelerated | 30 | adaptive | 21.0 (21.0–21.0) | — | — | — | — | 100008.6 (91495.3–102348.3) |

The simulated service clock excludes disk and CPU time. Its elapsed throughput
is the cost of running the simulation. The accelerated path uses 100-row bursts.
The initial parent used wait4 for resource readings. Its peak can include
the high-water mark inherited at fork from Python. Later runtime samples
use GNU time to separate the measured process. The Python harness is excluded
from the initial stream process figures.

Pairs 2 and 3 completed both caches. Pairs 1 and 5 stopped in the cold worktree
suite and pair 4 stopped in the cold voice suite. All five partial or complete
phase files are retained, including nonzero exit codes. No five-pair median
is claimed. Admission tests were absent at this revision. Cold here means a
fresh compiler cache, then check, debug build and optimized build in that order.
Warm means a restored copy of that cache, removed executable outputs and the
same source directory. The pack and restore are local to the hosted worker.
Compiler download, native dependencies and proof inputs are shared by each pair.
The proof dependency phase includes one model evaluation to populate the npm
cache. The behavior edit changes the version message and checks the binary output.

## Instrumented functional run

[4a0ec18](https://github.com/ticoteam/runner-blood/actions/runs/52290485812)
used standard GitHub-hosted Ubuntu x64. Each step below ran once.
[Machine-readable phase records](evidence/initial/verification.jsonl)
include exit codes and page faults. GNU time includes CPU of waited-for children.
RSS is the largest single process in KiB. Aggregate memory use is unknown.
I/O is counted in filesystem input and output blocks. Switches are voluntary
and involuntary counts. A measured zero in a short phase is below the timer's
resolution. Average cores are undefined when the measured wall interval is zero.
The idle row measures the Blood process alone against a separate loopback hub.
Integration includes Python, the runner, fake provider children and hub.

| Step | Exit | Wall s | User s | System s | CPU s | Cores | RSS KiB | I/O in, out | Switches vol, invol |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| bootstrap | 0 | 15.12 | 11.48 | 2.12 | 13.6 | 0.899 | 198556 | 447000, 1739720 | 13535, 368 |
| check | 0 | 1.34 | 2.82 | 0.53 | 3.35 | 2.500 | 500292 | 0, 178768 | 534, 440 |
| debug | 0 | 6.06 | 14.39 | 1.09 | 15.48 | 2.554 | 590424 | 190984, 285632 | 9515, 2860 |
| unit | 0 | 4.01 | 5.36 | 0.73 | 6.09 | 1.519 | 286992 | 153544, 145232 | 5447, 785 |
| startup | 0 | 0 | 0 | 0 | 0 | — | 10920 | 96, 0 | 3, 0 |
| idle | 0 | 5.02 | 0 | 0.01 | 0.01 | 0.002 | 18992 | 0, 1112 | 296, 0 |
| storage | 0 | 0.1 | 0.04 | 0.02 | 0.06 | 0.600 | 19632 | 0, 6432 | 221, 2 |
| models | 0 | 23.75 | 19.97 | 4.64 | 24.61 | 1.036 | 159356 | 153896, 59664 | 201674, 2488 |
| lifecycle | 0 | 0.61 | 0.09 | 0.03 | 0.12 | 0.197 | 27028 | 0, 8 | 96, 4 |
| worktrees | 0 | 2.1 | 0.31 | 0.68 | 0.99 | 0.471 | 14312 | 1152, 3704 | 2376, 48 |
| providers | 0 | 0.14 | 0.07 | 0.07 | 0.14 | 1.000 | 14764 | 0, 8 | 90, 10 |
| integration | 0 | 20.94 | 0.57 | 0.4 | 0.97 | 0.046 | 23964 | 0, 48912 | 11621, 38 |
| process | 0 | 5.7 | 0.41 | 0.25 | 0.66 | 0.116 | 22056 | 0, 14608 | 2996, 14 |
| catalog | 0 | 0.26 | 0.11 | 0.15 | 0.26 | 1.000 | 14816 | 0, 8 | 210, 39 |
| commands | 0 | 0.31 | 0.13 | 0.17 | 0.3 | 0.968 | 18088 | 0, 360 | 308, 28 |
| jobs | 0 | 10.91 | 0.46 | 0.3 | 0.76 | 0.070 | 24060 | 416, 624 | 2029, 9 |
| fallback | 0 | 2.1 | 0.18 | 0.09 | 0.27 | 0.129 | 22300 | 0, 6280 | 1033, 5 |
| services | 0 | 0.06 | 0.04 | 0.02 | 0.06 | 1.000 | 13980 | 0, 8 | 29, 3 |
| maintenance | 0 | 0.75 | 0.11 | 0.12 | 0.23 | 0.307 | 23552 | 0, 3288 | 343, 12 |
| accounts | 0 | 0.12 | 0.06 | 0.05 | 0.11 | 0.917 | 14604 | 0, 0 | 77, 7 |
| isolation | 0 | 0.11 | 0.05 | 0.05 | 0.1 | 0.909 | 14400 | 0, 56 | 70, 8 |
| voice | 0 | 8.05 | 0.2 | 0.12 | 0.32 | 0.040 | 22952 | 0, 4632 | 4373, 6 |
| bridge | 0 | 3.58 | 0.23 | 0.19 | 0.42 | 0.117 | 22052 | 0, 6864 | 2054, 18 |
| admission | 0 | 7.42 | 0.23 | 0.14 | 0.37 | 0.050 | 22852 | 0, 8440 | 3813, 10 |
| skills | 0 | 1.2 | 0.18 | 0.08 | 0.26 | 0.217 | 22188 | 0, 5272 | 1118, 7 |
| benchmark | 0 | 1.24 | 0.33 | 0.26 | 0.59 | 0.476 | 14864 | 112, 119856 | 7227, 1 |
| inventory | 0 | 0.98 | 0.79 | 0.19 | 0.98 | 1.000 | 17332 | 24, 776 | 613, 25 |

## Reproduction on trusted workers

The verification workflow runs on branch pushes containing code. The study
workflow runs when the maintainer changes `ci/study.json` on the assigned branch.
The elapsed HTTP comparison uses `ci/http.json` on the same branch. Both run
only in this repository, with the maintainer actor and a pinned checkout.
Keep all compilation, testing and measurements on GitHub-hosted workers.
The original Rust baseline is measured separately by the comparison coordinator.
