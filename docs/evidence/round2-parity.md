# Blood Parity Track Evidence (`mchusma/blood-neon-parity`)

Independent idiomatic Blood (`0.0.25`) parity additions mapped against the pinned Tico reference (`ticoteam/tico` at `c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs`). All code, unit tests, and synthetic Python drivers run solely on temporary synthetic fixtures with no live accounts, credentials, or external network access.

## Round 1 (`bbed7a1..736635d`)

| Area | Blood Modules | Synthetic Driver | Pinned Reference Targets |
| --- | --- | --- | --- |
| Provider state, binding migration, login-switch invalidation & refusal history | `src/accounts/binding.blood`, `src/catalog/refusal_history.blood`, `src/catalog/fallback.blood`, `src/providers/acp_steps.blood`, `src/providers/acp_roster.blood`, `src/providers/acp_state.blood` | `tests/provider_state_parity.py` | `runner-rs/src/providers/antigravity/session.rs`, `runner-rs/src/fallback.rs` |
| General managed tool dispatch (POST/PUT/PATCH/DELETE, body cap, query/path guards, loopback safety) | `src/services/tool_dispatch.blood`, `src/services/driver.blood`, `src/services/mcp.blood` | `tests/tool_dispatch_parity.py` | `runner-rs/src/tool_relay.rs`, `runner-rs/src/mcp.rs` |
| Automatic untouched-conflict merge recovery & `merge-tree` NUL parser | `src/worktrees/merge_recovery.blood`, `src/worktree_actions.blood` | `tests/merge_tree_recovery.py` | `runner-rs/src/worktrees.rs` (`merge_tree` / untouched-conflict proof) |

## Round 2 (stacked on `736635d`)

| Area | Blood Modules | Synthetic Driver | Pinned Reference Targets |
| --- | --- | --- | --- |
| Browser/relay/proxy/watcher teardown, attempt-bound `tpx1` tokens, flow-control room, site contracts & lock recovery | `src/services/relay.blood`, `src/services/browser.blood`, `src/services/exits.blood`, `src/worktrees/watchers.blood` | `tests/services_teardown.py` | `runner-rs/src/tool_relay.rs` (`attempt_token`, flow-control window), `runner-rs/src/browser/fill.rs`, `runner-rs/src/browser/launch.rs`, `runner-rs/src/worktrees.rs` (watchers) |
| Divergent WIP ref preservation & two-phase concurrent external mutation cleanup proof | `src/worktrees/wip_recovery.blood`, `src/worktree_actions.blood` | `tests/wip_cleanup_parity.py` | `runner-rs/src/worktrees.rs` (divergent WIP recovery, concurrent cleanup mutation guards) |
| Flight multi-form redaction, extended git/merge-abort telemetry, doctor sanitization & manifest range constraints | `src/commands/flight.blood`, `src/commands/record.blood`, `src/commands/diagnostics.blood`, `src/commands/commands_tests.blood`, `src/catalog/manifest.blood` | `tests/cli_manifest_parity.py` | `runner-rs/src/redact.rs`, `runner-rs/src/flight.rs`, `runner-rs/src/worktrees.rs` (`worktree_merge_aborted`), `runner-rs/src/harness_tools.rs` |

## Verification on GitHub Actions (`ubuntu-24.04` x64, Blood `0.0.25`)

No builds or Blood test runs are executed locally on macOS. On GitHub Actions after building `tico-runner`:

```sh
blood check
blood lint
blood test
python3 -B tests/provider_state_parity.py ./tico-runner
python3 -B tests/tool_dispatch_parity.py ./tico-runner
python3 -B tests/merge_tree_recovery.py ./tico-runner
python3 -B tests/services_teardown.py ./tico-runner
python3 -B tests/wip_cleanup_parity.py ./tico-runner
python3 -B tests/cli_manifest_parity.py ./tico-runner
python3 -B tests/storage_inventory.py --check-links
```
