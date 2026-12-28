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

A synthetic follower polls the loopback `runners/desired?kind=linux` endpoint (or `kind=mac`) when `synthetic.follow` is enabled. Successful replies supply accepted fields. Unavailable routes suppress the fields. The supported Codex quota case must include a typed usage limit, while the same failure on the older hub has only the legacy limited flag. A successful fallback cannot inherit the first provider's failure. The timing assertions check claim, admission, finish and gated warm state. When enabled, the CPU and memory readings are injected by the fixture. Running turn count and timestamps come from the runner. The saved completion remains the authority for retries.

The runner does not collect host-wide process data. The load fixture and the feature poll are distinct from the simulated updater state transitions. Model call counts and transcript sizes are not yet established for every host.
