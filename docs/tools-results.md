# Managed merge and tool checks

## Round 2 on Blood 0.0.25

**All seven jobs passed at [24fc4d6](https://github.com/ticoteam/runner-blood/commit/24fc4d6d0ede3e34b3b03e50db7d218fdaed8926)** with [Opus 80562fd](https://github.com/ticoteam/runner-blood/commit/80562fd43480c57053c5be887e1226e1d9c7ac2a) and [Neon 515fb8a](https://github.com/ticoteam/runner-blood/commit/515fb8a8778d5ec31fb3ff5e2d2a3d9f7e642418) integrated. The [debug job](https://github.com/ticoteam/runner-blood/actions/runs/52436863881/job/162209999504) passed 437 native tests with no skips, the managed regression suite, model checks and evidence inventory. Check, build and native tests took 2.16 s, 15.46 s and 8.51 s. The three new drivers passed in debug, the [optimized handoff job](https://github.com/ticoteam/runner-blood/actions/runs/52436863952) and all three [optimized platform jobs](https://github.com/ticoteam/runner-blood/actions/runs/52436863856). The [driver notes](evidence/round2-parity.md#integration-findings) cover the failed builds and inspections, the fixes and the limits of the two-phase cleanup proof.

Advisory lint exited 1 after 0.43 s with 375 warnings and 116 advice entries. Compared with fe8753c, `silent_catch` increased by two to 334 and `empty_catch_swallow` increased by two to 24. Review [WIP classification](../src/worktrees/wip_recovery.blood#L27) and [recovery ref lookup](../src/worktrees/wip_recovery.blood#L68) first. Those two lookups collapse a Git error into the same empty result as missing history or an absent ref. Recovery still uses a create-only ref and checks the peer tips. These runs did not inject Git read failures at those lookups.

### SQLite and HTTP integration before the Neon merge

All four jobs passed at [fe8753c](https://github.com/ticoteam/runner-blood/commit/fe8753cc42879a198a7f095344c897bc8e50febd). The [full debug run](https://github.com/ticoteam/runner-blood/actions/runs/52431888749/job/162193191287) passed all 426 native tests with no skips. It also passed managed tool dispatch, provider state, both merge drivers, delayed teardown, loopback integration and the model checks. Both post-abort removals succeeded on the first attempt. The [optimized platform jobs](https://github.com/ticoteam/runner-blood/actions/runs/52431888789) passed on Ubuntu x64, Ubuntu ARM and macOS ARM, including the SQLite expression-index upgrade and clean WAL reopen.

* [Statement reuse](../src/storage/statement_tests.blood) added six native tests covering binding cleanup, reuse after failure, repeated PRAGMAs, eviction, read snapshots and variable cell sizes. The cache holds up to 32 statements per connection. PRAGMAs are prepared afresh.
* [Hub transfers](../src/hub_tests.blood) added three native tests covering arena lifetime, handle reuse before submission and failed exchanges. The merge moved the explicit tool methods onto the same pooled transport and retained fresh connections for writes without caller-supplied keys, including bodyless DELETE requests. The managed driver checked the HTTP methods, keys and structured errors against the synthetic hub.
* The debug job measured 2.45 s for checking, 11.86 s for building and 7.80 s for native tests. Advisory lint exited 1 after 0.45 s with the same counts by category as Round 1. The optional [HTTP/1.1 trial](loopback.md) did not run. The results establish neither a connection reuse rate nor a speedup.

## Round 1

**All seven jobs passed at [3250898](https://github.com/ticoteam/runner-blood/commit/3250898cb3841b46e8d09419b68ed7fcd755a5a2).** The [full debug run](https://github.com/ticoteam/runner-blood/actions/runs/52427258916) executed 417 native tests without skips or failures, passed the managed suite and inventory checks, and caught all seven deliberately broken model controls. The [three focused jobs](https://github.com/ticoteam/runner-blood/actions/runs/52427259311) and [three optimized platform jobs](https://github.com/ticoteam/runner-blood/actions/runs/52427259002) also passed. The only nonzero command exit in the debug measurements was advisory lint. This was one full debug trial with optimized subsets.

These follow-ups extend the [development trials](follow-up.md). The comparison remains at [4c2e391](review-results.md#comparison-decision). Pi's first use of a settings directory now includes a server file even when there are no tools. No performance result from the earlier revision measures that extra work.

## What the merge driver requires

| Managed removal | Unrelated edit | Index and branch | Registration and remote |
| --- | --- | --- | --- |
| While the conflicts are untouched | Preserved in place | Index bytes and all conflict stages intact, task branch unchanged | Original checkout still registered, no WIP |
| After the fixture operator aborts | Preserved locally and in the WIP commit | Clean task index, task branch still at the original tip | Retired directory registered instead, peer task and main tips unchanged |

The [fixture](../tests/merge_recovery.py) makes two independent conflicts, a main-only file and an edit to `other`. The second removal must save the task versions of both conflicts and exclude the main-only file. It compares the WIP parent and changed paths, then reads the saved bytes. A second case uses a non-UTF-8 edit. Eight controls require preservation when the index, working bytes, modes, file names or ignored content need care. The table describes the assertions. The job history below records how far each revision got.

**The default path preserves an open merge.** The [pin](worktrees.md#open-merge-preservation-and-recovery) can abort a merge after proving the conflicts are untouched. In the default driver only the fixture operator performs the abort, on disposable data. A separate Git probe observes whether a conflict tree was written. The [automatic recovery driver](../tests/merge_tree_recovery.py) enables a separate opt-in path.

## Where the tools run

[Antigravity](services.md#read-only-hub-tools-on-a-managed-antigravity-turn) starts the runner's stdio child through a fake ACP process. The test exercises identity and read-only routes, an empty marker while parked, a new marker on reuse, and a disabled claim. The initial implementation set the environment flag but still supplied the built-in server to ACP. Inspecting the launch frame alongside the environment exposed the discrepancy.

[Pi](services.md#deferred-pi-tools) reads a deferred server configuration in a private settings directory. The project test uses a fixed fake command and inert addresses. The fake provider models expansion and environment inheritance. Both harnesses talk to a loopback hub. The runs through 47dcf02 cover a small read-only tool set. Later dispatch tests send writes only to the synthetic hub. No vendor clients are involved.

## Job history

[The first check](https://github.com/ticoteam/runner-blood/actions/runs/52409648697/job/162118216973) at bff8c45 exposed a non-iterable JSON buffer and a fallible field lookup in the new dispatcher. All eight jobs failed before the managed tests. They used 225 aggregate job seconds and skipped 249 workflow steps. The correction at eb0b027 indexes the buffer and uses an explicit default for missing fields.

| Revision | Debug verification | Native tests passed | Focused jobs passed | Optimized platform jobs passed |
| --- | --- | ---: | ---: | ---: |
| bff8c45 | [Check failed](https://github.com/ticoteam/runner-blood/actions/runs/52409648697) | Did not run | [0/3](https://github.com/ticoteam/runner-blood/actions/runs/52409648719) and [0/1](https://github.com/ticoteam/runner-blood/actions/runs/52409648682) | [0/3](https://github.com/ticoteam/runner-blood/actions/runs/52409648667) |
| eb0b027 | [Merge failed](https://github.com/ticoteam/runner-blood/actions/runs/52409835309/job/162118847890) | 399 | [2/3](https://github.com/ticoteam/runner-blood/actions/runs/52409835307) | [3/3](https://github.com/ticoteam/runner-blood/actions/runs/52409835314) |
| 4224d6c | [Merge failed](https://github.com/ticoteam/runner-blood/actions/runs/52410990861/job/162122690539) | 400 | [2/3](https://github.com/ticoteam/runner-blood/actions/runs/52410990793) and [1/1](https://github.com/ticoteam/runner-blood/actions/runs/52410990843) | [3/3](https://github.com/ticoteam/runner-blood/actions/runs/52410990761) |

The [23 jobs](evidence/tools-jobs.csv) used 9,063 aggregate job seconds. Overlapping jobs count separately. The ledger includes 292 skipped steps, including dependent checks and platform exclusions. The [225 timed commands](evidence/tools-phases.csv) cover the debug verification jobs only. Both debug jobs that built a runner passed ten EveryState comparisons and caught seven broken controls. Both platform matrices ran the temporary SQLite expression-index and WAL checks on Ubuntu x64, Ubuntu ARM and macOS ARM. The Pi tool step first ran in the latter matrix. Billing and cost are unknown.

The [eb0b027 focused job](https://github.com/ticoteam/runner-blood/actions/runs/52409835307/job/162118847586) and [4224d6c focused job](https://github.com/ticoteam/runner-blood/actions/runs/52410990793/job/162122690781) reached the same point as the debug jobs. Git returned a real conflict tree. Blood preserved the untouched merge and the separate edit. After the operator abort the driver failed its removal assertion. The original assertion combined the report and the directory check and printed neither. The remaining nine scenarios did not run. The inventory at [f4ff3fc](https://github.com/ticoteam/runner-blood/blob/727c57f8ffb8aad85cc43574e03aabb1ec01ff75/docs/evidence/reference-summary.md) remains the last green count for this series.

### A busy handoff after publication

The [repair and integration ledger](evidence/tools-repair-jobs.csv) records 39 jobs across five revisions, including the failed diagnostic and compiler attempts. The [debug command ledger](evidence/tools-repair-phases.csv) contains 343 command measurements. Two full verification jobs have incomplete timing metadata because GitHub rate-limited the timing query. Their conclusions and command measurements were available separately. Empty times are unknown.

At 27b9b65 the [focused job, step 34](https://github.com/ticoteam/runner-blood/actions/runs/52424839807/job/162169633510) and [full debug job, step 54](https://github.com/ticoteam/runner-blood/actions/runs/52424839834/job/162169633918) recorded the same trace. The first removal correctly preserved the untouched merge. After the operator abort, the [fixture](https://github.com/ticoteam/runner-blood/blob/27b9b65a446bebea0b62784a985662c7a011253f/tests/merge_recovery.py#L153-L169) checked that the WIP ref was absent immediately before the second removal. Afterwards the ref existed, the alternate index was gone, and the original directory and checkout proof were still present. There was no retired directory. The assertion stopped before verifying the WIP contents.

**Why the refusal list was empty.** The [action handler](https://github.com/ticoteam/runner-blood/blob/27b9b65a446bebea0b62784a985662c7a011253f/src/worktree_actions.blood#L191-L212) returns `busy` before recording a refusal label for either a Git lock or a pending worktree acknowledgement. The [acknowledgement check](https://github.com/ticoteam/runner-blood/blob/27b9b65a446bebea0b62784a985662c7a011253f/src/worktrees/checkout.blood#L230-L238) precedes [publication](https://github.com/ticoteam/runner-blood/blob/27b9b65a446bebea0b62784a985662c7a011253f/src/worktrees/checkout.blood#L350). The newly created ref therefore points to a Git lock during post-publication checks or parking. Neither trace names a lock file or its owner.

The [managed path](../src/worktree_actions.blood) treats a Git lock as busy. This can happen while validating the peer after a successful push. Git's local receiver can run [automatic maintenance](https://git-scm.com/docs/git-config#Documentation/git-config.txt-receiveautogc) after writing refs. The original log did not identify the lock owner. [47dcf02](https://github.com/ticoteam/runner-blood/tree/47dcf021bc15fa9411071e261b94eca7cd5d241f) disables this work on the fixed local receiver. It leaves the checks on the peer, branch, tree, connectivity, registration and locks intact.

The revised test first checks that a fixture-owned lock blocks publication of the non-UTF-8 edit. Only the fixture releases that lock. If a subsequent removal reports busy after publication, the test must verify the original directory, index, branch, registration and peer tips, plus the WIP parent, exact edit and changed paths. A single retry in a new runner must use that same WIP commit. An unexpected refusal, missing snapshot or second busy reply fails the test.

At 47dcf02 both the [focused run](https://github.com/ticoteam/runner-blood/actions/runs/52426534110/job/162175337820) and [full debug run](https://github.com/ticoteam/runner-blood/actions/runs/52426534385/job/162175338706) passed all ten default preservation cases, the lock refusal and both post-abort removals. At 3250898 the [focused run](https://github.com/ticoteam/runner-blood/actions/runs/52427259311/job/162177731931) and [full debug run](https://github.com/ticoteam/runner-blood/actions/runs/52427258916/job/162177730934) repeated those results. None needed the post-publication retry. The logs do not establish which process held the earlier lock.

## Codex teardown under Pi output

The focused job at 4224d6c also failed the launch sequence check in the first teardown trial. The earlier job passed all three. The original assertion printed no launch IDs, so it cannot establish which process was selected.

The [driver](../tests/cleanup_overlap.py) fills eight keeper slots and asks for the oldest Codex peer again while four Pi processes emit text. An empty claim can defer the next poll for two seconds. The last of 200 Pi writes is scheduled at 1.99 seconds. A finished Pi peer can enter the keeper and displace the oldest Codex group before the survivor borrows it. That eviction is valid outside the test.

At [27b9b65](https://github.com/ticoteam/runner-blood/tree/27b9b65a446bebea0b62784a985662c7a011253f) the test waits at Pi settlement until the hub receives the survivor's completion. The peer still measures and emits all text and tool frames on its original schedule. The driver requires the original launch sequence, thread identity, surviving group locks and exact hub and SQLite delivery. The extra wait changes the end of the trial. Compare first-write and release observations separately from whole-job duration.

[The optimized cleanup job](https://github.com/ticoteam/runner-blood/actions/runs/52424839824/job/162169633798) passed all three trials. The survivor completed 23.75, 25.40 and 30.46 ms after the test published the start signal for zero, one and seven stops respectively. In the seven-stop trial the observer saw the requested locks free after 7.64 ms with a maximum probe gap of 1.38 ms. That observation bounds lock release. It does not prove when the processes were reaped. None of these claims was delayed for two seconds.

The separate [30-turn upload trial](https://github.com/ticoteam/runner-blood/actions/runs/52424839824/job/162169633348) illustrates why this follow-up cannot substitute for repeated common measurements. All 30 immediate pairs shared a first tool request. Their end p95 was 34.96 ms. No gated pair shared it and end p95 was 1,037.78 ms. The driver held each gated end until the hub had dropped the first response. All 30 retries in each case had identical content. Times run from peer write to first hub receipt. Each condition ran once.

The [optimized 47dcf02 rerun](https://github.com/ticoteam/runner-blood/actions/runs/52426534017/job/162175337087) also passed a fourth case that held the claim for at least two seconds and until all four final messages. The three ordinary trials observed the survivor completion after 21.69, 23.44 and 25.51 ms. The fourth case checks ordering only.

The [3250898 focused debug job](https://github.com/ticoteam/runner-blood/actions/runs/52427259311/job/162177731931) passed all four cases. The ordinary trials observed survivor completion after 351.46, 25.24 and 25.57 ms respectively. The slowest result came from the control with zero stops. In that trial the hub saw the first Pi deltas after 3.26–4.91 ms. The log does not isolate the cause of the later completion. With seven stops the observer saw all requested locks free after 5.01 ms with a 2.80 ms maximum probe gap. These are single observations on a different worker and build profile from the optimized trial.

## Specialist integration

The merged sources include [5e371b7](https://github.com/ticoteam/runner-blood/commit/5e371b712be4f3d0522f8b93cd1904f6233e672c) and [736635d](https://github.com/ticoteam/runner-blood/commit/736635d2b483e5bf62acdba797e5b85b9455f839). Login changes retire stale hosts through the same nonblocking retirement path as ordinary evictions. A stopping group retains its thread, checkout and homes until reaped.

The [first check](https://github.com/ticoteam/runner-blood/actions/runs/52427002136/job/162176886928) at db8c5b7 stopped at a raw string terminated by the quoted `#42` task ID. The [next build](https://github.com/ticoteam/runner-blood/actions/runs/52427088122/job/162177175076) at 1c702a8 rejected `is_empty` on the JSON list buffer. The corrected source escapes the string and uses the buffer length. The fixture now uses the existing refusal argument. Recovery refuses a pre-existing scratch directory and checks Git exit codes before comparing index entries.

At 3250898, all three new drivers passed in [debug verification](https://github.com/ticoteam/runner-blood/actions/runs/52427258916/job/162177730934) and the [optimized handoff job](https://github.com/ticoteam/runner-blood/actions/runs/52427259311/job/162177732252). The optimized driver commands took 1.36 s for tools, 1.45 s for provider state and 4.35 s for merges. The last command passed one CLI case, four managed recoveries and thirteen preservation controls. Each timing includes Python setup and teardown on one worker.

| Driver | Evidence and limits |
| --- | --- |
| [Tool dispatch](../tests/tool_dispatch.py) | A leased fake ACP peer discovers tools and routes, checks module gating and coercion, sends synthetic writes, and receives structured conflict details. The fixture supplies its own API document and hub. |
| [Provider state](../tests/provider_state_parity.py) | The managed runner migrates a legacy remote conversation to a local UUID and refuses a broken local pairing. Login changes and refusal history use the accounts and catalog commands. Those two checks do not exercise a live provider switch. |
| [Merge recovery](../tests/merge_tree_recovery.py) | Disposable Git peers exercise opt-in recovery, ordinary and diff3 conflicts, non-UTF-8 unrelated edits and refusal controls. The default fixture still requires operator intervention. |

The [optimized platform checks](https://github.com/ticoteam/runner-blood/actions/runs/52427259002) passed the temporary [SQLite and expression-index fixture](../tests/storage.py) and clean WAL reopen on Ubuntu x64, Ubuntu ARM and macOS ARM. [Acknowledgements](../src/storage/outbox.blood) can use WAL NORMAL and replay from an older receipt after power loss. Event and completion writes use FULL. The fixtures do not simulate hardware power loss.

The [closing drain](../src/drain_output.blood) takes at most sixteen nonblocking 64 KiB reads for admitted non-voice turns. Bytes beyond that cap, a frame still being written and output after the last read are outside this guarantee. Bounded polling, this drain and the changed database flush policy can all affect the managed workload. Earlier latency measurements cannot establish a speedup for the merged runner.

## Toolchain decision

Blood remains at 0.0.25. The [verification workflow](../.github/workflows/verify.yml) meters advisory `blood lint` once on the first debug build without `--fix`. The step has a five-minute limit and cannot block tests. It is outside the frozen timing series.

**Keep lint advisory.** The [3250898 log](https://github.com/ticoteam/runner-blood/actions/runs/52427258916/job/162177730934) shows exit 1 after 0.40 s wall time and 0.64 s CPU. Actions recorded the step as successful because it allows failure. The command produced 371 warnings and 112 advice entries.

| Warning | Count |
| --- | ---: |
| `silent_catch` | 332 |
| `empty_catch_swallow` | 22 |
| `clone_in_loop` | 15 |
| `unwired_export` | 2 |

Review swallowed errors on persistence, cleanup and provider boundaries first. Some catches implement deliberate best-effort cleanup. Check the two exports reached only by tests, `Db.append` and `Db.unreported`, against managed coverage. Once intentional cases are documented, consider blocking new high-impact findings. A zero-warning gate today would block unrelated changes.

**Trial 0.0.26 separately after the repair.** The [release notes](https://github.com/anomalyco/blood/releases/tag/v0.0.26) describe a new minimum pin and cache format, stricter foreign return checks and silent changes to shorthand patterns and fallback typing. The additional checks are useful around the runner's C boundary. No measured performance benefit justifies changing the comparison toolchain. Update the [package pin](../package.blood) and [three archive checksums](../ci/bootstrap.sh) together, start with a fresh store and review the migration preview. Check the [foreign declarations](../src/hub.blood) early, then repeat debug and optimized checks, provider replay and SQLite interchange on all three platforms.
