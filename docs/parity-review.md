# Independent parity review · 2026-12-28

Static review of the development tree against [runner-rs at c4cf6bd113](https://github.com/ticoteam/tico/tree/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs). Paths ending in `.rs` refer to that pin. These findings describe the code at review time. No tests ran in this review. The checks below use synthetic fixtures and a loopback hub on trusted GitHub-hosted workers. Keep enrollment, installation, live accounts and deployment disabled.

## Highest priority

1. **Keep leases alive through delivery.** In `src/scheduler.blood::advance`, renewals stop when a provider sets an outcome. Slow uploads and input acknowledgements can then outlive the lease. Synchronous hub calls also share the scheduler with renewals. The pin isolates renewal in `src/lease.rs` and keeps it through settlement in `src/execute/turn.rs`. Delay the final event acknowledgement beyond a renewal interval, stall another turn's input poll, and observe renewals and a subsequent lease refusal.
2. **Separate refusal from success.** `src/delivery.blood::deliver` returns true for both synced and historical results. `src/scheduler.blood` advances the message cursor via `remember_context` before saving the result and can call `after_keep` and `bridge_finish` as successful after refusal. The pin advances the cursor only after acceptance, warns on refusal and reports a failed result under `complete:{aid}:refused` for privacy or escape refusals of a completed turn (`src/execute/turn.rs`, lines 2300–2360). Inject each refusal and verify the local result survives, the previous cursor remains, grants are released and successful publication never runs.
3. **Bound startup recovery.** `src/scheduler.blood::run_loop` retries `recover` until every saved attempt clears. One persistent 503 can prevent the first heartbeat and all new claims. The pin makes a startup pass and revisits inactive attempts during maintenance (`src/runner.rs::recover_output`). Seed two unfinished attempts, keep one unavailable, finish the other and admit fresh work. Restore service and verify ordered replay without touching the active turn.
4. **Keep capture optional.** `src/capture.blood` and `src/scheduler.blood` embed the stream in the stored completion. `tests/bridge.py::capture` expects that shape. The pin posts capture separately after event flush and before completion, under `capture:{aid}` (`src/execute/turn.rs`). Refuse capture with 413, then verify the smaller completion still succeeds and a restart never replays capture inside the result.
5. **Recover burst checkouts conditionally.** `src/delivery.blood::recover` infers unpublished changes from `burst_repository` alone. The pin checks for a confirmed start and no saved result, then tries checkout recovery (`src/runner.rs::save_recovery`). Test claimed-only, recoverable, failed and already-finished cases with local synthetic repositories. Only failed recovery of started work should add the unpublished marker.

## Command behavior

| Path | Difference from the pin | Regression check |
| --- | --- | --- |
| `src/hub.blood::status` | Missing `runner_id`. The second GET runs even when the first fails. The pin prints an error and exits 1 (`src/main.rs`). | Assert all three JSON keys. Fail assignments and assert stderr and zero eligibility requests. |
| `src/main.blood`, `src/hub.blood::adopt` | Dispatch ignores extra arguments on several commands. Adoption queries eligibility before validating scope. The pin parses arguments first and requires scope (`src/commands.rs`). | Test missing scope, unknown flags and missing values. Expect exit 2 and no hub calls. Check repeated bot choices, no matches and an already-local bot. |
| `src/main.blood` | The pin handles `--release`, `--build-id`, subcommand help, non-get credential verbs and explicit-directory flight summaries before loading registration. | Use a guarded empty fixture. Verify development identifiers, help, no-op verbs and summary output without registration. |
| `src/host.c`, `src/scheduler.blood` | A single stop bit collapses SIGINT and repeated SIGTERM into the same grace period. The pin's `src/main.rs::until_stop` allows immediate interruption during a drain. | Exercise a waiting fake provider with SIGINT, first SIGTERM and repeated SIGTERM. Verify exit timing and descendant cleanup. |

## Evidence limits

The [inventory](evidence/reference-summary.md) at `42f81d8` counts individual mapped assertions. Two verified rows in [the ledger](evidence/reference.csv) warrant narrower interpretation or additional checks.

* `src/state.rs:829` drops the unfinished index, reopens the database, checks the query plan and verifies mixed rows in order. `src/storage/attempt.blood` verifies terminal filtering on reopen. `tests/storage.py` starts with the index already present. Add the missing upgrade and query-plan checks.
* `src/upload_pace/streamed.rs:430` compares a fixed-policy baseline against adaptive delivery under load with a refusal followed by a stored upload whose answer is lost. The retry fixture in `tests/integration.py` stores the first batch before returning 503. Add the two distinct failures in one run and compare every sequence, kind, payload and final acknowledgement against the fixed benchmark and SQLite.
