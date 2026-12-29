# Managed recovery review

The [comparison source at 6ed94e8](https://github.com/ticoteam/runner-blood/tree/6ed94e857395ac283ddbc70036d6baff3286d8ac) and the [interrupted recovery follow-up at 4c2e391](https://github.com/ticoteam/runner-blood/tree/4c2e391835399b202e399f77e825210274062d54) have separate results. The [earlier failed candidate](candidate.md) remains available with all measured outliers. The runner is a development experiment. All peers, credentials, histories and database contents are synthetic.

## Comparison decision

Use **[4c2e391835399b202e399f77e825210274062d54](https://github.com/ticoteam/runner-blood/tree/4c2e391835399b202e399f77e825210274062d54)** for the managed comparison. All 18 jobs passed at that single source and test revision. This includes the interrupted incoming checkout repair. Both the comparison and [9464847 inventory](https://github.com/ticoteam/runner-blood/blob/e7d2c7f41b51e331f41e6449f2b815d345b5e2ef/docs/evidence/reference-summary.md) map 690 tests directly and leave 871 partial, including 33 ignored declarations. [Subsequent changes](follow-up.md) have their own evidence. A green matrix establishes repeatability on the covered cases. [Outstanding behaviors](review.md#largest-remaining-limits) still preclude a claim of full parity.

### Which result to use

| Question | Evidence | Boundary |
| --- | --- | --- |
| Which runner should take the common workload? | [4c2e391](#follow-up-measurements) | Complete repeat matrix at one SHA. The scheduled Pi results use this repository's traffic and timing rules. |
| What did CI cost in time? | [6ed94e8](recovery-ci.md) | Five compiler-cache pairs. The 8 ms median measured an unchanged check. The 20 unchanged builds ran separately. One optimized functional run failed outside the timing pairs. |
| Did the replacement failure recur? | [641b5fd and the original binaries](#replacement-job-investigation) | Added bounded observation to the test driver. The original failure remains unexplained. |
| What changed in Git publication? | [9464847](#separate-publication-follow-up) | Later implementation with focused optimized checks and one full debug run. It has no measured common-workload result here. |

### Verification and workload runs

| Revision | Full debug / optimized | Optimized platforms | Focused recovery | Managed performance |
| --- | --- | --- | --- | --- |
| 6ed94e8 | [2/2 and 1/2](https://github.com/ticoteam/runner-blood/actions/runs/52388052923) | [6/6](https://github.com/ticoteam/runner-blood/actions/runs/52388053158) | [4/4](https://github.com/ticoteam/runner-blood/actions/runs/52388052902) | [4/4](https://github.com/ticoteam/runner-blood/actions/runs/52388053028) |
| 4c2e391 | [2/2 and 2/2](https://github.com/ticoteam/runner-blood/actions/runs/52389331675) | [6/6](https://github.com/ticoteam/runner-blood/actions/runs/52389331666) | [4/4](https://github.com/ticoteam/runner-blood/actions/runs/52389331735) | [4/4](https://github.com/ticoteam/runner-blood/actions/runs/52389331668) |

All eight full jobs passed 393 native tests each with no skipped or refused tests, ten EveryState trace checks and seven negative controls. Each control failed as expected, six with exit 12 and one with exit 20. The native tests use Blood's test profile. The functional and model drivers use the selected debug or optimized executable. The four full jobs at 4c2e391 took 1,601–1,712 seconds each. The [earlier](evidence/review5-phases.csv) and [later](evidence/review6-phases.csv) phase records retain all 109 measured commands per job. The [job ledger](evidence/recovery-jobs.csv) includes failures and skipped work. The [five matched CI pairs and unchanged-build supplement](recovery-ci.md) use 6ed94e8.

## Replacement job investigation

[Optimized trial 1 at 6ed94e8](https://github.com/ticoteam/runner-blood/actions/runs/52388052923/job/162045249407) failed in [cancel_and_restart](https://github.com/ticoteam/runner-blood/blob/6ed94e857395ac283ddbc70036d6baff3286d8ac/tests/jobs.py#L259). The assertion combined the third start count with the last exit code. Neither value was logged. The later rewrite queue never ran in that job. The [earlier macOS timeout](https://github.com/ticoteam/runner-blood/actions/runs/52371498749) occurred in the queue itself. They are separate failures.

The replacement command may still be running at its first nonblocking poll. That is a possible explanation, not a confirmed cause. All four 4c2e391 jobs passed the original assertion. Their queue tests took 2.313–2.539 seconds. The later [641b5fd driver](https://github.com/ticoteam/runner-blood/blob/641b5fd4fcbfc28b24150e68dab3dfd4b50da0cb/tests/jobs.py#L258) records the first 100 ms poll and allows ten further 50 ms polls. These carry no job listing and cannot start a replacement. This allows exit observation up to roughly 600 ms after launch. It checks the exact third assignment on start and completion, exactly three receipts, the failed state, exit 1 and workspace removal. The 15-second subprocess deadline is unchanged.

[All 50 repetitions](evidence/review5-replacement.csv) passed on the original 6ed94e8 binaries, 25 per profile. The first sleep took 100.067–100.127 ms. None still had a pending job at that observation. This experiment did not reproduce the earlier failure. It cannot establish that the extra polls fixed it.

[Both debug and both optimized verification trials](https://github.com/ticoteam/runner-blood/actions/runs/52393822088) passed at 641b5fd. They used the same product code as 4c2e391 with the revised driver. Each ran 393 native tests, ten model schedules and seven broken controls. None had a pending replacement at first poll, and the queue took 2.321–2.343 seconds. [Per-command measurements](evidence/review7-phases.csv) show 109 measured commands per job. The four jobs took 1,617–1,652 seconds.

[The six 641b5fd platform jobs](https://github.com/ticoteam/runner-blood/actions/runs/52393822034) repeated the revised driver on the 4c2e391 implementation, with exactly three starts and three ends in every job. None showed work pending after the first poll. These jobs passed the same cross-platform SQLite checks. Eight macOS queue runs returned all 451 frames in 2.524–3.158 s.

## What changed

* **Task pushes.** A managed turn now reports its own pushes when it has a host and the latest discovery response enables the field. In [the focused run](https://github.com/ticoteam/runner-blood/actions/runs/52388052902/job/162045249324) a sibling push to main and a fetch of an externally advanced branch counted zero. Duplicate links produced one row with a count of two. A third push and a change to discovery after the first receipt left the original count, key and bytes intact. The live retry made two requests. The crash and restart made three. Each had exactly one accepted reply. File-based reflogs cannot distinguish two writers to the same branch within the same second.
* **Moved tasks.** The old computer recognizes an open task with a destination string in serialized link details. It publishes to a disposable local Git peer before parking. The receiving runner uses the published branch and WIP ancestry to recover both committed and loose bytes in a new workspace. A local tip cannot conceal a missing published head. Divergence, a missing peer, a missing required commit and uncertain checkout ownership require review. See [the exact fixture limits](worktrees.md#receiving-a-moved-task).
* **Interrupted incoming checkout.** The later revision corrects a blocked retry after Git timed out with the imported branch already present. [Trial 1](https://github.com/ticoteam/runner-blood/actions/runs/52389331735/job/162049605545) and [trial 2](https://github.com/ticoteam/runner-blood/actions/runs/52389331735/job/162049605465) both passed managed prepare and restore after an interruption. Only the isolated test build uses a two-second add deadline. The eight clean rollback controls took 2.041–2.063 s. In both edited controls the runner retained the checkout and its locks for review.
* **Model inputs.** The full workflow reads six model blobs from the already fetched bare reference. Each must still match its recorded Git object ID. This removes a second dependency on the raw file server that failed at 9a22e1b.

## Separate publication follow-up

[9464847](https://github.com/ticoteam/runner-blood/tree/9464847880382968c5e848324c7d77702eaf33cb) passed [one full debug run](https://github.com/ticoteam/runner-blood/actions/runs/52395781867/job/162071463216) and [all three focused jobs](https://github.com/ticoteam/runner-blood/actions/runs/52395781828). The optimized job included [13 publication cases](worktrees.md#pre-start-branch-publication). This revision did not run a full optimized repeat matrix. The [three full debug phase records](evidence/initial-history-phases.csv) retain the failed tests at a97d523 and ac60968. At 9464847 all 110 measured commands passed, with 393 native tests, ten model schedules and seven negative controls.

The [job ledger](evidence/recovery-jobs.csv) covers the development series from 72198d5 through 9464847. It lists 94 successful jobs, 29 failed jobs and one skipped job, including the earlier compilation and fixture errors. The 123 executed jobs used 73,198 aggregate job seconds. Jobs ran concurrently. This sum cannot measure wall time, billed time or agent effort.

## Measured comparison source

[The managed Pi study](https://github.com/ticoteam/runner-blood/actions/runs/52388053028) passed all 15 scheduled trials at 6ed94e8. Each child issued 2,000 deltas. [Per-trial figures](evidence/review5-schedule.csv) include timing from the schedule and from the child write. The table gives medians across five trials at each load. The tool and final column combines eight tool observations and one final message per turn. The closing status is excluded. Each load ran on a different worker.

| Turns | Posts per turn | First p95 ms | Tool and final p95 ms | Trial p95 range ms | Deltas/s | Ready ms | Runner peak KiB at settlement | CPU s, runner / children / hub |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | 361 | 2.57 | 5.38 | 3.40–6.97 | 99.54 | 62.46 | 20,384 | 0.43 / 0.09 / 0.33 |
| 10 | 46.8 | 2.88 | 4.17 | 3.15–8.03 | 992.20 | 162.69 | 23,472 | 1.05 / 1.17 / 0.51 |
| 30 | 26.6 | 2.70 | 2.92 | 2.80–3.11 | 2,956.20 | 306.57 | 25,108 | 1.52 / 2.24 / 0.72 |

The optimized executable measured 6,019,984 bytes. The shorter [pressure series](evidence/review5-pressure.csv) used 200 deltas per turn and five alternating pairs at each load. All 30 trials preserved ordering and acknowledgement. At 30 turns the median per-trial tool p95 rose from 14.93 ms to 1,566.18 ms under a 250 ms delay on each event response combined with a single post-commit 503 per attempt. These timings combine both effects. SQLite observations use polling and include the observation delay.

In the [separate lost-reply test](evidence/review5-retries.csv), all 41 immediate first tool pairs shared an upload. None shared one when the peer withheld the end until the hub closed the connection. The 82 unacknowledged requests retried with identical keys and bytes. At 30 turns the gated start reached the hub at p95 18.29 ms. The corresponding end took 1,021.05 ms and the replay arrived 1,012.59 ms after the first request. This demonstrates head-of-line delay behind the unacknowledged prefix. The runner keeps its normal one-second retry.

[Concurrent teardown](https://github.com/ticoteam/runner-blood/actions/runs/52388053028/job/162045249558) observed all seven parked groups' locks free within 7.12 ms of beginning the heartbeat response. The largest probe interval was 1.49 ms. Four concurrent Pi streams delivered first text within 9.80 ms. Lock release gives an upper bound on observable resource retention. It cannot establish the exact time of process exit or a worst-case bound on synchronous cleanup.

## Follow-up measurements

[4c2e391 repeated the workload](https://github.com/ticoteam/runner-blood/actions/runs/52389331668) with a 6,020,944-byte optimized executable. [All 15 scheduled trials](evidence/review6-schedule.csv) and [30 pressure trials](evidence/review6-pressure.csv) passed their ordering, persistence and delivery checks. These are independent hosted measurements. Worker allocation, scheduling and network variance prevent attributing differences to the recovery change.

| Turns | Posts per turn | First p95 ms | Tool and final p95 ms | Trial p95 range ms | Deltas/s | Ready ms | Runner peak KiB at settlement | CPU s, runner / children / hub |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | 361 | 2.89 | 3.42 | 2.61–7.33 | 99.54 | 46.58 | 20,492 | 0.44 / 0.10 / 0.37 |
| 10 | 46.8 | 2.60 | 3.58 | 2.92–3.97 | 992.24 | 126.06 | 23,500 | 0.71 / 0.59 / 0.35 |
| 30 | 26.57 | 3.57 | 4.54 | 4.15–4.94 | 2,955.93 | 501.14 | 30,820 | 3.17 / 4.90 / 1.15 |

With 30 turns the shorter pressure experiment measured tool p95 of 24.92 ms on the healthy hub and 552.31 ms with the delay and lost acknowledgement. [The gated retry experiment](evidence/review6-retries.csv) again replayed all 82 requests exactly. The 30-turn p95 was 30.12 ms for the gated start and 1,036.06 ms for its end. Replaying the earlier event batch took 1,017.36 ms at p95. [All seven parked groups](https://github.com/ticoteam/runner-blood/actions/runs/52389331668/job/162049604463) released their locks within 8.17 ms, with 2.18 ms between the most widely separated probes. First Pi delivery took up to 12.51 ms.

## Limits for the common workload

The common pilot and this repository's [managed schedule](../tests/managed_schedule.py) measure different traffic patterns. A direct comparison needs the same driver, worker class, retry policy, message sizes, arrival schedule and latency endpoints on every implementation.

* **Timing.** The local schedule staggers children by 7 ms, spaces tool frames by 10 ms, includes the final message in the tool sample and serializes event writes and polls. An event holds that writer for 3 ms plus 15 µs per row, a poll for 1.5 ms. The latency clock stops at parsed ingress before the writer lock. This excludes the current request's writer wait and acknowledgement. Pre-write latency includes pipe blocking but omits accumulated child scheduling delay. Both clocks are in the CSV. Startup is measured separately. Throughput ends at last event ingress, before final settlement.
* **Joining and pacing.** First text bypasses the 50 ms gather. Subsequent joinable fragments may combine up to 16 KiB, and tool boundaries flush pending text. Upload counts therefore depend on fragment sizes, concurrent load and control spacing. The isolated pacing driver constructs ready rows and omits process startup, pipe reads and normalization. A simulated 2,000-row run and 2,000 real input deltas can produce different transaction counts.
* **Lost replies.** The separate [retry experiment](../tests/tool_retry.py) starts all peers together, flushes the two tool frames back to back and injects no service delay. The first tool upload is stored and the response connection closes. At 4c2e391 all 41 immediate pairs shared their first request. A low tool p95 can coexist with a one-second retry. The gated case withholds the end until the hub closes its reply direction. It measures delay behind an unacknowledged prefix. Closure does not timestamp the runner detecting the loss. At ten turns even the immediate arm had **420.76 ms** p95 across all tools, with **421.15 ms** for later tools and **8.04 ms** for the first ends. These are single rounds per arm and load. The cause of the later delay is unresolved.
* **Scope.** Fake peers skip model inference, remote authentication and vendor backpressure. Loopback timings exclude WAN latency. The hub and observer share the worker with the runner. CPU is reported by role, and runner high-water RSS excludes children. First-text p95 at one turn is a single observation. Synchronous Git and cleanup can stall other turns. The streaming schedule does not exercise repository publication, stalled child exit, credential rotation or cold session migration. The separate cleanup probe and retry controls give no worst-case bound for these interactions.

## SQLite and platform observations

All six optimized platform jobs passed at [6ed94e8](https://github.com/ticoteam/runner-blood/actions/runs/52388053158) and again at [4c2e391](https://github.com/ticoteam/runner-blood/actions/runs/52389331666). Each matrix ran twice on Linux x64, Linux ARM and macOS ARM. The only skipped steps in these jobs were the extra macOS queue repetitions on the four Linux jobs in each matrix. All 16 macOS queue runs across the two revisions returned 451 frames, taking 2.472–3.215 s. The [per-job table](evidence/recovery-platform.csv) includes reader versions, observed contention, counts and repeats.

* [Storage interchange](../tests/storage.py) opened temporary databases with a partial expression index on `attempts(1)`, checked integrity, then removed the index. After inserting terminal and unfinished rows in interleaved order, the driver required the runner to recreate the partial index, use it in the query plan and return unfinished rows in insertion order. Python verified column ID −2 through `index_xinfo`, changed a phase and checked the runner's next read.
* [Managed receipt recovery](../tests/task_pushes.py) killed a runner after the hub stored its completion but withheld the acknowledgement. A read-only query forced the expression index, observed one pending attempt before recovery and none afterwards, and checked the saved bytes against the original request.
* [Clean-close checks](../tests/closed_wal.py) used the updater's read-only URI on disposable WAL databases. Python's SQLite readers reported 3.45.1 on Linux and 3.43.2 and 3.55.0 on macOS. The runner uses system SQLite. The 12 long writer locks lasted 13.213–13.345 s. Each allowed two lease renewals and yielded exactly one delta in the upload, hub and database. These checks never opened an installed runner's state.
