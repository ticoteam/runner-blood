# Development review

The [reference inventory](evidence/reference-summary.md) counts specific mapped assertions. A passing comparison run cannot certify the remaining partial behaviors. Use the links in [progress](progress.md) for earlier failures and successful checks. No live services, credentials, installations, production upgrades or releases are part of this experiment.

See [managed recovery results](review-results.md) for repeated verification, failures and platform checks, [paired CI](recovery-ci.md) for the five matched timing trials, and [the earlier candidate](candidate.md) for the previous freeze.

## What the candidate must exercise

The [managed merge and tool checks](tools-results.md) track later changes, failed jobs and the separate teardown experiment. Their results are outside the comparison freeze.

* The normal runner accepts loopback claims and launches independent fake provider processes. The [ten recording comparisons](peer.md) test the peer boundary. They do not start a managed process for each recording. The separate managed suites cover claims, interruption, pressure, failed uploads, refusal, saved sessions and restart.
* [SQLite interchange](storage.md) uses temporary databases. The test removes the partial expression index, inserts interleaved terminal and unfinished rows, then requires recreation, the query plan, insertion order, Python expression metadata and writes in both directions. The storage fixture reopens after a clean exit. Separate managed tests kill the runner during delivery. Linux and macOS check WAL handling. No existing installation is opened.
* [Git recovery](worktrees.md#interrupted-creation-and-publication) uses temporary Git objects and real operations. Active edits, unpublished tips and ignored notes require explicit checks. A local bare repository can test publication refusal. It cannot prove survival of actual disk loss. Successful handoffs park local data. The [fresh workspace test](worktrees.md#receiving-a-moved-task) exercises selection from disposable task and WIP refs.
* [Measured paths](overlap.md#managed-pi-under-upload-pressure) cover three workloads. The frozen 2,000-delta pacing test uses ready rows. Managed Pi exercises 200 deltas under combined delay and acknowledgement loss, plus a separate 2,000-delta schedule with real pipe reads, parsing and text gathering. None measures vendor response times.
* [EveryState checks](../verification/check.py) require seven Codex host and three update drain traces plus broken controls. Trace agreement is limited to observed decisions and fields. It does not prove general freedom from process races.

[Real provider commands](real-providers.md) lists the launches, sign-ins and plan readings added for a registered runner. The fixed comparison above does not include them. `tests/real_clis.py` runs whole Claude Code, Codex and Pi turns with the published commands against made-up vendors.

## Largest remaining limits

| Area | Intentionally simulated | Logic or evidence still missing |
| --- | --- | --- |
| Process ownership | Fake CLIs and anonymous markers | A finished turn and a retired parked host now [exit without holding the scheduler](providers.md#stopping-a-provider-without-holding-the-scheduler). A few direct replacements still wait. That change awaits hosted verification. [Cold recovery](providers.md#recovery-across-a-cold-handoff) protects frozen replies. Buffered complete frames are saved before a forced interrupt or shutdown. A hard kill, a partial frame and output past the bounded drain can still lose text. |
| Provider state | Synthetic plan homes, fake sign-in and fixed usage answers | Durable binding migration from older remote-only Antigravity identities, complete login-switch invalidation and full fallback refusal history remain partial. |
| Storage | Loopback hub and disposable bare destinations | Concurrent external mutation during final cleanup, recovery from divergent WIP refs and some upgrade shapes are unproved. |
| Optional services | Browser scene fixtures, one synthetic team tool at the freeze and [limited read-only routes](services.md#read-only-hub-tools-on-a-managed-antigravity-turn) in follow-up work, simulated updates and container placement | Real rendering and browser tabs, concurrent model calls on one turn, general tool dispatch, full platform integration and installer behavior are absent. |
| Measurement | Fixed deterministic workload and local network | The [five cold and restored pairs](recovery-ci.md) used 32 optimized drivers at 6ed94e8. The larger suite and later checkout change have separate verification. The managed Pi driver times tool and final messages but excludes the closing status. Preserve all earlier freezes as baselines and record timeouts and skipped cases. |

## Verification procedure

New verification paused at 20:37 UTC on 2026-12-28. At 21:13 UTC the owner explicitly confirmed the standard GitHub-hosted exception for the three public rewrite repositories, and the trusted branch workflows resumed. Local builds remain prohibited.

For the recorded trusted pushes on the assigned branch, a change to `ci/review.txt` and `[review]` in the commit subject selected the repeat jobs. The standard verification workflow ran twice for each of `blood build --dev` and `blood build --release` on independent Ubuntu x64 workers. Every functional driver and the model checks receive the corresponding binary. The native `blood test` command uses its own standard test profile in all jobs. The inventory and timing artifacts have separate names per trial. The platform workflow runs its optimized subset twice on each of Ubuntu x64, Ubuntu ARM and macOS ARM. The separate checkout jobs repeat the instrumented Git failures. The managed pressure workflow pairs healthy and delayed trials. Only the trusted repository, branch and actor can run these jobs.

Record the exact commit and preserve all job outcomes. A failed or skipped required job prevents promotion. Do not combine green jobs from different commits or use debug results as evidence for optimized behavior. No tag, distribution binary or installation is produced.
