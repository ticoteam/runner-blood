# Managed account offers

Review of the public runner at `c4cf6bd11319fd042c6d2156ad8bdc991ba35327`, 2026-12-28. The offer list comes from
`runner-rs/src/lanes.rs`. A wire offer or its rollback test in `src/capabilities.blood` does not demonstrate
that a claimed turn implements the corresponding behavior. The evidence
below names test cases for hosted verification. All observations use
synthetic data and private loopback hubs.

| Offer | Pinned behavior | Blood path and direct checks | Remaining gap and recommended gate |
| --- | --- | --- | --- |
| `model_sign_out_v1` | `login.rs` records the computer's sign-out and runs the selected CLI. | `account_bridge.blood` polls `runner-logins`. `accounts/managed.blood` drives `flow.blood`, retries a report and triggers readiness. `account_offers.py::sign_out` checks deduplication, retry and the transition to missing. | Fixture verdicts and in-memory effects only. Require the login fixture. |
| `model_remove_v1` | `login.rs` requires a named profile, a finishing acknowledgement and verification before removing it. | `account_offers.py::confirmation` exercises refusal and acceptance, with `accounts.py::remove_profile` testing sibling retention and active holds separately. | No persistent deletion. Require the login fixture. |
| `model_connect_v1` | `login.rs::send_captured` separately posts a subscription with a stable Connect key. | `account_offers.py::connect` checks one retried save, the terminal report, failed Connect trace refusal and concurrent work. | Only a constant marker is sent. Require the login fixture. |
| `claude_login_v1` | `claude_login.rs` and `model_subscriptions.rs` handle Claude's per-turn login, refresh and usage. | `account_offers.py::connect` accepts an explicit synthetic full-login outcome. `accounts.py::subscription_homes` exercises independent revision slots. | Missing managed file delivery, refresh and rotation. Withhold for full execution. |
| `model_subscriptions_v1` | `env.rs` and `model_subscriptions.rs` select and install the current runtime's subscription, release it and send updated logins back. | `providers/session_cost.blood::profile_identity` and `pool.blood` bind synthetic processes. `providers/offers.py::plans` changes Claude plan twice while resuming the same thread. `providers/windows.blood` tests active-plan attribution. | No managed materialization or send-back. Limit to metadata fixtures. |
| `model_subscription_activation_v1` | `execute/turn.rs` and `model_subscriptions.rs::activate` retrieve a pending fallback just before launch, requiring explicit activation and matching id and runtime. | `account_fence.blood` queries `credential-runtime?subscription_runtime=…` on selection. `account_fence.py::activation` checks no premature request, missing confirmation, wrong plan/runtime, exit routing, conflict and successful Antigravity fallback. | Synthetic positive revision replaces the delivered login. Limit to metadata fixtures. |
| `attempt_credentials_v1` | `env.rs::attempt_subscription` matches the first agent payer and `environment_from` checks an optional Codex shell. | `account_fence.py::payer` checks the four matching fields, source, order, omitted payer and shell mismatch. `storage/attempt.blood` strips the attempt credential before recording. | Only non-secret metadata reaches the fixture. Limit to metadata fixtures. |
| `model_exit_v1` | `env.rs::model_exit_entry` finds `subscriptions[].delivery`. `runner.rs` negotiates sharing and `model_exit.rs` routes the turn. | `account_fence.py::routed` covers both nested and direct markers. `catalog/held.blood`, `pool.blood` and `providers/windows.blood` exclude direct execution, reuse or attribution. | Withhold the offer. An opt-in [managed fixture](services.md#managed-synthetic-model-traffic) carries sequential requests over an inherited socket. |
| `model_exit_claude_v1` | `env.rs` selects Claude's isolated proxy configuration. | `account_fence.py::routed` blocks a Claude claim. `services.py::model_requests` and `model_transport` exercise route and transport decisions separately. | Sequential synthetic exchanges with the loopback hub. No provider connection. Withhold the offer. |
| `model_exit_codex_v1` | `env.rs` selects Codex routing and excludes competing configuration. | `account_fence.py::routed` blocks Codex even when the primary is held. `services.py::model_requests` checks response and compact routes separately. | Sequential synthetic exchanges with the loopback hub. No provider connection. Withhold the offer. |
| `antigravity_plan_v1` | `model_subscriptions.rs` handles Connect, install and Antigravity turn homes. | `account_offers.py::connect` covers a failed Connect. `account_fence.py::activation` launches the fake ACP peer after matching metadata. | Managed per-turn installation and refresh absent. Withhold for full execution. |
| `plan_usage_v1` | `subscription_refresh.rs::poll` reads one request, reports a plan week or a profile week and retains retryable reports. | `accounts/refresh.blood` parses local observations. `account_offers.py::plan_usage` checks the first work item, last valid Claude week, Codex saturation, missing source, no default profile, retained 503 and terminal 404/409/422. | No provider probe. Require the refresh fixture. |
| `computer_logins_v1` | `runner.rs::computer_logins_for` requires the server feature and all candidate bots to agree. | `capabilities.blood` and `commands/selection.blood` select the login for the readiness probe. `account_offers.py::shared_login_selection` contrasts unanimous and mixed assignments with conflicting account states. | Server support is a synthetic configuration flag. Retain the joint condition and require probe data. |

## Fixture boundaries

`synthetic.account_offers.logins` maps work ids to local outcomes.
`synthetic.accounts.operations` seeds the ledger. Polling ignores unsafe
path components and handles up to 64 sessions. A server response never
provides an executable, sign-in URL, code or CLI output. A successful
finishing report must receive explicit confirmation. An unconfirmed
response cancels immediately in this fixture. The reference also has a
confirmation deadline. No interactive prompt or live keychain is tested.

`synthetic.account_offers.refreshes` supplies `plans` by subscription id
and `profiles` by registered name. Refreshes have a separate asynchronous
transfer from the login queue. The fixture clock starts at the last seeded
operation or Unix second 1800000000. The tests use short retry delays.
No real account, plan, relay or external vendor is contacted. The reference
uses an attempt-scoped client for activation. Here the only client is the
numeric loopback fixture client.

## Managed synthetic plan iteration

At [fb76515](https://github.com/ticoteam/runner-blood/actions/runs/52342063381/job/161887668644) the following checks passed on standard Ubuntu x64. These supersede the corresponding earlier gate notes above.

* [Plan selection](../tests/account_fence.py) activates only the selected fallback. With `synthetic.account_offers.turn_homes` enabled, the chosen fake process reads a decimal revision from a private directory. The Codex and Antigravity children observed 2 and 4 respectively. Invalid metadata did not produce a successful turn. Disabling this option preserves the original metadata-only fixture.
* [Antigravity](../tests/agy_plan.py) requires the ACP check, an installed fixture and turn homes for the plan offer. The fake CLI preserved its process across two turns at the same revision, started a new process after a revision change and again on plan switch. The conversation survived a restart, separate from the personal session. The test also covers Pi fallback and refusal of a redirected conversation folder. The persistent synthetic history contains a counter. There is no external installation.
* [Claude](../tests/claude_login.py) requires the local Claude fixture plus turn homes. The refresh poll saw the oldest revision of two active copies. The fake process reported rotation of both synthetic fields, and both turn markers changed. One 503 forced a result retry. A stale reply invalidated the reported revision, then the next poll corrected both copies. A separate process death after saving a result required one report on restart without repeating the child. The private result marker contains no account payload. The test covers a child timeout and usage/reset projections. A [later check](https://github.com/ticoteam/runner-blood/actions/runs/52349967111) kills the runner before any result. On restart only a bound scratch folder with a lone private proof counts as a successful synthetic rotation. Replaced and linked folders are left alone. Parked Claude revisions and real authentication remain outside the test.

All managed home tests use synthetic numeric values only. A directory is eligible for cleanup while the runner still knows its identity, after its final active and parked holders go away. Unknown directories, invalid markers and foreign links are retained for review.

At [5d2f10f](https://github.com/ticoteam/runner-blood/actions/runs/52345858224/job/161900655308), [paired plan checks](../tests/plan_rotation.py) preserved the same synthetic Codex directory moving from shell to primary and from primary to shell. A second local change superseded the first. Only the final integer revision was reported. API and external markers were excluded. Invalid synthetic payloads were refused before launch and the sentinel was absent from a SQLite dump. Stored claim JSON now contains only bounded identifiers, recovery repository names and typed scheduling metadata. Reading older full payloads remains supported. Consumers needing arbitrary historical claim bodies cannot reconstruct them from new receipts. This restriction is separate from the schema and expression-index checks.

The [be71244 account checks](https://github.com/ticoteam/runner-blood/actions/runs/52353565428/job/161927132651) exercised both providers. A Codex refresh records the scratch identity before launch, with a provider-specific marker name. SIGKILL before a result, SIGINT, a refused upload, a preexisting durable result and linked or replaced entries each have restart controls. Only the synthetic empty private proof can show that a disconnected child rotated its fixture. The runner never opens an account file. These tests assume the child has stopped before a subsequent runner recovers its working record. An unbound home or foreign evidence is retained.

The [5351a04 Codex check](https://github.com/ticoteam/runner-blood/actions/runs/52355003889/job/161932077917) added live timeout, EOF and RPC failure. Only after the fake writer is reaped can a private proof in the original bound folder establish rotation. A missing proof cannot do so. An explicit mismatch fails even with a proof. Live Claude timeout still fails without checking for a rotated file.

### Antigravity usage and interrupted turn homes

The opt-in [usage process test](../tests/agy_usage.py) at [e48977b](https://github.com/ticoteam/runner-blood/actions/runs/52356734423/job/161938043045) passed on Ubuntu x64. Add an `agy_usage` object alongside `turn_homes: true` in synthetic account offers. After a turn, a separate fake command reads a disposable home. Its only input is an inert revision marker in either of two layouts. Both HOME and USERPROFILE mean the working directory. The fixed PATH and clean child environment omit the unrelated sign-in variables supplied to the runner. The test checks plan and attempt attribution, ten-minute suppression, disabled buckets, empty and error replies, and deadline cleanup including the process the reader started.

Crash recovery handles two separate directories. A usage scratch record permits removal of that private scratch folder. The provider turn home has a separate binding to its name, directory identity and original revision file. At startup the runner removes only its own unchanged revision and the empty directory. The test preserves an unrecorded directory, a changed revision, a replacement, a draft and a linked record. A crash before recording can leave a folder, and a locally changed revision is left for inspection. This does not reconcile a changed revision after process death.

[Hosted macOS ARM and Ubuntu x64](https://github.com/ticoteam/runner-blood/actions/runs/52359205431) passed the usage fixture at a06bd7d. On macOS the system Python launcher can write a bytecode cache and add environment fields after exec. The fixture uses `-B` and compares the entire observed environment against a second clean launch with the same ten synthetic values, excluding the system text encoding field. The explicit checks for unrelated inputs still run. Only counts appear in the log.

### Lost reply from a synthetic Codex refresh

[At 82675c7](https://github.com/ticoteam/runner-blood/actions/runs/52363700517/job/161961922298) the fake refresh peer could stop as early as initialization. After stopping the writer the runner checked for one empty private `rotated` file with the same bound scratch directory on either side of the check. Truncated or inconclusive replies can recover. An explicit mismatch or unchanged pair still wins, including a final denial without a newline. Replacing the working marker with a link, changing the directory, writing content or allowing broader access cannot prove a rotation. The fixture never stores actual account material. A denial still waiting in the pipe at timeout and substitution between individual filesystem checks remain unproved.
