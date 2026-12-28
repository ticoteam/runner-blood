# Development review

The [reference inventory](evidence/reference-summary.md) counts specific mapped assertions. A passing comparison run cannot certify the remaining partial behaviors. Use the links in [progress](progress.md) for earlier failures and successful checks. No live services, credentials, installations, production upgrades or releases are part of this experiment.

See [the candidate results](candidate.md) for the exact revision, failed and skipped work, platform checks and measured limits.

## What the candidate must exercise

* The normal runner accepts loopback claims and launches independent fake provider processes. The [ten recording comparisons](peer.md) test the peer boundary. They do not start a managed process for each recording. The separate managed suites cover claims, interruption, pressure, failed uploads, refusal, saved sessions and restart.
* [SQLite interchange](storage.md) uses temporary databases. The test removes the partial expression index, inserts interleaved terminal and unfinished rows, then requires recreation, the query plan, insertion order, Python expression metadata and writes in both directions. The storage fixture reopens after a clean exit. Separate managed tests kill the runner during delivery. Linux and macOS check WAL handling. No existing installation is opened.
* [Git recovery](worktrees.md#interrupted-creation-and-publication) uses temporary Git objects and real operations. Active edits, unpublished tips and ignored notes require explicit checks. A local bare repository can test publication refusal. It cannot prove survival of actual disk loss. Successful handoffs park local data, and a new machine does not automatically select the WIP branch.
* [Measured paths](overlap.md#managed-pi-under-upload-pressure) cover three workloads. The frozen 2,000-delta pacing test uses ready rows. Managed Pi exercises 200 deltas under combined delay and acknowledgement loss, plus a separate 2,000-delta schedule with real pipe reads, parsing and text gathering. None measures vendor response times.
* [EveryState checks](../verification/check.py) require seven Codex host and three update drain traces plus broken controls. Trace agreement is limited to observed decisions and fields. It does not prove general freedom from process races.

## Largest remaining limits

| Area | Intentionally simulated | Logic or evidence still missing |
| --- | --- | --- |
| Process ownership | Fake CLIs and anonymous markers | Stateful cleanup can still block. [Cold recovery](providers.md#recovery-across-a-cold-handoff) protects frozen replies. A crash before persistence and unread or incomplete peer frames can still lose text. |
| Provider state | Synthetic plan homes, fake sign-in and fixed usage answers | Durable binding migration from older remote-only Antigravity identities, complete login-switch invalidation and full fallback refusal history remain partial. |
| Storage | Loopback hub and disposable bare destinations | Concurrent external mutation during final cleanup, automatic WIP recovery on a fresh disk and every upgrade shape are unproved. |
| Optional services | Browser scene fixtures, one synthetic team tool, simulated updates and container placement | Real rendering and browser tabs, concurrent model calls on one turn, general tool dispatch, full platform integration and installer behavior are absent. |
| Measurement | Fixed deterministic workload and local network | The [five cold and restored pairs](checkpoint-ci.md) used an earlier suite. Later repeated verification does not replace a timed matched CI series. The managed Pi driver times tool and final messages but excludes the closing status. Preserve all earlier freezes as baselines and record timeouts and skipped cases. |

## Verification procedure

New verification launches are on hold pending an authorized Tico Cloud runner configuration. The description below records how the existing results were produced. No fallback runner is authorized during the hold.

For the recorded trusted pushes on the assigned branch, a change to `ci/review.txt` and `[review]` in the commit subject selected the repeat jobs. The standard verification workflow ran twice for each of `blood build --dev` and `blood build --release` on independent Ubuntu x64 workers. Every functional driver and the model checks receive the corresponding binary. The native `blood test` command uses its own standard test profile in all jobs. The inventory and timing artifacts have separate names per trial. The platform workflow runs its optimized subset twice on each of Ubuntu x64, Ubuntu ARM and macOS ARM. The separate checkout jobs repeat the instrumented Git failures. The managed pressure workflow pairs healthy and delayed trials. Only the trusted repository, branch and actor can run these jobs.

Record the exact commit and preserve all job outcomes. A failed or skipped required job prevents promotion. Do not combine green jobs from different commits or use debug results as evidence for optimized behavior. No tag, distribution binary or installation is produced.
