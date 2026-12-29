# Paired hosted CI timings

[The C4 development checkpoint](checkpoint-ci.md) reports a separate five-pair series on the expanded suite. The earlier cohorts below are frozen.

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
| noop (`blood check`) | — | 0.009 (0.006–0.016) | 0.010 (0.006–0.010) |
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

## Cohort B3, first edit after restoring the unedited cache

[Run 52296674320](https://github.com/ticoteam/runner-blood/actions/runs/52296674320)
was dispatched at `2a0e180`. Five GitHub-hosted Ubuntu 24.04 x64 jobs
each checked out `f873723`, the same runner source as `726408a`. Each
replaced only tests/trust.py with the corrected negative fixture from
the dispatch commit. Raw records carry that dispatch SHA. The [phase
timings and GNU time records](evidence/B3/) cover all ten samples. Each
ran 102 native tests without skips. The replay step here used independent
fixtures. Offline public recordings run separately in verification.
The stream job was intentionally skipped on this timing retry.

The workflow packed BLOOD_CACHE_DIR **before the first edit** and moved
the edited tree, home and cache aside before restoring. Both debug and
optimized binaries had to show the old version text before editing and
the new text afterward. No remote cache transfer was included. The archive
was 327,239,680 bytes at the median (327,229,440–327,239,680). Compiler
and machine records show Blood 0.0.25 e480e909, Clang 18.1.3, 4 cores and
about 16,367,500 KiB RAM. Executables measured 7,029,328 bytes with
`--dev` and 3,404,128 with `--release`.

**Result.** The restored optimized edit took 1.071 s (0.822–1.346),
close to the cold-tree edit's 1.083 s. Cohort A's repeated edit took
0.536 s. The code, worker allocation and reset procedure also changed.
These results cannot isolate the effect of preloading an edited object.

| Phase, seconds | Shared | Cold | Restored |
|---|---:|---:|---:|
| bootstrap | 2.773 (2.102–3.041) | — | — |
| native_dependencies | 12.083 (11.565–26.925) | — | — |
| model_fetch | 0.169 (0.154–0.571) | — | — |
| proof_dependency | 5.499 (4.127–9.825) | — | — |
| check | — | 1.376 (1.122–1.542) | 1.373 (1.102–1.516) |
| debug | — | 9.466 (5.482–12.563) | 3.022 (2.346–3.400) |
| release | — | 14.655 (10.594–19.682) | 0.962 (0.763–1.157) |
| original_debug | — | 0.006 (0.005–0.006) | 0.006 (0.005–0.007) |
| original_release | — | 0.005 (0.004–0.005) | 0.005 (0.004–0.006) |
| noop (`blood check`) | — | 0.009 (0.007–0.011) | 0.009 (0.007–0.011) |
| unit | — | 4.378 (3.847–5.596) | 1.338 (1.026–1.552) |
| storage | — | 0.095 (0.070–0.250) | 0.095 (0.066–0.122) |
| lifecycle | — | 0.594 (0.577–0.611) | 0.593 (0.576–0.611) |
| worktrees | — | 2.988 (2.948–4.094) | 2.765 (2.487–3.074) |
| providers/replay | — | 0.214 (0.192–0.248) | 0.214 (0.182–0.256) |
| providers/process | — | 12.552 (12.190–12.811) | 12.198 (11.709–14.956) |
| integration | — | 22.489 (22.271–22.663) | 24.482 (22.456–27.093) |
| catalog | — | 0.360 (0.290–0.409) | 0.354 (0.310–0.412) |
| commands | — | 0.350 (0.293–0.384) | 0.360 (0.290–0.477) |
| jobs | — | 13.189 (13.032–13.575) | 13.173 (13.040–14.574) |
| maintenance | — | 2.918 (2.855–3.161) | 2.901 (2.865–3.168) |
| services | — | 0.076 (0.067–0.089) | 0.075 (0.070–0.094) |
| providers/fallback | — | 4.060 (3.990–4.164) | 4.062 (3.983–4.577) |
| isolation | — | 0.129 (0.116–0.150) | 0.131 (0.112–0.173) |
| accounts | — | 0.154 (0.139–0.176) | 0.155 (0.140–0.760) |
| admission | — | 11.747 (11.597–12.319) | 11.753 (11.518–12.411) |
| bridge | — | 10.268 (9.935–10.434) | 10.346 (9.937–10.810) |
| providers/voice | — | 8.061 (7.964–8.288) | 8.068 (7.964–8.089) |
| providers/skills | — | 1.210 (1.106–1.839) | 1.198 (1.107–1.363) |
| providers/context | — | 0.229 (0.194–0.261) | 0.232 (0.195–0.291) |
| closed_wal | — | 0.610 (0.576–0.921) | 0.610 (0.557–0.731) |
| trust | — | 1.233 (1.168–1.314) | 1.237 (1.163–1.344) |
| proof | — | 11.860 (8.510–16.426) | 12.000 (8.675–16.741) |
| cache_pack | 0.234 (0.163–0.275) | — | — |
| edit_check | — | 0.072 (0.056–0.192) | 0.068 (0.055–0.117) |
| edit_debug | — | 0.812 (0.597–0.882) | 0.762 (0.586–0.918) |
| edit_release | — | 1.083 (0.893–1.303) | 1.071 (0.822–1.346) |
| edit_observed_debug | — | 0.006 (0.005–0.007) | 0.006 (0.005–0.007) |
| edit_observed_release | — | 0.005 (0.004–0.006) | 0.005 (0.004–0.006) |
| cache_restore | 0.277 (0.183–0.316) | — | — |

### Delivery and queue times

All times below are UTC on December 28, 2026. The commit timestamp
12:38:33 precedes the workflow creation at 12:38:36. The service did
not report an exact push timestamp. The last result arrived at 12:43:58,
325 seconds from commit and 322 seconds from workflow creation. GitHub
returned 0 ms billable Ubuntu time. Monetary and infrastructure costs
remain unknown.

| Worker | Queue seconds from job creation | Elapsed seconds | Commit to result seconds |
|---:|---:|---:|---:|
| 1 | 2 | 279 | 285 |
| 2 | 3 | 299 | 306 |
| 3 | 3 | 274 | 281 |
| 4 | 2 | 260 | 266 |
| 5 | 3 | 318 | 325 |
| Median (range) | 3 (2–3) | 279 (260–318) | 285 (266–325) |

Earlier attempts [B](evidence/B/) and [B2](evidence/B2/) failed in different parts of the cold test
sequence. They contain no measured warm samples. See [the development
record](progress.md) for links and diagnosis.
