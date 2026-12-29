# Neon parity checks on Blood 0.0.25

These development fixtures target selected behavior from [the pinned runner](https://github.com/ticoteam/tico/tree/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs). Each test uses synthetic input. Git peers are temporary directories, service events are simulated and managed provider processes use a loopback hub. The tables describe what the drivers check. They do not establish complete reference coverage.

## Round 1

[Round 1 results and limitations](../tools-results.md#specialist-integration) cover the first three drivers. The changes were merged from bbed7a1 through 736635d.

| Driver | Code exercised | Boundary |
| --- | --- | --- |
| [Provider state](../../tests/provider_state_parity.py) | [Local and remote identity](../../src/providers/acp_identity.blood), [session migration](../../src/storage/sessions.blood), [refusal history](../../src/catalog/refusal_history.blood) | Managed ACP migration plus separate accounts and catalog operations |
| [Tool dispatch](../../tests/tool_dispatch.py) | [Tool calls](../../src/services/tool_dispatch.blood) and [stdio replies](../../src/services/team_tool.blood) | Fake peer with synthetic discovery, writes and structured errors |
| [Merge recovery](../../tests/merge_tree_recovery.py) | [Untouched conflicts](../../src/worktrees/merge_recovery.blood) and [managed removal](../../src/worktree_actions.blood) | Opt-in recovery with real Git on disposable data |

## Round 2

The second set, 264859b through 515fb8a, joined the [tested SQLite and HTTP changes](../tools-results.md#round-2-on-blood-0025). The [verification workflow](../../.github/workflows/verify.yml) reports each driver separately to the [evidence inventory](../../tests/storage_inventory.py). The [handoff job](../../.github/workflows/heartbeat.yml) and [platform checks](../../.github/workflows/platform.yml) exercise the same drivers with optimized binaries.

| Driver | Scope | Remaining limits |
| --- | --- | --- |
| [Service teardown](../../tests/services_teardown.py) | Models leased relay cancellation, stream capacity, browser form policy, profile cleanup and proxy revocation. The watcher runs a fixed local fixture and checks log scrubbing and marker removal. | Browser helpers and network streams are represented by state and counters. The synthetic token check inspects claim shape only. |
| [WIP and cleanup](../../tests/wip_cleanup_parity.py) | Exercises [two worktree commands](../../src/worktrees/wip_recovery.blood). A divergent snapshot gets a create-only local ref. The test checks both peer tips and repeats the operation. It also changes files, the index, HEAD, a lock and a link between two inspections. | These are standalone commands. The second inspection compares snapshots and never deletes the checkout. This leaves a gap between inspection and any subsequent managed cleanup. |
| [Flight and manifests](../../tests/cli_manifest_parity.py) | Checks several encodings of one synthetic value, Git record fields, two supplied merge-abort records and version constraints. | Supplied records test recording and summary behavior. They do not show that automatic merge recovery emits those records. No package is installed. |

Related pinned cases include the [browser site contract](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/browser/fill.rs#L416), [WIP restoration](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/gittests.rs#L4989) and [encoded forms](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/redact.rs#L1547). The tests above cover parts of those contracts.

## Integration findings

The [first build at ff51283](https://github.com/ticoteam/runner-blood/actions/runs/52435847641/job/162206614600) rejected a move into a borrowed string parameter. The redaction helper now takes ownership of each generated form.

At b1da67a the service and manifest drivers passed, but both the [optimized](https://github.com/ticoteam/runner-blood/actions/runs/52435970533/job/162207025536) and [debug](https://github.com/ticoteam/runner-blood/actions/runs/52435970545/job/162207026520) checks refused the cleanup snapshot after committing `.gitignore`. Git leaves `COMMIT_EDITMSG` in the linked worktree administration directory. Inspection had used the strict reclaim policy and classified any unexpected entry as a lock.

The [inspection policy](../../src/worktrees/reclaim.blood) at 24fc4d6 admits a regular, singly linked commit message during fingerprinting only. The proof stores a digest. A changed draft invalidates the proof, an unknown file needs review and a lock blocks inspection. Parked checkout reclamation and interrupted checkout rollback retain their original allowlists.

The [optimized handoff job](https://github.com/ticoteam/runner-blood/actions/runs/52436863952/job/162210000176) at [24fc4d6](https://github.com/ticoteam/runner-blood/commit/24fc4d6d0ede3e34b3b03e50db7d218fdaed8926) ran the service, WIP and flight drivers in 1.11 s, 0.54 s and 0.07 s respectively. These are single driver wall times including setup. All three passed again in [debug](https://github.com/ticoteam/runner-blood/actions/runs/52436863881/job/162209999504) and on [Ubuntu x64, Ubuntu ARM and macOS ARM](https://github.com/ticoteam/runner-blood/actions/runs/52436863856). Each platform also passed the temporary SQLite expression-index migration, clean WAL reopen and session fault cases.
