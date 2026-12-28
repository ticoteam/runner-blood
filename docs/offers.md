# Heartbeat offers and managed behavior

On 2026-12-28 [the first comparison](https://github.com/ticoteam/runner-blood/actions/runs/52315839914/job/161797752781) at `e56c930` matched all six ordered arrays. The same job failed later in a separate ACP test. The [raw arrays](evidence/offer-arrays.json) preserve this pre-audit result.

[The hosted comparison](../tests/capability_offers.py) reads [the pinned list](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/lanes.rs) and resolves constants from the pinned modules without executing their code. It validates outgoing HTTP bodies, checks missing and extra names and requires exact order after applying the independent list of expected omissions. The first 35 positions below are the base list. The last six are appended when eligible, with burst last. Positions refer to the full list before filtering.

## Ubuntu x64 configurations

| Fixture | Pinned and observed before audit, first → next | Observed at `afc8edf` | Reason for the difference |
| --- | --- | --- | --- |
| Default | 36 → 36 | 22 → 22 | Ten unavailable actions and four account actions without a fixture |
| Login flag and a legacy assignment | 36 → 36 | 22 → 22 | Same exclusions. One legacy assignment prevents the computer login offer |
| Unanimous assignments, Chrome, plain probe and configured account sources | 39 → 41 | 29 → 31 | Ten unavailable actions. A synthetic server reply enables screen and confirms burst before the second POST |

[The filtered comparison](https://github.com/ticoteam/runner-blood/actions/runs/52317675768/job/161804052652) passed on 2026-12-28 with zero extra names and the exact expected omissions in [six captured requests](evidence/offer-gates.json). The older 0.6.458 contract retained 24 of 28 offers after one indexed or four bare refusals. The current length-limit control dropped two of 28. Later steps failed on browser readiness, registration and the grant fixture. These are distinct from the offer checks.

The [managed filter](../src/capabilities.blood) applies separately from transient ten-minute refusals. A server cannot re-enable a missing implementation by waiting. The full list remains in negotiation unit tests for positional and bare refusals. Managed tests exercise only the supported subset. Every action here is development-only. External vendors, installations and production relays are outside these tests.

| Position | Name | Managed gate at `afc8edf` | Action and limits |
| ---: | --- | --- | --- |
| 1 | `task_lanes_v2` | offered | [runner](#runner-actions) |
| 2 | `session_roots_v1` | offered | [provider](provider-offers.md) |
| 3 | `task_goals_v1` | offered | [provider](provider-offers.md) |
| 4 | `capacity_continue_v1` | offered | [provider](provider-offers.md) |
| 5 | `source_continue_v1` | offered | [provider](provider-offers.md) |
| 6 | `model_sign_out_v1` | login fixture | [account](account-offers.md) |
| 7 | `model_remove_v1` | login fixture | [account](account-offers.md) |
| 8 | `model_connect_v1` | login fixture | [account](account-offers.md) |
| 9 | `claude_login_v1` | withheld | [account](account-offers.md) |
| 10 | `turns_at_once_v1` | offered | [runner](#runner-actions) |
| 11 | `private_lanes_v1` | compatibility marker | [runner](#runner-actions) |
| 12 | `model_subscriptions_v1` | withheld | [account](account-offers.md) |
| 13 | `inbox_rewrites_v1` | offered | [job](job-offers.md) |
| 14 | `inbox_rewrites_v2` | offered | [job](job-offers.md) |
| 15 | `attempt_credentials_v1` | withheld | [account](account-offers.md) |
| 16 | `model_subscription_activation_v1` | withheld | [account](account-offers.md) |
| 17 | `browser_exit_v1` | withheld | [runner](#runner-actions) |
| 18 | `threads_v1` | offered | [provider](provider-offers.md) |
| 19 | `harness_allocation_v1` | offered | [provider](provider-offers.md) |
| 20 | `make_page` | offered | [provider](provider-offers.md) |
| 21 | `fork_session_v1` | offered | [provider](provider-offers.md) |
| 22 | `fresh_session_v1` | offered | [provider](provider-offers.md) |
| 23 | `plan_switch_resume_v1` | offered | [provider](provider-offers.md) |
| 24 | `voice_sessions_v1` | offered | [provider](provider-offers.md) |
| 25 | `push_hints_v1` | offered | [job](job-offers.md) |
| 26 | `voice_session_resume_v1` | offered | [provider](provider-offers.md) |
| 27 | `voice_inputs_v1` | offered | [provider](provider-offers.md) |
| 28 | `relay_hints_v1` | offered | [job](job-offers.md) |
| 29 | `model_exit_v1` | withheld | [account](account-offers.md) |
| 30 | `antigravity_plan_v1` | withheld | [account](account-offers.md) |
| 31 | `model_exit_claude_v1` | withheld | [account](account-offers.md) |
| 32 | `model_exit_codex_v1` | withheld | [account](account-offers.md) |
| 33 | `burst_preparation_v1` | offered | [job](job-offers.md) |
| 34 | `antigravity_acp_v1` | withheld | [provider](provider-offers.md) |
| 35 | `compute_jobs_v1` | Linux | [job](job-offers.md) |
| 36 | `screen_v1` | screen available | [runner](#runner-actions) |
| 37 | `browser_v1` | Chrome fixture | [runner](#runner-actions) |
| 38 | `plan_usage_v1` | refresh fixture | [account](account-offers.md) |
| 39 | `computer_logins_v1` | server flag and unanimous assignments | [account](account-offers.md) |
| 40 | `compute_jobs_v2` | Linux and plain probe | [job](job-offers.md) |
| 41 | `burst_lease_v1` | confirmed burst | [job](job-offers.md) |

## Runner actions

* `task_lanes_v2` sends the sorted, distinct busy lanes in [claims](../src/negotiation.blood). The scheduler binds sessions in claim order within each lane. [same_bot_lanes](../tests/admission.py) holds two fake processes for the same bot, races a third claim against the occupied first lane, then checks that it starts after settlement and resumes the first thread. [Worktree checks](../tests/bridge.py) separately exercise checkout conflicts.
* `turns_at_once_v1` uses the heartbeat limit for admission. [capacity_matrix](../tests/admission.py) checks managed queue depth, zero capacity, legacy starts, and a slot reserved for human work.
* The pin explicitly retains `private_lanes_v1` for compatibility and has no action keyed on it. [task_sessions](../tests/admission.py) checks audience, task, root and epoch isolation in SQLite independently.
* `browser_exit_v1` stays withheld. [browser_routes](../tests/bridge.py) tests per-bot route selection, explicit clearing, fixed synthetic destinations, malformed grants and single-use tickets through loopback POSTs. There is no forwarding tunnel.
* `screen_v1` is conditional on a synthetic display. [during_turn](../tests/bridge.py) observes display 121 on a running child and release on simulated update drain. It does not exercise a physical display.
* `browser_v1` is conditional on a configured browser fixture. [relay and gates](../tests/browser.py) test command execution, availability, deadlines, retry, profile order and refusal on synthetic forms. No external browser session runs.

## Execution record

[Optimized x64 at 838b7e4](https://github.com/ticoteam/runner-blood/actions/runs/52317248345/job/161802589286) passed the ACP roster, parked wake, plan-switch, page, root, push, managed importer, rewrite hint, voice restart and blocked call checks. This predates the offer filter, fresh-empty retention, same-bot collision and managed voice hint. Those tests have separate outcomes in the [engineering log](progress.md). Treat test names in the linked action tables as assertions to inspect, with verification limited to recorded successful steps.

## Managed probes after the first gate audit

[The managed Connect check](https://github.com/ticoteam/runner-blood/actions/runs/52319175959/job/161809195589) passed ten synthetic cases at `727b517`. That job still had a separate idle issue in the combined login and inbox case. Subsequent builds condition `antigravity_acp_v1` on an installed fixture and at least one locally accepted login with the check enabled. The separate plan offer remains withheld. [The managed browser test](../tests/channel.py) exercises a fixed WebSocket exchange with the local hub. The [same-bot and voice cases](https://github.com/ticoteam/runner-blood/actions/runs/52317922137/job/161804905232) passed on Ubuntu at `a1d1623`. The [browser grant cases](https://github.com/ticoteam/runner-blood/actions/runs/52318052407/job/161805363395) passed after requiring distinct POST keys.

[The optional Connect comparison](https://github.com/ticoteam/runner-blood/actions/runs/52321010076/job/161815501275)
at `ede617a` checked [eight observed requests](evidence/offer-connect.json).
The first three configurations retained the counts above. With Antigravity
installed in the fixture and a locally accepted Connect check enabled, the
fourth sent 30 offers and then 32. Only `antigravity_acp_v1` was added.
Nine names remain withheld, including the separate plan offer. The worker
also passed the managed ACP cases. Every offer stayed in pinned order.

## Account offers with active fixture processes

The [aac2f36 Ubuntu job](https://github.com/ticoteam/runner-blood/actions/runs/52344454626/job/161895840885) passed the ten observed heartbeat arrays in [offer-plans.json](evidence/offer-plans.json). That job failed separately in the Pi interruption fixture, corrected later. All arrays retained the exact expected order and contained zero extra names.

| Configuration | First | Next |
| --- | ---: | ---: |
| Default | 22 | 22 |
| Mixed login support | 22 | 22 |
| Login and refresh fixtures, browser and plain probe | 29 | 31 |
| Also installed ACP fixture with accepted local check | 30 | 32 |
| Also turn homes and Claude login fixture | 35 | 37 |

The final configuration adds `model_subscriptions_v1`, `attempt_credentials_v1`, `model_subscription_activation_v1`, `claude_login_v1` and `antigravity_plan_v1`. [Managed plan tests](account-offers.md) exercise revision selection, two-way shell fallback, process isolation and refusal. These fixtures carry numeric markers only. The second body also offers a configured display and confirmed burst lease. The three model exits and browser exit remain withheld. The [managed model exchange](services.md) accepts sequential synthetic requests. Concurrent calls within one turn remain unproved. [The browser child connection](browser.md#inherited-browser-connection) exercises just one inherited synthetic socket.
