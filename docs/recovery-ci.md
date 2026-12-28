# Five paired builds at the managed recovery checkpoint

[All five timing jobs](https://github.com/ticoteam/runner-blood/actions/runs/52388490355) passed. The [measurement workflow at 8e38a61](https://github.com/ticoteam/runner-blood/blob/8e38a614637ca85241732caad527774170383507/.github/workflows/study.yml) selected [6ed94e8](https://github.com/ticoteam/runner-blood/tree/6ed94e857395ac283ddbc70036d6baff3286d8ac) explicitly. These are the same 32 driver names used at [C4](checkpoint-ci.md), now running the source and tests from the new pin. Each driver used the optimized executable. All ten samples passed 393 native tests, including zero skips and refusals, and the EveryState step. Each sample ran 32 distinct drivers. No driver printed an explicit skip line. The harness cannot detect an unreported internal skip.

The [full review](review-results.md) includes separate tests outside this panel. In particular, a successful timing run cannot cancel a failure in a full job. The separate stream job in this workflow was deliberately skipped. The [managed schedule and pressure workflow](https://github.com/ticoteam/runner-blood/actions/runs/52388053028) used its own workers.

## Elapsed seconds

Each column gives the median and full range over five samples. Each total sums that sample's timed commands before taking the median. [Individual commands](evidence/review5-ci-phases.csv) include CPU seconds and peak RSS. [Per-sample totals](evidence/review5-ci-samples.csv) include version probes, stamps and setup checks.

| Phase | Cold | Restored |
| --- | ---: | ---: |
| Check | 2.276 (2.019–2.675) | 2.064 (1.936–2.631) |
| Debug build | 13.520 (10.508–15.349) | 4.419 (4.167–5.491) |
| Optimized build | 23.187 (22.433–35.495) | 1.313 (1.227–1.766) |
| No-op `blood check` | 0.008 (0.007–0.017) | 0.008 (0.007–0.013) |
| Native tests | 7.198 (6.907–7.947) | 2.165 (2.020–2.901) |
| 32 executable drivers | 529.633 (527.407–569.010) | 530.280 (527.807–572.362) |
| EveryState checks | 10.165 (9.262–16.464) | 9.822 (9.241–16.438) |
| Changed version check | 0.120 (0.116–0.175) | 0.120 (0.113–0.176) |
| Incremental debug build | 1.442 (1.324–1.842) | 1.433 (1.335–1.869) |
| Incremental optimized build | 1.447 (1.343–1.937) | 1.406 (1.334–1.913) |
| Total | 590.279 (584.640–632.621) | 553.076 (549.232–599.908) |

The [original `noop` phase](https://github.com/ticoteam/runner-blood/blob/8e38a614637ca85241732caad527774170383507/ci/measure.py#L89) timed `blood check` on unchanged inputs. The 7 ms minimum and 8 ms median describe a no-op check. Neither figure measures a build.

The optimized executable was 6,019,984 bytes in all ten builds. Restoring the compiler cache saved about 22 seconds on the median initial optimized build. The incremental edit changed the printed version, regenerated the build stamp and checked both resulting executables. The incremental build ranges overlap. The driver panel dominates the end-to-end time.

## Setup and attribution

[Machine and setup data](evidence/review5-ci-machines.csv) identify the exact jobs. Each used standard GitHub-hosted Ubuntu 24.04 x64, four visible cores and about 15.3–15.6 GiB RAM. Three workers reported Intel Xeon 6975P-C, one AMD EPYC 9V74 and one AMD EPYC 7763. The compiler was Blood 0.0.25 with `--dev` and `--release`. Both legs used the same compiler and native libraries on each worker.

| Shared phase | Median seconds | Range |
| --- | ---: | ---: |
| Job creation to start | 3 | 2–3 |
| Compiler bootstrap | 3.150 | 2.708–3.302 |
| Native dependencies | 31.540 | 12.255–35.660 |
| Bare pinned reference fetch | 4.827 | 4.433–5.774 |
| Read and validate six pinned model blobs | 0.053 | 0.051–0.069 |
| EveryState dependency and first invocation | 7.887 | 4.437–8.616 |
| Pack compiler cache | 0.175 | 0.169–0.354 |
| Restore compiler cache | 0.195 | 0.187–0.430 |
| Job start to completion | 1,205 | 1,196–1,293 |

The compiler cache had to be absent or empty at first use. Before the first edit each worker saved a 409,210,880-byte archive. The second leg used fresh source and home directories and restored only that archive. The cold build always ran first. The OS page cache, formal inputs and npm cache were shared within the pair. There was no remote cache transfer. The five jobs consumed 6,167 job seconds in aggregate. Job creation to last completion took 1,296 seconds. Exact push-to-result time, billed seconds and cost are unknown.

## Unchanged builds at the same pin

[Five additional jobs](https://github.com/ticoteam/runner-blood/actions/runs/52393822295) at [641b5fd](https://github.com/ticoteam/runner-blood/tree/641b5fd4fcbfc28b24150e68dab3dfd4b50da0cb) used the original **6ed94e8** source. They did not modify or rerun the five C5 timing pairs. The [supplement](../ci/repeat_build.py) builds both profiles, runs an unchanged check, then repeats both build commands with the same inputs and output paths. Every repeated executable had the same SHA-256 and `--version` as its own initial build. Debug was 11,863,616 bytes and optimized was 6,019,984 bytes.

The table gives median elapsed **milliseconds** and full ranges. Each cell contains five runs. Both repeats have already built the program. The column names describe the compiler cache at the beginning of setup. The second tree has fresh source and HOME and reuses the local compiler cache directly. Check timings appear once per tree, repeated in the two profile rows of the [raw table](evidence/review5-unchanged.csv).

| Unchanged command | Initially empty cache | Reused cache |
| --- | ---: | ---: |
| `blood check` | 13.08 (11.22–80.91) | 11.97 (11.16–13.63) |
| `blood build --dev runner.main -o dev` | 28.93 (24.45–108.13) | 25.27 (25.18–31.36) |
| `blood build --release runner.main -o release` | 20.83 (18.75–24.38) | 20.71 (19.72–24.49) |

The supplement uses the monotonic interval around GNU time and the command. The original C5 timer also included writing the resource record. These short commands include process launch overhead. Byte equality cannot tell whether the compiler rewrote the file. The five jobs ran for 422 seconds in aggregate, including setup and a [separate test of job replacement](review-results.md#replacement-job-investigation). The interval from job creation to the last completion was 100 seconds.
