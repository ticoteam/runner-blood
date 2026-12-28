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

## 11:47–11:57 UTC · Active consumers and admission

[1cf8b1f](https://github.com/ticoteam/runner-blood/actions/runs/52288352811)
passed the new worktree, native goal and session repair scenarios. The first
mirror update now uses a zero object ID and checks the commit type explicitly.
The previous failure could not identify the exact stage. We kept the lock
checks and added sanitized stage diagnostics. [c5caf49](https://github.com/ticoteam/runner-blood/actions/runs/52288828998)
then exposed a collision between a function named scope and Blood's concurrency
syntax. [0b76d19](https://github.com/ticoteam/runner-blood/actions/runs/52288997394)
needed an explicit f64 declaration for a mutable size multiplier. About two
minutes elapsed across these iterations. The edits overlapped scheduler work.

[8ef4d9e](https://github.com/ticoteam/runner-blood/actions/runs/52289156095)
passed voice turns, sandbox probes and bridge tests. The lifecycle agent
connected local Git grants, service isolation, a simulated updater and
burst cutoff. The provider agent added confirmed steer IDs and call-scoped
sessions. I split admission from launch and delayed input acknowledgement
until confirmation. [4f3c6dd](https://github.com/ticoteam/runner-blood/actions/runs/52289586091)
checked capability refusals, lane rollback, ambiguous starts, a lost claim
during SIGTERM and a retry after the first input acknowledgement failed.

The coordinator identified another consumer in runner_support/release_update.py.
The integration test uses its exact read-only URI and SQL at claim, input,
renewal, lease loss, completion, SIGKILL and restart. It saw one live attempt
before settlement, including while the runner was dead before recovery.
All post-settlement observations were zero. The original expression index
survived writes. The durability agent added import and Close state methods.
[a88b923](https://github.com/ticoteam/runner-blood/actions/runs/52289845628)
checked Python and Blood writes across three processes. Checks at phase
boundaries leave sub-observation races unproved.

## 11:54–12:06 UTC · Measurement and platform diagnosis

The [first timing study](https://github.com/ticoteam/runner-blood/actions/runs/52289462050)
completed five stream rounds per size but lost three paired CI samples.
Two stopped on worktrees, one on voice. Failure output was captured too
aggressively to attribute those failures. The next harness emits sanitized
source locations. We retained each original phase record and kept the modeled
stream results separate. See [measurement notes](measurements.md).

The [first platform check](https://github.com/ticoteam/runner-blood/actions/runs/52289845671)
passed on both Linux architectures. Darwin needed its native feature macro to
expose O_NOFOLLOW. [c51277b](https://github.com/ticoteam/runner-blood/actions/runs/52290161391)
then passed macOS ARM64 and Linux x64. Linux ARM64 exposed the hub trying to
send an HTML 404 body after the unsupported SSE client disconnected. The hub
now sends empty 404 responses. The subsequent [x64 failure](https://github.com/ticoteam/runner-blood/actions/runs/52290485781)
identified a transient Git lock immediately after a synthetic commit. We
disabled automatic Git maintenance in the fixture commands while preserving
the lock rejection test. These findings are plausible explanations for the
earlier failures. Their individual causes remain unconfirmed.

[4a0ec18](https://github.com/ticoteam/runner-blood/actions/runs/52290485812)
passed the instrumented functional suite. GNU time recorded the runner,
build, test and proof phases separately. The coordinator requested real HTTP
as well as the modeled experiment. I added an elapsed driver around the actual
upload function. The durability agent wrote an independent Python hub and
schedule comparator. [cccd286](https://github.com/ticoteam/runner-blood/actions/runs/52291072739)
failed at compile time because insertion moved an identifier still needed to
select a disk-pressure victim. Blood identified both locations and suggested
the clone used in 60377c8. The new HTTP run is pending.

At 12:04 UTC the aggregate goal meter read 2,181,169 tokens. The three agents
worked in parallel with the lead throughout. The meter provides elapsed time
and a total, with no billing or cache breakdown. The main source of rework
was interface coordination during simultaneous edits. Staging by path and
checking a specific revision helped separate incomplete work.

### 2026-12-28 12:11 UTC

[Hosted verification](https://github.com/ticoteam/runner-blood/actions/runs/52291253658)
and all [platform jobs](https://github.com/ticoteam/runner-blood/actions/runs/52291253670)
passed for 60377c8. [Elapsed loopback results](loopback.md) include 30 passing
rounds, separate runner and hub costs and raw timing samples. A second hosted
CI comparison started on the same source. Integrated agents' scoped fork
checks, file handling, heartbeat 413 recovery and after-turn watchers.
[First check](https://github.com/ticoteam/runner-blood/actions/runs/52291928179)
found two incorrect assumptions about Blood failures. String search raises
on a miss and integer parsing has multiple errors. Replaced both with
explicit defaults in 27ff777. About one minute from push to correction.

### 2026-12-28 12:20 UTC

Cohort A at [4cb1871](https://github.com/ticoteam/runner-blood/actions/runs/52291778396)
passed all five pairs by 12:14. The comparison lead identified cached edited
objects as a confounder. [Pair results](paired.md) label the repeated edit.
515150d snapshots before any edit, isolates the restored source and home,
and checks both original and edited versions of both executables.

At [6371cfb](https://github.com/ticoteam/runner-blood/actions/runs/52292332104)
a second series recorded the wait for the shared emitter. Across 30 more
rounds the checks passed, with substantial timing variance. The median 30-turn
adaptive first p95 was 87.316 ms from scheduled time and 67.760 from emission.
[Full series](loopback.md). At [3ae8d6d](https://github.com/ticoteam/runner-blood/actions/runs/52292707285/job/161719922007)
the macOS updater read returned the expected counts after every clean close.
SQLite 3.43.2 failed the separate checkpoint-only copy without WAL or SHM.
SQLite 3.55.0 passed. Never force an immutable read to bypass live WAL data.

[Verification at 3ae8d6d](https://github.com/ticoteam/runner-blood/actions/runs/52292707083)
lost a model download to HTTP 503. Added bounded retries with the same pinned
blob verification. The provider agent traced a missing continuation to the
fake process referencing its turn before initialization. Catalog additions
also needed explicit copies of borrowed slices and indexed JSON traversal.
Several overlapping rechecks delayed a clean integrated result, roughly five
minutes so far. The durability agent finished at 12:18:40 after 64m06s.
At 12:20:11 the goal meter read 2,799,247 tokens. This includes concurrent
work. Billing and category breakdown are unavailable in the goal meter.

### 2026-12-28 12:27 UTC

[f0994b5](https://github.com/ticoteam/runner-blood/actions/runs/52293822361)
passed the macOS process and WAL checks. Linux rejected realpath under
the selected feature macros, so bb87a3c obtains the fixed executable path
from getcwd. Ownership diagnostics on the provider agent's goal parser
then required an explicit copy of the retained substring. These successive
checks consumed about two minutes before the next full run.

[42f81d8](https://github.com/ticoteam/runner-blood/actions/runs/52294184506)
passed 99 native tests and all verification steps. A second SQLite writer
held BEGIN IMMEDIATE while the first acknowledged prefix was still being
persisted. The next HTTP prefix arrived before that writer released its lock.
The runner keeps one in-memory receipt per attempt, retries SQLITE_BUSY and
requires durable acknowledgement before completion. HTTP 413, partial
receipts and fake process lease rotation passed. The ledger now has 403
direct test matches out of 1,561 declarations, with 1,157 partial and one
missing. This is an integration milestone.

In 207d196 a concurrent staging change introduced a reference to the session
capacity function just before it was included. 2130f6a adds the corresponding
files and tests. Incremental coverage includes human start slots, PSI, held
checkouts and memory commits. A request to use the ten already public replay
cases as offline inputs clarified how to exercise recorded protocol traffic.
Keep independent synthetic peers, no account access and no transcript logs.
The latest compiled held-login branch hit a missing type for a null expression.
An explicit JSON type makes its intended fallback contract clear.

## 12:27–12:42 UTC · Baseline B and first iteration

| UTC | Revision and hosted run | Observation |
|---|---|---|
| 12:27–12:32 | [b266310](https://github.com/ticoteam/runner-blood/actions/runs/52295149163) and [e7fe32d](https://github.com/ticoteam/runner-blood/actions/runs/52295249095) | Ten public recordings matched ordered events, outgoing frames and echo mode. Five differed on stricter timing and control checks. The admission assertion overlooked the response style after a human message. |
| 12:31 | [726408a](https://github.com/ticoteam/runner-blood/actions/runs/52295581817) | Froze the comparison before the fresh retry change. All 30 HTTP rounds passed. [Timing B](https://github.com/ticoteam/runner-blood/actions/runs/52295581944) stopped in cold admission on five workers. |
| 12:35 | [f873723](https://github.com/ticoteam/runner-blood/actions/runs/52296133462) | Preserved Blood sources. Checked the attributed message block and moved TLS negotiation into request threads to avoid blocking a synchronous heartbeat behind the event stream. All ten replay contracts passed. [Timing B2](https://github.com/ticoteam/runner-blood/actions/runs/52296133440) reached the TLS negative test. A correctly rejected chain appeared as a server exception. |
| 12:35 | [ba58562](https://github.com/ticoteam/runner-blood/actions/runs/52296157937) | [Retry exercise](retry.md) passed after 116 s of fresh agent development. The unrelated TLS fixture still failed. |
| 12:36–12:38 | [9f27258](https://github.com/ticoteam/runner-blood/actions/runs/52296252118) and [fc3fcf0](https://github.com/ticoteam/runner-blood/actions/runs/52296389558) | Blood rejected is_empty on a JSON key buffer. A length check compiled and 105 unit tests passed. The new session accounting produced an extra token event in the pinned Claude compaction case. |
| 12:38 | [2a0e180](https://github.com/ticoteam/runner-blood/actions/runs/52296674320) | Timing B3 checks out the exact f873723 pre-retry tree and replaces only the TLS test. It expects rejected chains and checks that HTTP is never dispatched. The earlier two attempts cost about seven elapsed minutes, mostly concurrent with implementation. |
| 12:39 | [542e88a](https://github.com/ticoteam/runner-blood/actions/runs/52296857178) | [Review findings](parity-review.md) drove settlement, cursor, recovery, burst, CLI and expression-index upgrade regressions. [Platform matrix](https://github.com/ticoteam/runner-blood/actions/runs/52296857103) includes actual HTTP refusal followed by an accepted write with its answer lost. |

The original three agents finished their first assignments between 12:18
and 12:35. A fourth reviewed the tree for 174 seconds and a fifth handled
the retry exercise. Reusing the reviewers and original agents for CLI,
storage and burst coverage took about 216, 165 and 165 agent-seconds
respectively. Those intervals overlap. At 12:40:55 the goal meter showed
3,521,037 tokens and 5,222 seconds. This is a goal meter reading, separate
from the coordinator's worker-level token reconciliation.

## 12:42–12:57 UTC · Cohort C, after the retry change

| UTC | Revision and hosted run | Evidence |
|---|---|---|
| 12:43–12:44 | f091b48 through [7854f6c](https://github.com/ticoteam/runner-blood/actions/runs/52297686363) | A first-use cost reset fixed the extra Claude compaction event. All ten recordings passed. Blood required items_view on a Set after 6baa524. Interrupt and repeated termination checks passed. All five [B3 pairs](paired.md) completed with untouched pre-edit caches. |
| 12:46 | [8589f75](https://github.com/ticoteam/runner-blood/actions/runs/52297927745) | Resident Claude sessions and manifest tests passed. The [macOS job](https://github.com/ticoteam/runner-blood/actions/runs/52297927766) failed in burst publication. |
| 12:48–12:49 | 3f36df9 through [c8e9e4c](https://github.com/ticoteam/runner-blood/actions/runs/52298351148) | Moved test observations out of the heartbeat. Managed Codex reports actual child allocation before admission. Added named and default fallback distinctions and terminal reconciliation. |
| 12:49 | [3534806](https://github.com/ticoteam/runner-blood/actions/runs/52298442556) | Excluded synchronous publication from the idle period. This did not fix the macOS failure. New diagnostics showed all eight claims and unpublished work on the first one. |
| 12:50–12:51 | 40ca95a through [8f39b2a](https://github.com/ticoteam/runner-blood/actions/runs/52298784524) | Tightened causal replay ordering. All ten public replays, 21 wire fixtures, eight actual core routes, independent in-flight renewals and concurrent input waits passed. The upgraded ledger verifies 440 of 1,561 mapped test declarations. Git publication, some acknowledgements, maintenance and completion can still block other turns. |
| 12:54 | [ce04a38](https://github.com/ticoteam/runner-blood/actions/runs/52299228108) | On macOS the isolated default Python created a cache in the working directory. Disabling bytecode writes in the fake provider prevented it. The original clean publication assertions passed on all three platforms. About eleven elapsed minutes from the initial failure to this rerun, overlapping other work. |
| 12:55 | [3f23d05](https://github.com/ticoteam/runner-blood/actions/runs/52297524209) | Reviewed all 80 [paired HTTP rounds](variance.md). Earlier first-text changes did not repeat consistently. |
| 12:56 | [6b1a1cb](https://github.com/ticoteam/runner-blood/actions/runs/52299412164) | Added an actual Codex provider-to-heartbeat check for plan usage with partial snapshots. |

Further agent intervals include signal review at 12:40:54–12:43:09,
lifecycle work at 12:40:49–12:45:56 and wire checks at 12:45:25–12:52:49.
These elapsed intervals overlap. The goal meter reached 4,032,983 tokens
after 6,006 s at 12:53:58 UTC. The [retry breakdown](retry.md) is separately
reconciled. No cost or model-only time is inferred from elapsed time.

## 12:59–13:18 UTC · Cohort D, wire and process checks

| UTC | Revision and hosted run | Observation |
|---|---|---|
| 12:59 | [09134c5](https://github.com/ticoteam/runner-blood/actions/runs/52300062802) | Quota and older-hub assertions passed. A simulated service update with a future deadline keeps claims open. Tests exercise six retry intervals. |
| 13:00–13:02 | [9d9040e](https://github.com/ticoteam/runner-blood/actions/runs/52300175078) and [3f7cff7](https://github.com/ticoteam/runner-blood/actions/runs/52300490819) | Confirmed Antigravity history on first work, then through refusal and restart. Tested eleven Gateway refusal families. |
| 13:02–13:04 | [64dd428](https://github.com/ticoteam/runner-blood/actions/runs/52300564121) and [a513b16](https://github.com/ticoteam/runner-blood/actions/runs/52300862004) | The browser peer test incorrectly fixed the poll count at two. Measuring spacing between empty responses handles legitimate additional polls. About two minutes to revise, concurrent with asynchronous settlement. Two turns met at three HTTP barriers covering acknowledgements, capture refusal and completion. |
| 13:04–13:06 | [ed3415d](https://github.com/ticoteam/runner-blood/actions/runs/52300947785) and [c6f7bba](https://github.com/ticoteam/runner-blood/actions/runs/52301129506) | Antigravity delayed-command test passed. The new [interactive peer](peer.md) passed all ten pinned sessions without providing expected frames to Blood. Five still differ in stricter timing or pipe-control diagnostics. |
| 13:07 | [210e632](https://github.com/ticoteam/runner-blood/actions/runs/52301392441) and [4f88eb6](https://github.com/ticoteam/runner-blood/actions/runs/52301446696) | Review identified an untested half of the keeper expiration contract. Direct acquisition at three times passed. Rechecked ownership stamps and narrowed four earlier links. Tested changing Pi effort over a retained pipe and replacing the process on a grant or model change. |
| 13:10 | [1441fa1](https://github.com/ticoteam/runner-blood/actions/runs/52301926012) | Profile rows require a narrower schema. Separated named usage from readiness. Checked missing, advertised and subsequently rejected fields. This run also gates load reporting on the heartbeat's performance flag. Compiler bootstrap exceeded two minutes on this worker. A local status query timed out during TLS negotiation. Subsequent queries recovered. |
| 13:14 | [7a2d210](https://github.com/ticoteam/runner-blood/actions/runs/52302553985) | [Child memory](overlap.md) measured on one hosted worker with 1, 10 and 30 simultaneous Python Pi processes. All 205 turns matched the local outbox. No comparison runner sources were used. |
| 13:15 | [e761000](https://github.com/ticoteam/runner-blood/actions/runs/52302723856) | Added parked command polling, explicit persistent WAL on macOS, [drain tests and assertion review](lifecycle-audit.md). A verified count may decrease when compound tests need further assertions. |

Additional agent activity includes the browser peer from 12:55:24 to
13:03:34, the interactive replay adapter for 341 seconds, a 444-second
lifecycle review, provider development from 12:40:44 to 13:06:48, and
parked command ownership from 13:11:09 to 13:15:24. These intervals include
verification waits. At 13:18:17 the goal meter showed 4,994,420 tokens.
The public GitHub connector refused a PR metadata update. The authenticated
GitHub CLI updated the existing PR. All experiment paths still use only
synthetic peers. Actual cost and per-agent cache splits remain unknown
except for the separately reconciled retry change.

## 2026-12-28 UTC · post-baseline assertion review

| UTC | Revision and hosted evidence | Observation |
| --- | --- | --- |
| 13:20 | [e761000](https://github.com/ticoteam/runner-blood/actions/runs/52302723856) and [platforms](https://github.com/ticoteam/runner-blood/actions/runs/52302723859) | Green including parked Codex controls and persistent WAL. A separate checkpoint-only copy failed on macOS SQLite 3.43.2 and passed on 3.55.0. |
| 13:21 | [14f9158](https://github.com/ticoteam/runner-blood/actions/runs/52303342501) | Passed the drain status change. [428cf6f](https://github.com/ticoteam/runner-blood/actions/runs/52303689923) failed at compile. Blood requires indexing a JSON object buffer. Fixed in e6297f7 in about one minute. |
| 13:22 | [8df9fab](https://github.com/ticoteam/runner-blood/actions/runs/52303918767) | Expanded admission passed, including a recovered claim during shutdown and fallback after 422. The new Claude price check failed on the fork. Ephemeral sessions had been excluded from both reading and writing the parent balance. |
| 13:24 | [e226a29](https://github.com/ticoteam/runner-blood/actions/runs/52304198799) | Added usage increments and per-segment feature gates. Actual Pi to Codex traffic passed the schema, totals and persistence checks. Fork still red. |
| 13:25 | [f83f1e1](https://github.com/ticoteam/runner-blood/actions/runs/52304423707) and [platforms](https://github.com/ticoteam/runner-blood/actions/runs/52304423961) | All passed after letting an authorized fork read its parent's balance without saving over it. About three minutes from introducing the assertion to the corrective push. The stricter [runner](runner-audit.md) and [provider](provider-audit.md) audits leave 340 directly checked cases at this checkpoint. |
| 13:26 | [f19bb44](https://github.com/ticoteam/runner-blood/actions/runs/52304628414) | Three optimized targets passed staged, working and ignored draft recovery with a separate Git index. Existing stash retained. |
| 13:27 | [cf2c538](https://github.com/ticoteam/runner-blood/actions/runs/52304775697) | The continuation guard reused a moved string. The compiler pointed to both lines. The guard now reads the field of the owning provider. |
| 13:29 | [6743f3f](https://github.com/ticoteam/runner-blood/actions/runs/52305069267) | Added a five-wait overload schedule, a direct interrupted outcome for missing continuations, and [historical job checkouts](job-audit.md). Additional process checks pending. |

The admission audit took 415 seconds, the next compute job pass took 360
seconds, and the provider review took approximately 13 minutes. These
overlap the lead's time. At 13:29:17 the goal meter read 5,493,745 tokens
after 8,125 seconds. The meter is separate from reconciled per-agent usage.
No additional bill or cache split is available here.

### 2026-12-28 UTC · Follow-up cohort after the overlap comparison

| Push UTC | Revision and hosted evidence | Observation |
| --- | --- | --- |
| 13:29 | [6743f3f](https://github.com/ticoteam/runner-blood/actions/runs/52305069267) and [platforms](https://github.com/ticoteam/runner-blood/actions/runs/52305069244) | Passed. A refused continuation is held for review without a replacement prompt. The same host retries busy Codex requests on a bounded schedule. |
| 13:31 | [b28ec63](https://github.com/ticoteam/runner-blood/actions/runs/52305413598) | Passed the pinned wire checks with a real two-second retry, one prompt and an empty continuation. Added staged clone and fetch visibility checks. |
| 13:32 | [95f92b1](https://github.com/ticoteam/runner-blood/actions/runs/52305639615) | Passed. Claude restarts after compaction on the same session. Pi keeps its child. Added loopback PATCH support restricted to link operations. |
| 13:33 | [b411f37](https://github.com/ticoteam/runner-blood/actions/runs/52305857338) | Passed metered compaction and usage feature gates plus legacy claim windows. |
| 13:35 | [49cab26](https://github.com/ticoteam/runner-blood/actions/runs/52306131505) and [platforms](https://github.com/ticoteam/runner-blood/actions/runs/52306131503) | Passed. Registered a checkout, checked proof before reuse, retried failed setup and certified an attached checkout. The inventory reached 366 direct checks. |
| 13:35 | [a52fd73](https://github.com/ticoteam/runner-blood/actions/runs/52306182060) | Passed. Restarted the process during simulated update holds and six successive drain deferrals. The fixture moves only its saved retry timestamps. |
| 13:36 | [efd9718](https://github.com/ticoteam/runner-blood/actions/runs/52306312413) | Passed stale checkout and malformed hold tests and process window selection. |
| 13:36 | [788f629](https://github.com/ticoteam/runner-blood/actions/runs/52306389985) | Passed launch and fallback window tests in the fake providers. |
| 13:38 | [0b8ea76](https://github.com/ticoteam/runner-blood/actions/runs/52306704196) and [platforms](https://github.com/ticoteam/runner-blood/actions/runs/52306704152) | Passed. An initial recovery pass could block a fresh claim. Reused live delivery operations to let the hub hold an old input acknowledgement until fresh work completes. Checked 205 events through a size refusal, stored upload with lost reply, and partial acknowledgement. |
| 13:41 | [051fe8c](https://github.com/ticoteam/runner-blood/actions/runs/52307144695) | Added the Codex four-attempt compact, refuse, replace and resume sequence, and prompt size checks using Claude result usage. |
| 13:43 | [e56ab38](https://github.com/ticoteam/runner-blood/actions/runs/52307478560) | Preserved the session report through an overload retry and required negotiated source support before saving a fallback for continuation. |
| 13:44 | [97183a3](https://github.com/ticoteam/runner-blood/actions/runs/52307624633) | Worktree retry code failed type checking. Blood identified unsigned milliseconds passed to a signed clock function. |
| 13:46 | [d330d8a](https://github.com/ticoteam/runner-blood/actions/runs/52307938752) | Converted the bounded delay, about one minute after diagnosis. Review found another bug. While awaiting completion the scheduler skipped renewal. Added an actual ten-second renewal across HTTP timeouts, a byte equality check and observation after acceptance. |

The worktree pass spanned approximately 22 minutes. The update audit took
402 seconds. The next three parallel passes address isolation, worktree
recovery and native goals. At 13:46 UTC the aggregate goal meter showed
6,093,380 tokens and 9,149 seconds elapsed. The sessions overlap. Their
cache breakdown and billing are still unknown here. The pinned baseline
and frozen performance cohorts have not changed.
