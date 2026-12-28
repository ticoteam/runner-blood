# Development record

UTC on 2026-12-28. The goal clock started at 11:13:52. Reference
`ticoteam/tico@c4cf6bd11319fd042c6d2156ad8bdc991ba35327` is read-only.
Three GPT-6.3 Astra High agents joined for provider protocols, durability
and lifecycle respectively. Verification and integration are centralized.

The user changed the worker policy during setup. The [original capacity
request](https://github.com/ticoteam/runner-blood/actions/runs/52283043371)
was queued with no worker when superseded. [GitHub-hosted capacity
check](https://github.com/ticoteam/runner-blood/actions/runs/52283681575)
succeeded on ubuntu-24.04 x64, 4 CPUs, 16,367,496 kB, 85 GB free, AVX2.
All subsequent work uses standard GitHub-hosted runners. No local builds.

The runner uses Blood 0.0.25 and system SQLite via a narrow C binding.
The reference partial index on a constant expression must survive writes
and reopen. Do not infer compatibility from database creation alone.
The schema contract and workload are adapted from Apache-2.0 Tico.
LICENSE and NOTICE preserve the upstream terms and attribution, including
the MIT notice for the T3-derived reference rules. No upstream runner
code is linked into this binary.

All unreported outcomes and usage breakdowns remain unknown. Full parity,
timing and resource measurements are pending. The baseline is not frozen.

## 11:19 UTC · First native build

[First attempt](https://github.com/ticoteam/runner-blood/actions/runs/52283918030)
failed because I assumed a Stdio.println method. The diagnostic named write_out and
warned it adds no newline. I added an explicit newline and propagated write failures.
[Retry](https://github.com/ticoteam/runner-blood/actions/runs/52283996568)
built the debug executable at 11:19:30 and passed 2 wire tests by 11:19:34.
The turnaround was about a minute, including edits and queue time. Compiler
bootstrap took 7 seconds by workflow timestamps. These are development timings.

## 11:22 UTC · Integration decisions

The storage agent identified an expression-index write limitation in bsqlite.
We chose system SQLite and a C slice binding to retain the original partial
index and WAL compatibility. Tests now cover a Python-created index and
cross-process recovery. The lifecycle agent supplied independent state machines
and an EveryState harness verifying the pinned model blobs. The provider agent
is separating protocol state from child I/O. I added POSIX pipe and libcurl
bindings for isolated child process groups and loopback requests. C adapter
costs belong in end-to-end measurements. Current HTTP calls are synchronous,
so delayed responses can hold up concurrent leases. Address this before
claiming liveness. No baseline freeze or full parity yet.

The goal meter read 333,261 tokens at 312 seconds. Per-agent accounting,
cache split, exact cost and cumulative model time remain unknown at this point.
The coordinator is measuring the original Rust baseline separately.

## 11:29 UTC · First combined check

String slicing required an explicit clone to own the result. An initial
[ownership fix](https://github.com/ticoteam/runner-blood/actions/runs/52284766292)
was incomplete. Blood rejected to_owned on a str and later reported an escaping
view. I also had to replace a file-private method with a function, including
[a missed chained call](https://github.com/ticoteam/runner-blood/actions/runs/52285185902).
The supervisor independently identified that call. One signed duration
conversion followed. This cost roughly five elapsed minutes during integration,
with work on other features continuing in parallel.
[Combined check](https://github.com/ticoteam/runner-blood/actions/runs/52285486374)
passed before native compilation found the worker lacked curl/curl.h. Bootstrap
now checks the header and obtains the development library on the worker.
The local hub test kills a process during an unacknowledged POST and checks
the redelivered payload, key, sequence and completion. Its result is pending.

## 11:31 UTC · First working turns

[Hosted run 52285681699](https://github.com/ticoteam/runner-blood/actions/runs/52285681699)
on 4b0d897 passed all 36 native tests at 11:30:38 and all integration steps.
The first three fake Pi turns were confirmed at 11:30:57. Tests included
SIGKILL after hub acceptance, concurrent starts, a refused lease renewal,
steer, stop, a crashed CLI and a 1,200-delta UTF-8 stream with a lost response.
The SQLite test verified the constant partial expression index via index_xinfo,
a complete 14-table WAL file, legacy session data, 150 events across restart,
acknowledgement monotonicity, retention and integrity_check.

Eight synthetic replays exercised all four provider protocols. EveryState
accepted all seven host and three drain schedules. Six broken invariants failed
as expected. The broken decide-race trace diverged at line six. The broken
host variant still satisfies NeverParkWhileTurnStillRunning. Verification
covers the state projected by the trace drivers. Process reuse, other live
child protocols and richer hub interactions need separate evidence.

The goal counter reached 813,957 tokens around 11:31 UTC. Per-agent splits
are unavailable. The initial crew started near 11:14 UTC. Provider helpers
delivered protocol sessions, storage delivered database operations and a
scheduler benchmark, and lifecycle delivered transition tests and synthetic
Git worktrees. I integrated the process boundary, hub, scheduler and CI.

## 11:46 UTC · Provider continuity and a worktree regression

[065d271](https://github.com/ticoteam/runner-blood/actions/runs/52286718812)
passed 41 Blood tests and 17 replay scenarios. All four synthetic CLI peers now
exercise process interaction, a second turn and restart. A blocked upload
no longer delays a second turn after changing the host adapter to curl multi.
The job archive helper was initially missing in an integration commit while
another agent was editing it. A subsequent compile caught JSON iteration and
string array typing errors. Indexed access and a typed vector fixed those.
[3ad3342](https://github.com/ticoteam/runner-blood/actions/runs/52287245042)
passed the additional fallback and optional service simulations.

The SSE cursor parser needed an explicit Option for two parse failure variants.
[f9e3d35](https://github.com/ticoteam/runner-blood/actions/runs/52287752824)
passed 48 native tests and the reconnect and wakeup scenario, but the
worktree sync failed before adding a checkout. Mirror and repository note
changes are under investigation. Independent steps run after test failures
so provider, storage and lifecycle results remain visible. Session selection
also needed root audience and task privacy in its key. The provider agent
added native goal revisions, and the storage agent added multi-owner vetoes
for task folder cleanup. Hosted verification is pending for these changes.

The aggregate goal meter read 1,386,379 tokens at 11:45 UTC. This is a
cumulative counter. Its cache split, billing and individual attribution
are unknown. Elapsed time between the first turn and this entry is about
15 minutes. Agent work overlaps CI, so attributable blocked time is unknown.
