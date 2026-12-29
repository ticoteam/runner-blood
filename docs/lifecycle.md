# Lifecycle evidence

The executable takes `lifecycle` JSON lines on stdin. Time is monotonic milliseconds in `now_ms`. An omitted time keeps the previous time. One response per operation reports the result, hosts, lease flags, keeper, background attempts, follower and simulated updater. Example input for a stop acknowledged by Codex:

```jsonl
{"op":"acquire","thread":"thread","attempt":"a1","inputs":"codex"}
{"op":"stop","reason":"quarantine"}
{"op":"interrupt_ack"}
{"op":"release"}
{"op":"complete","now_ms":500}
{"op":"release"}
{"op":"finish"}
{"op":"acquire","attempt":"a2"}
```

Use synthetic identifiers and an opaque launch fingerprint for `inputs`. The driver performs no network or filesystem operations. Process IDs are handles in this simulation. `Keeper.stops` records control requests. The host integration must actually close and reap its own process groups. The simulation cannot establish their liveness.

| Reference behavior | Blood implementation | Evidence to run |
| --- | --- | --- |
| Initial lease margin 15 s, renewed margin 10 s, 10 s cadence, retryable transport failures, stale lease and Stop reason | lease.blood, tick and renew | lease unit tests, tests/lifecycle.py handoff |
| Running turn refusal and interrupt grace of 15 s from first wait | keeper.blood, acknowledge_interrupt and release | interrupt boundary test and three schedules |
| Tracked handoff, second lost read, no foreign eviction | keeper.blood, acquire and finish_release | stale owner unit test and four schedules |
| Idle 120 s, background pin 4 h from first expiry, oldest first, output closed, last attempt stop, shutdown | keeper.blood | idle, capacity and handoff tests, 30 interleaved turns |
| Start fingerprint and credential change | acquire and release, injected credential swap outcome | token swap and input change tests |
| Desired release ordering, delayed status, claim gate, launch, target changes and bounded deferrals | update.blood, poll_start, poll_end, check_claim, drain_end | version, stale poll, newer target and legacy window tests, tests/lifecycle.py updates |
| Docker restart, unreachable sidecar, rollback, 409, native launch failure | in-memory Updater status and response | tests/lifecycle.py updates |
| Native retry deadlines and unfinished drains | update.blood, fixture_update heartbeat | tests/lifecycle.py update_deadlines, incomplete_drains, deferred_heartbeat |

For renewals use `renew` with `result` set to `ok`, `retry`, `lost` or `stop`, plus optional `reason` and `duration_ms`. A `tick` requests the next lease action. Use `prune`, `end_attempt`, `output_closed` or `close` for keeper cleanup. For updates, `settings` accepts `installed`, `kind`, `runner_drain`, `planned_drain`, `timeout_ms`, `supervised`, `pinned`, `available` and `response`. Inject a simulated endpoint answer using `status` with `target`, `status` and `response`. A `poll` with `desired` captures the answer. A later `reply` applies it. A `claim` with `active` true models work still running. Use `defer_end` after a drain timeout.

Native updater observations may include `not_before_ms` on the synthetic monotonic clock. A `fixture_update` heartbeat can instead set `retry_in_ms` relative to the heartbeat request. The relative value takes precedence. An idle, busy, waiting or blocked status for the same target leaves claims open until the deadline. When the deadline arrives a fresh poll can schedule the update. A later release gets its own drain interval. Docker restart holds remain independent.

The lifecycle suite exercises the [pinned update-status cases](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner_support/tests/fixtures/update-status-cases.json) using synthetic times around the retry boundaries. It also checks six unfinished drains, the one-hour delay cap, a change of target one millisecond before timeout and an unlimited drain. A loopback fixture completes a provider turn while the simulated service updater reports a delayed waiting state. These controls inject saved observations. They do not read a real updater status file.

## EveryState on the hosted worker

Run `python3 verification/check.py <binary>` after building. The checker fetches six files from [the pinned formal directory](https://github.com/ticoteam/tico/tree/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/formal) into a temporary directory and checks their Git object IDs. Supply `--formal <directory>` to use local copies of those files. EveryState 0.4.3 runs through npx. No Rust code is invoked.

* CodexReleaseHost covers handoff, lost-before-release, lost-kept, lost-after-park, turn-running, interrupt-ends and interrupt-timeout. Only interrupt-ends allows one hidden model step, the turn completing during the wait.
* RunnerUpdateDrain covers normal, decide-race and drain. The old model must reject decide-race on line 6 with exit 20.
* Both fixed configurations must report ok. The broken configurations run each invariant separately. Six promises must break with the named invariant and exit 12. NeverParkWhileTurnStillRunning must remain true even in the old configuration.
* The checker compares action order and observed fields before conformance. Run `<binary> fv-trace handoff` to inspect one trace. Epoch and internal poll verdicts are hidden, matching upstream observation boundaries.

## Limits and status

No independent CI result has been recorded by this module. See the centralized run log for measured outcomes. These are bounded schedules over deterministic synthetic actors. They do not prove scheduler fairness, independent lease thread progress, native process cleanup, durable credentials or arbitrary interleavings. The updater has no access to an installation. Supervisor launch, Docker replacement, release preparation, checkout fast-forward, machine entry detection, disk or lock probes and persistent status-file recovery remain outside the simulated endpoint. Changing `fixed` injects a recovered resource. The old-server claim window and deferral timing are evaluated against supplied time. Thirty actors in the CLI test are interleaved, without a parallel throughput claim.

At revision `4b0d897`, the lead agent reported the hosted lifecycle suite and EveryState checks passed. The ten generated traces are synthetic state observations. An independent loopback test also drives the stale-status race through a test-owned HTTP endpoint. Its HTTP transport lives in the test.

The separate `drain` operation accepts actions `register`, `start`, `ack`, `refuse`, `unresumable`, `begin`, `due`, `shutdown`, `end` and `finish`. The `burst` operation takes a confirmation timestamp, duration and fence flag. The ordinary update cap is 5 minutes, or 20 minutes for a turn without a resumable session. A configured limit overrides those caps. Shutdown always has its own 5-minute deadline. See the drain unit tests and `graceful_drain` in tests/lifecycle.py. These policies are exercised independently of the scheduler's actual shutdown timing.

## Scheduler integration

The synthetic hub can supply `fixture_update` on a heartbeat with `desired`, optional `kind` (`docker` or `service`), `status`, `target`, simulated launch `response` and optional `drain_timeout_ms`. The scheduler stops admitting new work, waits for running turns and nonrestartable jobs, evicts kept processes, then records one simulated launch. An unreachable updater during a Docker handoff keeps claims closed. Rollback permits new claims. A matching healthy acknowledgment asks this test process to exit cleanly. No executable, installation or release is changed. The scheduler also takes `burst_lease` confirmations from claims or heartbeats, fences new work and interrupts running turns when the accepted budget expires.

For checkout tests, each assignment can include one `fixture_repository` in the form `owner/project`. A turn may request that exact repository. The scheduler syncs a local mirror, consumes any push hint for the bot, prepares a linked task directory, grants it for the attempt and revokes it on settlement or normal shutdown. On the first assignment refresh it recovers outstanding scheduler grants, preserving manual grants. The fake provider runs inside the verified task checkout when requested. Task lane and session selection are described in [worktrees](worktrees.md). The per-attempt `fixture_services` array can exercise the browser, MCP, exit or relay policy. Calls are pinned to the attempt ID and harness. Service leases and profiles are cleared on settlement. No provider sees a real endpoint or secret. A preparation error becomes a durable failed completion before provider launch.

`tests/bridge.py` drives the scheduler through updater rollback, a drain while a provider and a descendant hold a real process group, one assigned and two rejected checkouts or service requests, and burst expiry. An advisory lock proves the descendant stopped before a simulated launch was reported. With `synthetic.observe_bridge` enabled, a separate local `bridge.json` snapshot contains counters, synthetic display reservations and the update state. Arbitrary orphan trees and real service or updater operation remain unverified.

When a synthetic attempt has `config.capture_stream` set to `on`, the runner sends a bounded JSON-lines capture after the final event acknowledgement and before completing. The optional POST uses `capture:{id}` once. Its refusal leaves completion unaffected. Capture data stays out of the SQLite completion and restart delivery. Start, incoming and outgoing frames carry elapsed milliseconds. The first provider name survives reattachment. The five-million-byte frame budget accounts for serialized and original lengths, with a further 100,000 bytes available for skip markers. The bridge test exercises opt-in and opt-out. Blood tests cover redaction and skipped frames. The [Pi capture test](../tests/capture_limits.py) checks two synthetic markers in raw, JSON, Unicode escape, percent and base64 forms. Twelve of twenty 400,000-byte payloads fit, eight produce skip markers, and a later small frame, steer and settlement survive. The mask preserves usage keys and unrelated multiline text. In a synthetic attempt it covers selected credential shapes and fixed markers only. A real turn also hides its own token, grants and sign-ins in raw, JSON, percent and base64 form, checked by a native test. Pieces of a real turn's answer are left out of the capture, so a secret split across them is not saved. UTF-16 bytes, private file storage and sweeping are not covered.

## Direct assertion review on 2026-12-28

The [pinned keeper test at line 814](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/keeper.rs#L814) exercises both periodic pruning and acquisition without housekeeping. At the 8f39b2a checkpoint the ledger overstated this link. `acquire_without_housekeeping` now acquires the same thread with a new attempt immediately after parking. The 119,999 ms control requires reuse and no stop. At 120,000 and 121,000 ms it requires a fresh host and exactly one stop of the prior identity, including after a late end request and pruning. A second native test checks both stale and matching release stamps for identical thread and attempt values.

The assertion at keeper.rs line 902 covers completion between periodic checks, idle expiry and the four-hour ceiling. Work that ends and restarts during a single stay now shares the first deadline. The scheduler prunes every 15 seconds even if heartbeat replies stop. The logical keeper alone cannot demonstrate process exit. Check real owner release at line 673, token clearing failure at 803 and outstanding stops at shutdown at 945 separately.

### Managed restart and active-turn polling

At [c0b7630](https://github.com/ticoteam/runner-blood/actions/runs/52323746720)
the explicit fixture supervisor permits restart during a durable hold once
main preparation is idle. The unsupervised case does not exit for that
request. The tests cover the legacy twenty-minute claim window, the newer
drain request, refusal of the restart field and live profile refresh. No
service manager or updater is installed by the test.

The [turn polling fixture](https://github.com/ticoteam/runner-blood/actions/runs/52326951352/job/161835815073)
counts matched goal and input requests on the loopback HTTP server.
A connected event stream suppresses further reads until a work notice
for the active bot, a reset, a failed read or a recovery deadline.
The deadline defaults to 15 seconds with 20 percent jitter. The fixture
uses 1.5 seconds for missed-notice recovery. Twenty notices in two seconds
remain bounded by the one-second step. A disconnected stream reverts to
per-step checks. Voice polling follows its own clock.

## Holding and releasing a start place

[2092018](https://github.com/ticoteam/runner-blood/actions/runs/52332084140)
and [5b7e19f](https://github.com/ticoteam/runner-blood/actions/runs/52332366584)
passed the managed reservation checks in [admission.py](../tests/admission.py).
An outstanding release keeps a second request from racing on the same turn.
Another turn can occupy the local place before that response arrives.
Unstarted pressure waits release their slot. Once acknowledged, an unallocated
provider keeps its running slot and lease until recovery, stop or lease loss.
A running provider switching to a fallback cannot turn that start back into
an unacknowledged claim. These tests use scripted pressure, synthetic
providers, a loopback hub and concurrent SQLite reads.

The [older-hub check](../tests/heartbeat_floor.py) captures all three POSTs
in the same assignment pass. Refusing plan usage drops only that capability.
An older readiness schema then rejects the browser field. The next fresh
pass keeps both holds. A separate sequence admits one turn, pauses at zero,
ignores an invalid response, then admits three simultaneous turns after an
omitted or null limit. [549f3f4](https://github.com/ticoteam/runner-blood/actions/runs/52332949367)
also checks that refusing the runtime's own weekly or five-hour window
retains other account fields. This is distinct from named profile reports.

## A blocked input request during an update

Two Ubuntu x64 workers ran [the managed regression](../tests/drain_poll.py)
with a 125 ms simulated update limit. Each fake provider emitted partial
work, consumed a follow-up, and stayed silent after receiving its interrupt.
The hub received exactly one acknowledgment before keeping the next input
request unanswered. It released the handler after checking the result.
The normal HTTP deadline in [host.c](../src/host.c) is 2,000 ms.

| Case | Interrupt ms | Completion ms | Poll to completion ms | Disposition |
| --- | ---: | ---: | ---: | --- |
| Pi | 125.53 / 124.81 | 629.09 / 626.83 | 634.43 / 632.67 | Yield, saved thread, no stopped goal |
| Claude fallback | 122.99 / 122.57 | 626.31 / 919.11 | 631.81 / 924.90 | Hold for review |
| Stateless Claude | 123.40 / 138.17 | 627.97 / 628.08 | 633.07 / 633.66 | Hold for review |
| Fresh Claude beside an existing thread | 123.60 / 122.37 | 628.08 / 627.73 | 633.25 / 633.39 | Hold for review, retain older thread |

Each pair gives [9a3b0ec](https://github.com/ticoteam/runner-blood/actions/runs/52333222650/job/161857342820)
then [05760cc](https://github.com/ticoteam/runner-blood/actions/runs/52333289848/job/161857572828).
The first two columns start at the hub's first update response construction.
The scheduler uses the heartbeat pass clock, which can precede that sample
by a few milliseconds. Completion measures HTTP arrival. Each case compares
the single accepted body with the synced SQLite row and checks the acked
input. All eight observations finished before half the client timeout.
The 919.11 ms fallback observation is retained. Its extra delay is unexplained.

The outstanding poll already used a cancellable transfer. The new behavior
marks capped turns, adds the pinned review explanation and reaps an
unresponsive child after a 500 ms post-interrupt grace period. Pending
Codex steer receipts keep the original longer interrupt window so a late
read can still be acknowledged. The measurements above cover an earlier
accepted input. The [separate cutoff cases](../tests/cutoff.py) cover late
and missing reads. These tests do not launch an updater.

### Starting the clock at update receipt

[02c8eb6](https://github.com/ticoteam/runner-blood/actions/runs/52333988844/job/161859983331)
failed a combined timing assertion for the normal case. The output did
not distinguish the two bounds. Source review showed that time already
spent waiting for the heartbeat response could shorten the grace period.
[6a8f947](https://github.com/ticoteam/runner-blood/actions/runs/52334331528/job/161861166655)
starts the budget when the runner receives the update. The synthetic hub
now delays the response by 80 ms. The test records the two bounds separately.

| Case | Interrupt from reply ms | Completion from reply ms | Completion from blocked request ms |
| --- | ---: | ---: | ---: |
| Normal | 128.66 | 631.17 | 717.27 |
| Fallback | 126.56 | 631.22 | 716.92 |
| Stateless | 127.83 | 633.02 | 718.61 |
| Fresh | 126.62 | 632.49 | 718.39 |

All four passed with the same dispositions as above, one process, one input
acknowledgment, one interrupt and one durable completion. None needed the
2,000 ms HTTP timeout. A [second worker at 3c01414](https://github.com/ticoteam/runner-blood/actions/runs/52334604541/job/161862083055)
observed 127.17–130.03 ms to interrupt and 631.40–633.56 ms to completion.

### Reservation waits during preparation

[2ad0b5f on Ubuntu](https://github.com/ticoteam/runner-blood/actions/runs/52336636186/job/161869012471)
passed six managed cases. A short same-lane wait retained the hub's grant.
Three longer waits returned it after 1,511.71, 1,510.74 and 1,509.86 ms.
The independent turn could take the freed slot while the original lane
owner was still running. One fresh request was refused as busy and then
granted. A separate stop interrupted the waiting turn. Another drain
interrupted the new grant request.

Two more checks held the response through shutdown, first with an initial
request and then after a start refusal. Respectively zero and one synthetic
Codex children were allocated. Neither got a prompt. Both exits recorded
zero running and one handed back. Each SQLite completion matched the hub's
only receipt, with all events acknowledged. The pin uses a Pi test host.
Codex exercises this runner's early allocation path. The cases use the real
1.5 second grace and disposable checkouts. A long synchronous Git operation
that has already begun can still delay the return. The lane tests do not
bound its duration.

### Returning the reservation during a synchronous Git operation

At [55c045d](https://github.com/ticoteam/runner-blood/actions/runs/52338198164/job/161874382964)
a one-shot timer on the shared HTTP transport returned the reservation even
while a real checkout was blocked. The hosted test patched an isolated copy
to insert a gate immediately before Git added the worktree. The fast control
started once without a wait request. The slow case returned the reservation
after 1,502.12 ms from claim, then started and completed once after a grant.
The refusal arrived on a wait sent at 1,502.15 ms, with zero starts and one
completion. This resolves the return-delay gap above for this operation.
Other local work can still wait behind synchronous Git.

## Managed keeper process observations

[The initial four cases](https://github.com/ticoteam/runner-blood/actions/runs/52363700517/job/161961922298) used a fake Codex process and a same-group descendant. Each held its own advisory lock. The next peer checked all earlier locks before taking its own. The matching model stayed warm. A changed model got a fresh peer, with neither earlier lock held. A ninth thread evicted the oldest of eight. The named stop spared a later borrower and the quiet group. Orderly idle shutdown left no locks, including those of a peer that reported both EOF and TERM but ignored them.

These observations precede the additional inherited-stdout case. They cannot establish asynchronous stop ordering. Eviction still sends KILL to a process group and waits synchronously for the leader. The runner gives retained Codex processes a shared half second for shutdown. The reference has separate stop and kill deadlines. A released file lock is evidence of resource release and does not establish when the kernel reaps each descendant.

A fifth case at [732825b](https://github.com/ticoteam/runner-blood/actions/runs/52364673964) ran on macOS ARM and Ubuntu ARM and x64. A fake Antigravity peer exits after settlement. Its helper ignores TERM and keeps stdout open. The runner observes leader exit with a nonblocking `waitid` while the leader remains waitable. It retires the group before another turn or shutdown. The helper lock must become free within three seconds while the runner is still alive. A separate check just before reuse covers the gap between half-second polls.
