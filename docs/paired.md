# Paired hosted CI timings

## Cohort A, repeated warm edit

[Run 52291778396](https://github.com/ticoteam/runner-blood/actions/runs/52291778396)
at `4cb1871` used the runner source from `60377c8`. Five standard hosted
Ubuntu 24.04 x64 workers each ran two builds in sequence. All ten samples
passed, each with 88 Blood tests and the drivers listed below. This measures
the suite at the specified revision. Each number is seconds, median and
minimum–maximum. A dash means that phase belongs to another column.
[Phase data and GNU time records](evidence/paired/) include all resource
counters and the version, affinity, memory and size per worker.

Blood 0.0.25 (e480e909), Clang 18.1.3, 4 CPUs, about 16,367,500 KiB RAM.
The 6,054,608 byte debug build used `--dev`, and the 2,835,792 byte
optimized build used `--release`. Bootstrap downloads and checks the
precompiled public compiler. The proof dependency step also executes the
first model once. The proof phases run both models, broken controls and
schedule comparisons with the same pinned inputs offline.

**Repeated edit caveat.** The cold sample changed the version string and
observed it in the optimized executable. It restored the source and packed
the compiler cache after this change. Consequently the warm edit could reuse
the exact same edited objects. Treat its 0.536 s median optimized edit as
a repeated edit. The original warm build also reused the source directory.
The cache is a local tar snapshot within a job. Remote cache transfer cost
was not measured.

| Phase | Shared | Cold | Restored |
|---|---:|---:|---:|
| bootstrap | 2.514 (2.068–3.047) | — | — |
| native_dependencies | 13.774 (10.156–39.150) | — | — |
| model_fetch | 0.561 (0.154–0.793) | — | — |
| proof_dependency | 4.144 (3.582–7.717) | — | — |
| check | — | 1.136 (1.089–1.357) | 0.071 (0.052–0.078) |
| debug | — | 9.643 (6.164–11.900) | 0.477 (0.428–0.557) |
| release | — | 10.870 (9.981–15.965) | 0.545 (0.494–0.686) |
| noop | — | 0.009 (0.006–0.016) | 0.010 (0.006–0.010) |
| unit | — | 4.928 (3.346–5.498) | 0.641 (0.561–0.779) |
| storage | — | 0.084 (0.061–0.098) | 0.082 (0.062–0.091) |
| lifecycle | — | 0.594 (0.579–0.614) | 0.595 (0.580–0.612) |
| worktrees | — | 1.908 (1.571–2.036) | 1.905 (1.542–2.121) |
| providers/replay | — | 0.142 (0.104–0.157) | 0.156 (0.103–0.163) |
| providers/process | — | 5.710 (5.401–6.188) | 5.566 (5.338–5.658) |
| integration | — | 21.412 (20.997–21.828) | 20.961 (20.615–22.071) |
| catalog | — | 0.248 (0.164–0.294) | 0.239 (0.169–0.293) |
| commands | — | 0.259 (0.186–1.026) | 0.300 (0.182–2.724) |
| jobs | — | 12.046 (11.968–12.088) | 12.519 (12.035–13.951) |
| maintenance | — | 0.746 (0.669–0.758) | 0.738 (0.669–0.767) |
| services | — | 0.058 (0.049–0.068) | 0.055 (0.049–0.069) |
| providers/fallback | — | 2.082 (2.024–2.142) | 2.081 (2.019–2.111) |
| isolation | — | 0.096 (0.075–0.111) | 0.096 (0.074–0.110) |
| accounts | — | 0.108 (0.077–0.121) | 0.106 (0.080–0.123) |
| admission | — | 7.382 (7.364–7.453) | 7.380 (7.336–7.466) |
| bridge | — | 7.906 (7.841–8.076) | 7.872 (7.805–7.969) |
| providers/voice | — | 8.011 (7.982–8.104) | 8.029 (7.961–8.102) |
| providers/skills | — | 1.175 (1.107–1.247) | 1.162 (1.109–1.198) |
| proof | — | 10.181 (9.669–16.172) | 10.167 (9.706–16.194) |
| edit_check | — | 0.062 (0.049–0.073) | 0.067 (0.050–0.079) |
| edit_debug | — | 0.675 (0.619–0.869) | 0.486 (0.463–0.628) |
| edit_release | — | 1.272 (1.246–1.765) | 0.536 (0.491–0.676) |
| edit_observed | — | 0.006 (0.005–0.006) | 0.006 (0.005–0.007) |
| cache_pack | 0.212 (0.131–0.270) | — | — |
| cache_restore | 0.240 (0.145–0.312) | — | — |

All times below are UTC on 2026-12-28. Job queue is job creation to start.
Push time is approximated by the commit at 12:08:46. The workflow was created
at 12:08:49. Each pair was created at 12:08:50 and started at 12:08:53.

| Pair | End UTC | Queue s | Job s | Commit to pair s |
|---:|---|---:|---:|---:|
| 1 | 12:12:58 | 3 | 245 | 252 |
| 2 | 12:12:35 | 3 | 222 | 229 |
| 3 | 12:12:34 | 3 | 221 | 228 |
| 4 | 12:12:22 | 3 | 209 | 216 |
| 5 | 12:13:05 | 3 | 252 | 259 |
| Median (range) | | 3 (3–3) | 222 (209–252) | 229 (216–259) |

Including concurrent modeled workloads the workflow finished at 12:14:21,
332 s after creation and 335 s from commit. GitHub's timing API reported
zero billable Ubuntu milliseconds. Actual monetary cost is unknown.
