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
| `login`, `logout`, `begin_login`, `observe`, `verdict`, `cancel` | Stage sign-in, sign-out, account switch or side connection. A failed switch preserves the prior account. A completed flow increments a probe request counter. An old login ID cannot apply a verdict. The fake CLI sends categorical observations only. |
| `usage`, `refresh`, `report` | Store weekly, five-hour and optional model usage. Gate origin, attempt and model fields by report flags. Parse Codex rate-limit replies, Claude seven-day utilization events and Antigravity Gemini buckets. Respect the ten-minute cooldown per Antigravity fixture profile. |
| `hold`, `release`, `publish`, `wait`, `remove` | A host holds one plan per runtime. The latest revision number circulates among holders. Last release drops that number. A refusal keeps the prior revision. Removal waits for release and requires a verified observation. |
| `reject`, `grants` | Apply five-minute computer or Pi bot refusals. A changed bot grant revision clears its refusal. |

The same operation list under `synthetic.accounts` can supply sign-in states to `login status`, `profile login`, `doctor` and the heartbeat. Those paths receive status words only. `tests/commands.py` checks readiness after refusal and recheck, isolation of a separate profile, and omission of the fixture address in the output.

A separate `homes` array of at most 512 actions operates on private, guarded `subscription-fixture/slot-*` folders. Only synthetic numeric revisions are written. Each host can hold one plan per runtime. A shared Codex marker survives until the last host releases it. External mode keeps sessions alone. Attempt-only mode cannot be retained. Claude and Antigravity hosts have separate directories. A retained Claude directory receives updates until release. Antigravity slot names and conversation associations are metadata only. Reopening this fixture clears abandoned markers and keeps the session directory. It rejects symlinked homes. No marker is usable as provider configuration.

These tests cover deterministic interleavings. They leave actual provider subprocess execution, terminal parsing, IPC, credential storage, identity switching at OS level, handoff of private files, concurrent host notification, profile migration, real subscription synchronization and login cache survival across restarts unproved. Plan revisions replace secrets in the fixture. No live accounts or keychain actions are permitted.
