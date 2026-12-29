# Core runner wire checks

On the trusted GitHub-hosted Ubuntu verification job, run `python3 tests/wire_contract.py "$RUNNER_TEMP/runner" "$RUNNER_TEMP/reference"` after fetching the [public pin](https://github.com/ticoteam/tico/tree/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/contracts/runner) into a bare repository. The test reads JSON blobs directly at that commit. It executes only the Blood runner and local synthetic peers. An absent reference or a mismatch fails the step.

## What the test compares

* `requests.json` defines request objects. `wire.json` supplies routes, methods, response objects, errors and event-stream frames. The check reads all 21 root fixtures, including the 422 example with an extra field. Removing just that field must give a valid request. Error answers must satisfy the error envelope.
* `tests/wire_parts/schema.py` implements the subset of schema rules in the pin. It distinguishes missing properties from explicit nulls and booleans from integers. It checks closed objects, maps, arrays, bounds, patterns, references, alternatives, constants and enums. Only explicitly open enums accept new strings. The tests include malformed input, duplicate keys and invalid nested events. These rejection controls exercise the checker. They do not establish that the runner rejects every malformed reply.
* A loopback hub validates actual requests and its own replies for heartbeat, claim, start-place, started, events, renew and complete. The eighth path is the runner event stream. The test checks POST keys, ordered event sequence numbers, completion sequence and agreement with the synced SQLite receipt. The stream sends ready and work frames with split writes. A malformed frame after work must leave the reconnect cursor at the previous valid event.

| Synthetic execution | Observable assertion |
| --- | --- |
| Managed Codex | Initial reservation precedes process allocation. A 409 start wait triggers another reservation with allocation set. The same single child receives no input before admission succeeds. |
| Claude Code with and without a claim grant | Preparation leaves the allocation flag absent. The granted path skips the reservation request. Simulated launch failure after the start acknowledgement falls back to Pi without another admission. |
| Pi at a usage limit | A named Codex fallback completes the same attempt. Token totals include both providers. The completion omits the held-primary and default-fallback limit flags. |
| Waiting Pi | A renewal carries the stop instruction. The runner interrupts the turn and saves the final receipt. |

The process marker file contains only harness names and stage labels. CI diagnostics identify the scenario and failed schema rule without printing requests, replies or provider text. Process fixtures and SQLite state live in private temporary directories.

The pin also declares the gated browser-command endpoint outside the core turn sequence. The [browser peer](browser.md) exercises that endpoint separately. Released-server compatibility and the meaning of arbitrary payload fields that the pin leaves open remain unverified. Assignment, skill and input-poll replies are synthetic support routes. A successful run covers these scenarios only. See the [coverage ledger](reference.md) for revision-specific evidence.

## Optional receipt fields

A synthetic follower polls the loopback `runners/desired?kind=linux` endpoint (or `kind=mac`) when `synthetic.follow` is enabled. Successful replies supply accepted fields. Before the first success, unavailable routes leave the fields disabled. The supported Codex quota case must include a typed usage limit, while the same failure on the older hub has only the legacy limited flag. A successful fallback cannot inherit the first provider's failure. The timing assertions check claim, admission, finish and gated warm state. When enabled, the CPU and memory readings are injected by the fixture. Running turn count and timestamps come from the runner. The saved completion remains the authority for retries.

The runner does not collect host-wide process data. The load fixture and the feature poll are distinct from the simulated updater state transitions. Model call counts and transcript sizes are not yet established for every host.

## Discovery during a turn

[The hosted negotiation step](https://github.com/ticoteam/runner-blood/actions/runs/52353565428/job/161927132651) passed 23 [loopback cases](../tests/receipt_changes.py) in 61 seconds. Each holds a live synthetic Codex turn at a limit. A successful desired response can turn `limit_resets_at` and `run_failure` on or off separately before the provider finishes. An absent or non-Boolean feature does not enable a field. A 503, 404 or 405 preserves the previous successful answer. Without such an answer neither field is offered. The original behavior incorrectly withdrew flags on 404 and 405.

After the first completion the fake hub changes its answer again. It withholds acceptance through at least two retries, including two SIGKILL and restart cases. Each requires identical request bytes and key, one accepted result, the exact reset timestamp and failure object when offered, and a synced SQLite receipt. The test uses `synthetic.follow_ms` of 50 for accelerated discovery. A control kept the default 60 seconds and observed just one read during a 1.5 s hold. [Later verification at 00cc3a6](https://github.com/ticoteam/runner-blood/actions/runs/52362335951/job/161957207005) covered 25 discovery cases and 13 more with a synthetic Claude peer. The latter merge spent windows across turns, replace readings by window, exclude stale and model-specific values, and check held primaries, fallback and resend. Antigravity merges have native tests only. A gateway reset and literal null discovery replies remain open.

[The Codex time cases at dd34711](https://github.com/ticoteam/runner-blood/actions/runs/52364187300/job/161963539239) extend the same step to 47 scenarios. When there is no usable reading, a limited Codex turn can report the minute after a local time in its failure text. The host supplies only zone offsets. Blood chooses the date at failure, checks that the reset is still ahead at settlement, takes the later occurrence of a repeated hour and rejects skipped hours. The managed trials set synthetic POSIX time zones, retry a refused receipt and require identical bytes. A native test crosses midnight. Multiple offset changes within two days, wall-clock corrections during a turn and dates beyond 2261 are unverified.

At [094a486](https://github.com/ticoteam/runner-blood/actions/runs/52357005929/job/161938967725) all 25 cases passed in 65 seconds. Initial discovery still precedes admission. Subsequent discovery runs on a separate cancellable transfer, so a pending reply cannot stop completion. The new test holds the refresh open until it receives the first completion, requiring that to happen in under 1.75 seconds against a two-second HTTP deadline. The other new case exceeds the ordinary 64 KiB asynchronous reply buffer and checks that the accepted fields survive. Discovery retains its two-million-byte response allowance.
