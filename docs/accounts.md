# Account fixtures

`runner accounts` reads one JSON object on stdin. Its `operations` array contains at most 4,096 actions in order. Each result is a snapshot after that action. The process holds its account ledger in memory, exclusively for synthetic data. No step runs a provider or opens a login file. Use `python3 tests/accounts.py "$BINARY"` in the trusted hosted workflow for the protocol examples. The [assertion map](../tests/storage_coverage.json) records which parts of the pinned cases each test addresses.

```json
{
  "operations": [
    {"op":"login","reply":{"account":{"type":"chatgpt","email":"demo@example.invalid","planType":"plus"}}},
    {"op":"start_read"},
    {"op":"logout"},
    {"op":"read","generation":1,"reply":{"account":{"type":"apiKey"}}}
  ]
}
```

The last reply is stale. A completed login or logout invalidates the previous generation. Each profile and runtime has its own account. Time is synthetic Unix seconds, starting at 1800000000 unless supplied in the first action. Elapsed time cannot move backward. Only synthetic addresses under `example.invalid` are accepted. Inputs must contain no personal information or credentials.

| Operations | Behavior and limits |
| --- | --- |
| `start_read`, `read`, `plan` | Suppress simultaneous reads and throttle successful or failed checks for ten minutes. A plan update preserves the last check time. Changing account discards old windows. |
| `login`, `logout`, `begin_login`, `observe`, `verdict`, `cancel`, `ack_login`, `save` | A direct account observation invalidates older staged reports. A switch requires confirmation before replacing the account. Connect saves and report acknowledgements have independent retry behavior. Finishing a flow requests a probe. Acknowledging a final report requests a heartbeat. |
| `usage`, `refresh`, `report` | Store weekly, five-hour and optional model usage. Gate origin, attempt and model fields by report flags. Parse Codex rate-limit replies, Claude seven-day utilization events and Antigravity Gemini buckets. Respect the ten-minute cooldown per Antigravity fixture profile. |
| `hold`, `release`, `publish`, `wait`, `remove` | A host holds one plan per runtime. The latest revision number circulates among holders. Last release drops that number. A refusal keeps the prior revision. Removal waits for release and requires a verified observation. |
| `reject`, `grants` | Apply five-minute computer or Pi bot refusals. A changed bot grant revision clears its refusal. |

The same operation list under `synthetic.accounts` can supply sign-in states to `login status`, `profile login`, `doctor` and the heartbeat. Those paths receive status words only. `tests/commands.py` checks readiness after refusal and recheck, isolation of a separate profile, and omission of the fixture address in the output.

## Login lifecycle audit, 2026-12-28

The [pinned login flow](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/login.rs)
and its [tests](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/login_tests.rs)
use actual provider and server boundaries. The accounts fixture injects the
decisions at those boundaries. All cases below depend on hosted execution.

| Pinned behavior | Direct observations in `tests/accounts.py` | Remaining gap |
| --- | --- | --- |
| `login.rs:665–699,1688,1822–1837` | `agy_hints` keeps a Connect active after 30 seconds, issues one hint after 90 silent seconds and another after 30 seconds from first output without a link. A prompt clears the hint. Connect expires at 300 seconds, ordinary sign-in at 900. | Synthetic time and observations only. No model session check. |
| `oauth_retry_waits_for_the_blocked_state` | `flows` distinguishes partial and unrelated prompts, then rejects an explicitly blocked Connect with categorical reasons. | Terminal redraws, pasted data and raw error text are outside the fixture. |
| `connect_captures_the_result_and_leaves_the_computers_own_login` | `connect_results` retries a temporary save failure, accepts a final result once, suppresses a refused diagnostic trace, and preserves the original generation, identity and weekly usage. | No captured value, real trace, HTTP request or credential exchange. |
| `sign_out_and_switch_account_on_the_computers_own_codex_login` | `switch_results` checks that a staged replacement survives a failed report, commits only on verified confirmation and leaves the prior account intact after cancellation, failed verification or a 30-second confirmation timeout. `sign_out` checks a stuck logout, an unverified result, confirmed sign-out and clearing the explicit sign-out mark. | File adoption, keychain operations and rollback of actual files remain unproved. |
| `remove_waits_for_tico_runs_alone_on_the_subscription_and_keeps_a_login_it_cannot_check` | `remove_profile` checks conflicting runtimes, a new holder before confirmation, preservation of an unchecked sibling, removal after verified sign-out, and default or shared profile protection. | The registration is logical. No directory is deleted. |
| `a_finished_login_asks_for_a_probe_whatever_the_verdict` | `sign_out` compares the request counter immediately before and after both failed and successful logout. | The counter does not invoke a provider. |

For a switch, submit `begin_login` with `action` set to `switch`, then
`verdict` with the returned `login_id`, `accepted` true and a synthetic
`reply`. The old account stays visible until `ack_login` with that ID,
`status` 200, `server_state` set to `finishing` and `verified` true.
Named removal starts directly in `finishing`. A Connect consumes a
`save` result with `server_state` set to `done` before its final
acknowledgement. Only the fixed phase and a Boolean trace indicator are
reported. The older standalone `remove` operation exercises plan holder
and verification checks only. Use `begin_login` for named profiles.

A separate `homes` array of at most 512 actions operates on private, guarded `subscription-fixture/slot-*` folders. Only synthetic numeric revisions are written. Each host can hold one plan per runtime. A shared Codex marker survives until the last host releases it. External mode keeps sessions alone. Attempt-only mode cannot be retained. Claude and Antigravity hosts have separate directories. A retained Claude directory receives updates until release. Antigravity slot names and conversation associations are metadata only. Reopening this fixture clears abandoned markers and keeps the session directory. It rejects symlinked homes. No marker is usable as provider configuration.

These tests cover deterministic interleavings. They leave actual provider subprocess execution, terminal parsing, IPC, credential storage, identity switching at OS level, handoff of private files, concurrent host notification, profile migration, real subscription synchronization and login cache survival across restarts unproved. Plan revisions replace secrets in the fixture. No live accounts or keychain actions are permitted.
