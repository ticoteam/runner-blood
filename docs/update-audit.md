# Update follower follow-up, 2026-12-28

The four partial cases from [the lifecycle review](lifecycle-audit.md) correspond
to [the pinned follower](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/follow.rs)
and its [status cases](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner_support/tests/fixtures/update-status-cases.json).
The checks below live in `tests/lifecycle.py`. Coverage requires a hosted run on
the measured revision.

| Pinned test | Additional observations |
| --- | --- |
| `deferral_statuses_obey_the_due_and_claim_rules` | `update_deadlines` exercises the age and explicit deadline cases, claim decisions with and without work and clearing the pending timestamp. `deferral_reports` checks each deferred state and its error in the next loopback heartbeat. |
| `unfinished_drains_release_claims_on_the_short_schedule_and_reset_after_a_new_release` | `incomplete_drains` checks synthetic clock boundaries and planned drain suppression. `persistent_deferral` delays a real fixture turn, observes the saved 2, 5, 15, 30, 60 and 60 minute intervals and verifies claim availability after each restart. A new version gets two minutes again. |
| `a_checkout_without_a_drain_timeout_keeps_claims_closed_until_its_turns_finish` | `incomplete_drains` checks a zero timeout with both protocols. The legacy server keeps the initial 20 minute claim window. Both protocols block work after six hours or more, avoid recording a retry and launch when idle. |
| `a_docker_runner_holds_work_until_the_updater_reports_how_an_unsettled_update_ended` | `persistent_hold` runs separate processes against one temporary workspace. Uncertain, unreachable, empty and stale healthy replies keep claims closed. A rollback for the held target releases a queued turn. A malformed hold blocks work until removed. |

## State and boundaries

The loopback hub supplies `fixture_update` observations. The next heartbeat
reports the update state, target and a bounded error. Native retry intervals
use a monotonic clock while running. The private `fixture-update-status.json`
stores wall-clock deadlines so downtime counts against the interval. The test
moves only its own temporary timestamps into the past between retries.

An uncertain Docker outcome saves the named target in
`fixture-update-hold.json`. The runner restores that hold before admitting
work. Healthy, failed and rolled-back outcomes can resolve it only for the same
release. Failure to read or clear a saved hold keeps the runner closed.

The tests exercise process restarts and injected status transitions. They
do not invoke an installer, Docker, a live updater or a system supervisor.
They do not prove power-loss recovery, real container reconciliation or a
wall-clock jump during a retry window.
