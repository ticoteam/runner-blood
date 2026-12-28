# Runner assertion audit, 2026-12-28

I reviewed the 14 links in `tests/runner_coverage.json` against the individual assertions in [the pinned runner](https://github.com/ticoteam/tico/tree/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src). Two links return to partial coverage. The other twelve require a passing result for the named step at the revision measured. This review is static and records no test pass.

## Partial cases in lanes.rs

* `task_turns_get_their_own_lane` also checks capability selection. The lane tests cover explicit task lanes, private tasks and shared chat. The fixture lacks the complete capability list, including indexed capacity and source continuation, subscription activation and the distinct sign-out and remove offers.
* `the_runner_offers_a_fresh_session_and_an_older_server_drops_only_that` also checks the complete newest-first rollback order. The admission fixture checks indexed removal of the fresh-session offer and bare rejection of the newest supported offer. It cannot establish the full sequence from compute jobs through inbox rewrites, model exits, voice and other capabilities to fresh sessions.

## Retained evidence

| Area | Assertions required |
| --- | --- |
| Capability paths | `refusal_paths` preserves all offers after a refusal nested under a bot named capabilities, checks a mixed rejection with a genuine index, then checks root and bare refusals. |
| Claims and start places | `optional_fields` compares entire heartbeat retries after removing only refused fields. `fallback` checks the legacy retry and return to lane claims. `replay` changes start negotiation between a 503 and its replay, then requires a new key and body on the next claim. |
| Shutdown | `replay` triggers opted-in SIGTERM while the claim is uncertain, refuses the planned drain field once, compares the retried event and requires a yielded completion without launching. |
| Capacity | `capacity_matrix` holds fake providers through two polls and counts both claims and starts for managed, unmanaged, one-slot and paused cases. `people_first` checks start order and the human response. |
| Start pressure | `pressure`, `pressure_and_lease` and `platform_pressure` test wait fallback, preservation of existing work, reuse of a waiting turn’s place, memory and PSI hysteresis, and unqualified macOS grant requests. These use injected platform samples. |
| Session boundaries | `task_sessions` inspects saved session keys and epoch scopes for private, public, legacy, nested and stateless cases. The conversation unit tests distinguish stateless chats from persistent tasks independently of key selection. |

These tests use a loopback hub, temporary SQLite state and synthetic providers. They do not measure host memory pressure, real provider behavior or unadvertised integrations.

## Follow-up to the initial audit

The [capability tests](../src/capabilities.blood) now exercise task lanes
with the older-capability examples, both continuation positions, and the
full rollback sequence through fresh and fork. The [field tests](../src/heartbeat_fields.blood)
distinguish an absent field from an explicit null and cover nested holds.
The [mixed POST test](../tests/worktrees.py) compares full retry bodies
and a subsequent newly built report. The workflow outcome for each row
still controls its ledger status.

The [lease regression](storage.md) exercises an ordinary durable append
blocked over one renewal, plus two due renewals with a longer fixture
timeout. A stop response still requires the scheduler to run. A stall
beyond the last established deadline is outside this evidence. The worker
cannot interpret a shortened lease while the scheduler is stalled.
