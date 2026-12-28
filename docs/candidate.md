# Blood comparison candidate

The immutable source and tests are [9a22e1b682dc30d84427ce1ac7a9def5b4e9cb21](https://github.com/ticoteam/runner-blood/tree/9a22e1b682dc30d84427ce1ac7a9def5b4e9cb21). The [reference](https://github.com/ticoteam/tico/tree/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs) stays read-only. All observations use temporary synthetic data, fake processes and loopback peers. The candidate is for development comparisons only. There is no installation, distribution binary or release.

## Verification

**Promotion blocked.** [Development trial 2](https://github.com/ticoteam/runner-blood/actions/runs/52380402548/job/162019154037) failed the EveryState step. The raw file server returned HTTP 503 after retries for `CodexReleaseHost.cfg`. That job executed zero model schedules or broken controls. The other three jobs each passed ten schedules and seven negative controls. A local follow-up reads the six hash-checked input blobs from the already fetched pinned repository. It has not been run. Keep the revision separate from all later changes, including task push reporting. The earlier [05318ae repeatability check](https://github.com/ticoteam/runner-blood/actions/runs/52376186516) passed both trials of both profiles. It predates durable handling of late output across a cold provider handoff.

Across four workflows, 17 of 18 jobs passed. [Job outcomes](evidence/review-jobs.csv) include the earlier repeatability run. The queue column measures job creation to start, and elapsed seconds measure start to completion. [Phase results](evidence/candidate-phases.csv) preserve the failed model fetch alongside timed build, startup, idle and test commands. The [inventory](evidence/reference-summary.md) comes from the successful first development trial. It maps 690 reference tests directly and leaves 871 partial, including 33 ignored declarations. It cannot certify all trials.

| [Full verification](https://github.com/ticoteam/runner-blood/actions/runs/52380402548) | Build s | Native tests passed | SQLite | Schedules / negative controls passed | Job s | Result |
| --- | ---: | ---: | --- | ---: | ---: | --- |
| Development 1 | 15.35 | 390 | Passed | 10 / 7 | 1,612 | Passed |
| Development 2 | 9.18 | 390 | Passed | 0 / 0 | 1,601 | Model download failed |
| Optimized 1 | 41.50 | 390 | Passed | 10 / 7 | 1,650 | Passed |
| Optimized 2 | 40.23 | 390 | Passed | 10 / 7 | 1,642 | Passed |

The full jobs skipped no steps. Blood 0.0.25 built the executable with `--dev` or `--release`. Each job ran `blood test` in the normal test profile. Only the functional and trace drivers used the selected executable. [The focused jobs](https://github.com/ticoteam/runner-blood/actions/runs/52380402568) passed both interrupted checkout repetitions, the optimized Codex handoff and the managed protocol suite. The runner allocation and billing policies are separate from these timings. Actual billed seconds and charges are unknown.

### SQLite and platform checks

All [six optimized platform jobs](https://github.com/ticoteam/runner-blood/actions/runs/52380402572) passed the temporary [SQLite interchange](storage.md) and managed recovery tests. Python opened the WAL databases after clean shutdown with SQLite 3.45.1 on Linux and 3.43.2 and 3.55.0 on macOS. These are the reader versions. The runner links system SQLite. The fixture checked a pre-existing partial expression index on `attempts(1)`, writes from both implementations, index recreation, the query plan and unfinished-row ordering. A separate managed test held a write lock for 13.25–13.46 seconds. Each platform job observed two lease renewals during the long lock and exactly one delivered text row. These tests cover synthetic database shapes. No installed state was opened.

The [first](https://github.com/ticoteam/runner-blood/actions/runs/52380402572/job/162019153814) and [second](https://github.com/ticoteam/runner-blood/actions/runs/52380402572/job/162019154022) macOS jobs each exercised the rewrite queue four times, including three dedicated repeats. All eight runs produced 451 frames in 2.491–3.045 seconds. The four Linux jobs each ran the normal case once and skipped the extra macOS step.

## Managed measurements

[The measurement jobs](https://github.com/ticoteam/runner-blood/actions/runs/52380402542) built the optimized 5,976,848-byte binary and ran five real-time trials per load. Each fake Pi process produced 2,000 text deltas at 10 ms intervals, four tool pairs and a final message. All 205 turns had exact reconstructed text, ordered tool boundaries, SQLite rows matching hub receipts, full acknowledgement and one completion. See [trial data](evidence/candidate-schedule.csv) and [method](overlap.md#managed-2000-delta-schedule). These results include child scheduling and parsing. The frozen pacing series bypasses both.

| Turns | Uploads per turn | First text p95 ms | Tool and final p95 ms | Range of tool and final p95 ms | Deltas/s | Ready ms | Runner high water KiB | CPU seconds runner / children / driver |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 360 | 2.71 | 6.70 | 2.71–7.78 | 99.54 | 46.75 | 20,452 | 0.47 / 0.10 / 0.40 |
| 10 | 46 | 8.93 | 22.56 | 3.43–264.54 | 991.80 | 141.37 | 23,532 | 0.84 / 0.75 / 0.38 |
| 30 | 26.57 | 3.08 | 4.73 | 4.33–4.83 | 2,955.80 | 467.92 | 30,912 | 2.80 / 3.41 / 0.96 |

Entries other than the range are medians of the five trial statistics. Each load had a different worker. Latency runs from peer emission to parsed hub ingress. In [10-turn trial 2](https://github.com/ticoteam/runner-blood/actions/runs/52380402542/job/162019153745), all 80 tool observations were below 7 ms. The ten final messages arrived 228.92–292.05 ms after emission and nearly together despite the 7 ms launch stagger. The largest gap in requests ended at 15.835 s, well before those finals. The cause is unresolved. Trial 1 also saw a 101.35 ms tool observation. These data cannot establish a smooth scaling curve or a latency bound.

### Lost tool receipts

[Six additional trials](evidence/candidate-retries.csv) used the [separate retry protocol](../tests/tool_retry.py). All 41 first pairs issued back to back shared an upload. None shared one when the peer withheld the end until the hub closed the socket. All 82 lost uploads retried with identical keys and bytes. At 30 turns the gated first start reached the hub at p95 26.88 ms, the corresponding end at 1,031.57 ms and the replay at 1,016.50 ms after the original request. The end waited behind an immutable unacknowledged prefix. Later tool p95 was 27.15 ms. This does not establish that back-to-back frames must always share an upload.

### Synchronous cleanup

[One trial at each stop count](https://github.com/ticoteam/runner-blood/actions/runs/52380402542/job/162019153846) named parked Codex attempts while four Pi streams were released. Seven groups' locks were all free by 5.52 ms after the heartbeat handler began its reply. The longest probe interval was 1.64 ms. The maximum first Pi delivery was 10.69 ms versus 5.32 ms with zero stops. Lock checks measure an upper bound on release. They cannot prove the exact exit or reap instant. Synchronous waits still have no measured worst-case bound.

## Interpretation

See the [audit](review.md), [development history](progress.md), [SQLite evidence](storage.md) and [comparison methodology](../COMPARISON.md). The earlier [five cold and restored build pairs](checkpoint-ci.md) used a smaller suite. Repeating functional verification provides no new matched cold and warm series. The external effects of vendor accounts, browsers and updates are simulated. The runner still lacks some behavior inside the simulation, including push counts in this frozen version, automatic WIP recovery from a fresh disk and concurrent model requests within a turn. The [inventory](evidence/reference-summary.md) records assertion-level coverage separately.
