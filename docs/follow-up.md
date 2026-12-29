# Development after the comparison freeze

Use [4c2e391 for the managed comparison](review-results.md#comparison-decision). The work here follows [9464847](review-results.md#separate-publication-follow-up). It changes Antigravity recovery and Git checkout handling. Neither change was in the timed Pi tests or the five C5 pairs. The verification jobs below use disposable fixtures and fake peers. Their elapsed times include test setup, waits and negative cases.

## What the new tests establish

### A broken Antigravity conversation can keep its local thread

[268e9e2](https://github.com/ticoteam/runner-blood/tree/268e9e204195a4cec9c7dfb4f61afd09c09df2f0) keeps the runner UUID when a confirmed transcript breaks. The provider gets a new conversation and a filtered history. The old pairing can be removed only while it still matches. The replacement becomes durable when the peer does work or succeeds, independently of acceptance of the completion by the hub.

The [optimized process and pairing tests](https://github.com/ticoteam/runner-blood/actions/runs/52401860430/job/162092057811) include SQLite failures induced with temporary triggers. Rollback must keep the old pairing or the outstanding history requirement consistent. These tests exercise one database and simulated peers. They leave migration from older remote-only records open. [Provider details](providers.md) describe the separate limits on late text during takeover.

### A busy child can outlive an idle prompt deadline

The [watchdog tests](providers.md#antigravity-prompt-inactivity) distinguish progress on the right conversation from metadata, a failed launch and work still in flight. Native tests use a logical clock at the normal 15-minute interval. A disposable binary shortens the interval to three seconds for managed process tests. No managed trial waited 15 minutes.

[The first managed job](https://github.com/ticoteam/runner-blood/actions/runs/52402576533/job/162094502717) passed two cases. The fake peer supplied one argument twice in the third case and stopped. Four cases did not run. [2b6e362](https://github.com/ticoteam/runner-blood/actions/runs/52403255980/job/162096809756) corrected the peer and passed all seven. [The subsequent job](https://github.com/ticoteam/runner-blood/actions/runs/52403664603/job/162098199079) observed silence, metadata and launch failure at 3.009–3.010 seconds. The active child and tool both completed after 4.508 seconds.

### Reopening a task can preserve a later draft folder

[The restore test](../tests/reopen_folder.py) puts a plain directory at a retired checkout's path. Reopening must recover the unpublished tip and preserve the entire directory, including nested output and binary logs. The test compares bytes and directory identity after a repeated restore and after cleanup. A preoccupied archive slot forces another name. Eight refusal controls cover blocked and redirected archives, a file, a symlink, stale proof, a lock, a competing repository and a broken Git pointer.

[The implementation](worktrees.md#late-drafts-when-reopening-a-task) requires verified local retirement. It leaves a broken Git pointer in place even where the pin would move the directory. A crash between the exclusive rename and recording its location can still leave an unreported archive. The platform jobs run the general worktree suite. Only the Linux x64 development and optimized handoff jobs run the new restore driver.

## Platform scope

[The f4ff3fc platform jobs](https://github.com/ticoteam/runner-blood/actions/runs/52403664664) ran one optimized subset each on Linux x64, Linux ARM and macOS ARM. All three passed the temporary [expression index and interchange checks](../tests/storage.py), clean-close WAL reads, provider process checks and lease contention. The Linux jobs skipped the extra macOS queue repetitions. The table shows the long lock in each job. The three counts compare delta occurrences in the POST, the loopback hub and SQLite.

| Job | Writer lock, seconds | Renewals while locked | Seconds from unlock to delivery | Delta counts |
| --- | ---: | ---: | ---: | --- |
| [Linux x64](https://github.com/ticoteam/runner-blood/actions/runs/52403664664/job/162098199699) | 13.252 | 2 | 0.096 | 1 / 1 / 1 |
| [Linux ARM](https://github.com/ticoteam/runner-blood/actions/runs/52403664664/job/162098199549) | 13.252 | 2 | 0.006 | 1 / 1 / 1 |
| [macOS ARM](https://github.com/ticoteam/runner-blood/actions/runs/52403664664/job/162098199235) | 13.395 | 2 | 0.034 | 1 / 1 / 1 |

These are single observations. The lock exercise has a different purpose from [measuring the throughput of 30 active streams](review-results.md#follow-up-measurements).

## Verification ledger

Each row has one full debug run. Each passed ten EveryState trace comparisons and rejected seven broken controls, six with exit 12 and one with exit 20. Native tests run in Blood's test profile. They reported no skips, refusals or failures. Focused jobs include an optimized handoff subset. None of these revisions repeated the complete optimized verification matrix.

| Revision | Full debug job | Native tests passed | Metered commands | Focused jobs passed | Platform jobs passed |
| --- | ---: | ---: | ---: | ---: | ---: |
| [268e9e2](https://github.com/ticoteam/runner-blood/tree/268e9e204195a4cec9c7dfb4f61afd09c09df2f0) | [1769 s](https://github.com/ticoteam/runner-blood/actions/runs/52401860657) | 394 | 110 | [3/3](https://github.com/ticoteam/runner-blood/actions/runs/52401860430) | [3/3](https://github.com/ticoteam/runner-blood/actions/runs/52401860447) |
| [5f93681](https://github.com/ticoteam/runner-blood/tree/5f9368137a6ecc4c7e85d541fa990f0c8ed75a1b) | [1640 s](https://github.com/ticoteam/runner-blood/actions/runs/52402576752) | 397 | 110 | [2/3](https://github.com/ticoteam/runner-blood/actions/runs/52402576533) | [3/3](https://github.com/ticoteam/runner-blood/actions/runs/52402576535) |
| [2b6e362](https://github.com/ticoteam/runner-blood/tree/2b6e36225959763e5a1bcc35b1883e89df35b48a) | [1676 s](https://github.com/ticoteam/runner-blood/actions/runs/52403255978) | 397 | 110 | [3/3](https://github.com/ticoteam/runner-blood/actions/runs/52403255980) | No run |
| [f4ff3fc](https://github.com/ticoteam/runner-blood/tree/f4ff3fcb6f55698f0c2298a35b435a1962bf0ce0) | [1646 s](https://github.com/ticoteam/runner-blood/actions/runs/52403664679) | 397 | 111 | [3/3](https://github.com/ticoteam/runner-blood/actions/runs/52403664603) | [3/3](https://github.com/ticoteam/runner-blood/actions/runs/52403664664) |

[All 25 jobs](evidence/follow-up-jobs.csv) used 16,079 aggregate job seconds, including the failed watchdog job. The jobs overlapped. The ledger gives creation, start and completion times. The six skipped workflow steps were macOS-only repeats on Linux. Actual billed time and price are unknown. [All 441 metered commands](evidence/follow-up-phases.csv) from the four full debug jobs have elapsed time, CPU and peak memory by phase. The new restore driver took [2.57 seconds in debug](https://github.com/ticoteam/runner-blood/actions/runs/52403664679/job/162098199684) and [2.80 seconds optimized](https://github.com/ticoteam/runner-blood/actions/runs/52403664603/job/162098199670). These single executions on different workers cannot establish an optimization effect.

The [f4ff3fc inventory](evidence/reference-summary.md) maps **697** pinned tests directly and **864** partially, including 33 ignored declarations. The [comparison ledger](review-results.md#comparison-decision) retains the earlier 690 and 871. Coverage describes mapped assertions. Full parity remains open, including [these end-to-end gaps](review.md#largest-remaining-limits).
