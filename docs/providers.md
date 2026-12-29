# Provider protocol coverage

The [pinned host contracts](https://github.com/ticoteam/tico/tree/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/hosts) describe the process boundary. The implementation in `src/providers/` is independent Blood code. The runner owns child pipes, process lifetime, durable sessions and hub deliveries. The provider module accepts one complete JSON line at a time. A session holds the confirmed provider ID separately from the attempt ID. A batch returns ordered outbound lines, ordered events, close and termination requests. The scheduler advances deadlines with a monotonic time in milliseconds.

## Verification

The [capacity scenarios](../tests/providers/continuation.py) restart the runner against the same isolated database. The fake Claude process checks the resume argument, and the fake ACP peer checks the exact session and rejects a fresh prompt after a strict resume fails. The second busy ACP response follows another tool call on the resumed thread. These cases cover main-chat session bindings. A named profile, isolated worktree and a computer shutdown before terminal settlement still need the corresponding end-to-end handoff checks.

[Run 52285681699](https://github.com/ticoteam/runner-blood/actions/runs/52285681699) passed the initial eight synthetic trace cases and the native tests on revision `4b0d897`. [Run 52289156095](https://github.com/ticoteam/runner-blood/actions/runs/52289156095) passed expanded replay, process, steering, fallback, voice and context tests on `8ef4d9e`. Later additions to the same files need their own revision-specific result. A protocol trace tests the handler. A process test also exercises the native pipes, lifecycle, storage and loopback hub. The [assertion map](../tests/providers/coverage.json) describes how much each replacement checks. Use the hosted inventory's step status for the observed result.

| Reference family | Blood path | Independent checks and remaining limits |
| --- | --- | --- |
| Codex app-server | `codex.blood`, `requests.blood`, `control.blood`, `terminals.blood` | Handshake, app-server requests, thread creation and resume, duplicate completion, transient retry budget, child attribution, usage increments, steering and stop. Open root shell commands trigger paginated terminal checks before the final event. A failed check prevents reuse. Tracking a child thread's earlier tool across multiple turns and pausing unattended goals remain open. |
| Claude Code stream JSON | `claude.blood`, `resident.blood`, `usage.blood` | Partial output, duplicate blocks, task notifications, session confirmation, multi-turn compaction, interruption and rate reports. Reuse requires an exact prompt echo, no remaining calls and a process group containing only the fake provider. Changes to real provider transcripts, CLI binaries and sign-in files are outside the fixture. |
| Antigravity ACP | `antigravity.blood`, `acp_model.blood`, `acp_listing.blood`, `acp_hold.blood`, `acp_sessions.blood`, `acp_recovery.blood`, `acp_children.blood`, `acp_wake.blood` | Synthetic initialization, authentication, grouped model options, model listings, legacy IDs, permissions, steers, quota answers, lost answers and post-prompt commands. A non-daemon command can keep the turn open for a later reply. Schedules and active children can hold a turn. Detached replies can wake the original attempt. |
| Pi RPC | `pi.blood`, `context_limits.blood` | Prompt and abort responses, manual compaction, unread queue handoff, in-process effort changes, per-request cache counts, cancelled dialogs, tool boundaries, eleven Gateway refusal codes and a cut-off reply. The legacy event stream ends at agent end. RPC waits for settlement. The fixture stages local compaction settings and Gateway model metadata. Production relays, MCP configuration and detailed edge error parsing remain open. |
| Shared event semantics | `session.blood`, `usage.blood`, `tool_metadata.blood` | Turn identity, process exits, status, message, delta, tool, rate, token and terminal events. Shell display metadata is a conservative subset. Never use it to decide whether a shell command is safe to execute. Failed-command capture and full redaction coverage remain open. |
| Replaying the boundary | `replay.blood`, `tests/providers/replay.py` | Newly authored traces for each named upstream replay scenario family, plus Pi and Antigravity. The deliberately wrong initializer must fail comparison. These tests do not establish byte-for-byte parity with recordings of real accounts. |
| Process and session reuse | `tests/providers/process.py`, `tests/providers/fake-provider`, `tests/integration.py` | A fresh process, two turns in one runner, then another runner using the same isolated SQLite file. Codex and ACP must reuse the process for the second turn. Claude exercises both a cold resume without a prompt echo and a warm handoff with lease rotation. Pi has separate idle, concurrent, failed delivery, restart, crash, steering, stop and lease-loss tests. |
| Steering receipts | `steering.blood`, `control.blood` | Successful enqueue is recorded separately from confirmed input. Codex requires the matching user item on the parent thread. Claude requires its echoed UUID. Pi and ACP use matching responses. An interrupted turn refuses outstanding IDs. Receipts arriving on a different process remain unproved. |
| Calls | `voice.blood`, `tests/providers/voice.py` | Codex and Claude each run a primer, streamed questions and a revoked question. The hub receives only call-scoped text and final answers with timings. A second Claude test forces a context restart and an interrupt timeout. No actual microphone, speaker or call service is used. |
| Goal control | `goal_scope.blood`, `goal_limit.blood`, `goals.blood`, `requests.blood`, `tests/providers/goals.py` | The runner verifies the goal ID and revision before dispatch and before polling for inputs. Codex can run multiple native turns on one lease. Claude queues an ordinary prompt behind the goal and treats a waiting line as a pause. The budget counts 30 Claude judgements or 100 Codex continuations until a person replies. Native transcript polling, stale clear reconciliation and autonomous work while parked remain open. |

A goal lookup that fails permanently ends the attempt. The development runner bounds retryable lookup failures at three and waits up to 30 seconds for a Codex continuation or terminal decision. Those two bounds are local safeguards. A pause waits up to 30 seconds for its interrupt before trying a native clear. Clear echoes never become user messages. The pause note uses the most recent short, safe reason from the current turn. Carrying a previous attempt’s explanation through an empty judgement and processing buffered goal output after a lost lease remain unverified.

The independent Pi and ACP cases in [replay.py](../tests/providers/replay.py) check exact write positions. During manual Pi compaction, an earlier agent settlement cannot end the command. The peer must still receive the extension dialog cancellation before its summary. Another case checks the two writes needed to consume queued steering and follow-up text. ACP cases test late resume responses, an account refusal, grouped legacy model selection, a quoted quota warning split into two deltas, a tool reported only through an update, and truncated responses without a final message. These checks use synthetic protocol messages only.

## Provider usage and handoff

At `8589f75` the hosted process checks passed on Linux and macOS. The retained Claude fixture verifies a blank lease between turns and a new attempt marker on the same process. Output before the second prompt's UUID echo is ignored and disqualifies that child from further reuse. A wrong session or a missing echo fails the handoff. The synthetic cost ledger stores only the reported balance and model token counts. A resumed child can load a matching snapshot once. The next confirmed successful result replaces it. A crash, an unknown baseline or a shrinking total leaves the price unknown. A fork reads its parent's snapshot without consuming it. A separate replay spawn has no external transcript cost record.

The scheduler collects usage for explicitly billed synthetic subscription turns. It keeps the five-hour, weekly and model-specific weekly readings separately in memory. A negotiated heartbeat controls model weeks, subscription IDs and attempt attribution. A model-only Codex snapshot leaves the plan unchanged. Local readiness tests cover profile sign-out and invalid readings. Live account lookups, deliveries, refreshes and server rollback after a rejected model-week report remain outside this test.

### Context limits and compaction

The hosted process checks at `49cab26` and `b411f37` covered the initial three-turn Claude and Pi compaction cases. A successful `compact_first` sends the saved session's summary command before the new prompt. Pi keeps the same child. Claude closes the summary child, discards its remaining output and resumes the saved ID in a new child. Summary token events count toward the lease's usage. Summary text stays out of the answer. A server advertising `run_session` receives `session.kind`, `session.why` and `session.detail`. The resumed and compacted marker belongs only to the turn that requested it.

Additional cases in [the process suite](../tests/providers/process.py) exercise a rejected Codex compaction, replacement of the saved session and its next resume. The runner projects fixed error categories into session details to avoid forwarding arbitrary provider diagnostics. It omits session reports from voice calls, lost continuations and unstarted attempts.

The effective `compact_at` comes from the chosen primary or fallback configuration. Codex receives the setting on its thread request. Claude gets a numeric environment value only when the setting is positive. The synthetic Pi Gateway reads generated model limits and compaction settings in a checked local folder. Its model endpoint is restricted to loopback. An OpenRouter fixture starts with empty settings. The host fingerprint includes the effective limit, so a change cannot silently reuse a process launched with different settings.

The context estimate includes the next prompt. Claude uses the latest main request when present and otherwise the total result usage. The tests cover estimate thresholds and process behavior. They do not exercise provider-managed history files or contact any model service. See the [provider assertion audit](provider-audit.md) for remaining limitations.

### Parked Codex commands

The scheduler reports sorted attempt IDs in `kept_sessions` only while the corresponding parked sessions still have background work and the hub has acknowledged completion. The field disappears when the list becomes empty. A server response naming an attempt in `end_kept` retires the child still owned by that attempt. If the thread has moved on, an older attempt cannot stop its next borrower.

The parked reader polls only Codex children with open commands. It reads at most 4096 bytes per child every 25 ms, caps incomplete lines at 64 KiB and accepts an `item/completed` notice only for a command with the recorded thread, turn and item IDs. A matching completion clears the hold once the last command ends. An incomplete frame at takeover or an unread byte forces a fresh process. Parked output never goes to another attempt's outbox.

The process suite uses a loopback hub and small synthetic marker files to coordinate the fake CLI. One case tests a server stop. Another injects unrelated notifications and splits a valid completion across writes before checking warm reuse. A third requests the next turn while a partial line remains and verifies a cold resume. Autonomous goal turns, wake delivery after parking and native provider processes remain outside these cases.

## Session forks and fallback continuations

Antigravity first tries the saved conversation. A mandatory continuation, lost sign-in or network error cannot switch to a fresh session. An ordinary missing session can be replaced before sending the prompt. The provider gets the reconstructed history. The old record stays intact until the model works in the replacement or the prompt succeeds. Work followed by a failure marks the replacement as needing history again. A later successful turn clears that flag. The process test checks these boundaries through five separate runs against one temporary database.

The loopback process suite starts Codex and Claude Code on a primary thread, requests a fork for a separate attempt, restarts and resumes the original. Codex sends `thread/fork` with the model and effort. Claude receives the parent ID and a separate child ID. Returning the parent ID as the child fails. Unknown parents are rejected before provider launch. This fixture requires matching local evidence in the same conversation. Cross-conversation release and adoption when no primary exists remain open.

A separate process case sends Pi to its limit. Its Codex fallback emits text and then reaches a usage limit. The runner saves a confirmed source session per bot and job, including profile binding and worktree flags when supplied. A valid continuation uses the saved model and effort and disables further fallback. The test restarts the runner, changes the job, epoch and model individually, and asserts each refusal precedes launch. The positive case checks the resumed thread ID. The guarded context fixture covers different profiles, replay refusal and malformed metadata. The provider implementation does not establish live login identity, worktree placement or a mid-turn handoff to the hub.

## Reproduction on hosted workers

Use the repository verification workflow on a trusted push to its configured development branch. The jobs run `blood test`, `python3 tests/providers/replay.py "$RUNNER_TEMP/runner"`, `python3 tests/providers/process.py "$RUNNER_TEMP/runner"` and `python3 tests/integration.py "$RUNNER_TEMP/runner"` on GitHub-hosted Ubuntu 24.04 x64. The integration fixture creates a private temporary directory, loopback-only hub and fake CLI. It removes all session data at teardown. No real installation, sign-in, provider request, enrollment or external deployment participates.

The pure `provider-replay` command reads a JSON object with `input` and `transcript`. The latter is an array of synthetic rows using the [reference replay format](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/tests/fixtures/REPLAY.md). An optional synthetic tick advances time without waiting. The tests compare JSON objects structurally and arrays in order. Reference replay exclusions apply to session-confirmed events, process diagnostics and runner-generated IDs. The Codex working directory on turn start is masked following the executable normalizer in `hosts/replay.rs`. Only the test harness sees generated outbound frames. A separate process fixture verifies actual handshake sequencing.

The independent [Codex](../tests/providers/traces/codex-control) and [Claude](../tests/providers/traces/claude-control) control cases and the ten synthetic scenario directories each hold `input.json`, `transcript.ndjson` and `output.json`. The Python harness normalizes outbound expectations independently of Blood and compares every frame together with the number of incoming records or clock steps before it. Moving a frame across an input must be detected even if every payload is unchanged. The suite also checks an intentionally incorrect initializer. Post-turn Codex status, rate and goal notices can populate `after`. Other post-turn diagnostics and background follow-ups remain open. The driver compares both the order and timing boundaries of signal and close requests for traces that include them. The loopback process tests exercise real pipe closure separately.

### Replay provenance

The [pinned inventory](https://github.com/ticoteam/tico/tree/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/tests/fixtures) contains ten process replay triples. A field-only read of each public input reported `source.real = true`. Five also contain `source.edited`. All local replacement inputs are independently authored and declare `source.real = false`.

The separate [pinned comparator](../tests/providers/pinned.py) reads those ten public triples into memory from the trusted hosted worker's bare reference checkout at the fixed revision. It passes the scenario and transcript over stdin to the Blood driver and retains expected events in Python. The worker prints fixed scenario labels, pass or fail and numeric counts only. No original recording is committed, no live provider is invoked, and recording new sessions is disabled.

The comparator uses the assertions in [the reference replay driver](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/hosts/replay.rs#L495-L551). It checks exact turn boundaries, ordered event and action arrays, post-turn events, every normalized write in order and the Claude echo matching mode. In the reference, the fake peer releases incoming records in groups before reading the next write. A write can be buffered. Closures and signals synchronize the fake process. The driver's assertions do not require an identical count of preceding inputs when a write is generated.

The hosted run at `b266310` matched those reference assertions across all ten recordings. The initial combined check failed five extra scheduling comparisons. Claude interrupt mid-tool differed on one write position and two controls. Steering during background work differed on one write position and one control, and steering mid-turn differed on one write position. Codex auth rejected differed on three write positions and two controls. Codex limit notice differed on two controls. The pinned comparator reports all these additional checks separately as `offset_diff`, `control_diff` and `strict_failures`. Independent synthetic replays still require exact input offsets and the recorded process controls. A passing reference comparison leaves the extra scheduling differences open.

The additional causal checks reject a write that arrives too late to satisfy a fake peer's read, belongs to the wrong process, or follows stdin closure. Earlier writes still count as scheduling differences even when buffering can satisfy the peer. [Run 52298784524](https://github.com/ticoteam/runner-blood/actions/runs/52298784524) passed those causal checks on all ten transcripts. The table below describes the independent suite.

| Pinned case | Source metadata | Independent assertion |
| --- | --- | --- |
| [Claude turn](../tests/providers/traces/claude/replay/turn) | Recorded | UUID echo, ignored junk, streamed text, duplicate block suppression and final answer |
| [Claude compaction](../tests/providers/traces/claude/replay/compaction) | Recorded | Process per turn, local command echo matched by order and completion |
| [Claude fallback replay](../tests/providers/traces/claude/replay/fallback-replay) | Recorded | A codeword available only in replayed history reaches the new session |
| [Claude auth expired](../tests/providers/traces/claude/replay/auth-expired) | Recorded | Failed authentication is terminal and non-retryable |
| [Claude subagent](../tests/providers/traces/claude/replay/subagent) | Recorded | Child metadata and duration reach tool events while child text stays outside the parent answer |
| [Claude interrupt mid-tool](../tests/providers/traces/claude/replay/interrupt-mid-tool) | Recorded and edited | Interrupt frame names queued input cancellation and leads to interrupted completion |
| [Claude steer mid-turn](../tests/providers/traces/claude/replay/steer-mid-turn) | Recorded and edited | A foreground result survives the queued steer |
| [Claude steer during background](../tests/providers/traces/claude/replay/steer-during-background) | Recorded and edited | The assistant replies to a steer before the background completion notification |
| [Codex auth rejected](../tests/providers/traces/codex/replay/auth-rejected) | Recorded and edited | Initialization, thread and turn startup, structured 401 and late idle status |
| [Codex limit notice](../tests/providers/traces/codex/replay/limit-notice) | Recorded and edited | Repeated usage windows collapse, then a structured quota error and a late status arrive |

The older event-only JSONL inventory comprises four Antigravity files, six Claude files, four Codex files and two Pi files, counting the nested failed-tool streams. There is also a top-level Pi tool-then-limit case. These files lack the replay triples' provenance flag. The suite checks independently authored examples of these protocol families. Individual legacy files, provider versions, asynchronous timing and launch settings remain unverified. A plan for steering during command output appears in the reference recorder without its own committed triple. The separate foreground test covers it synthetically.

## Antigravity synthetic evidence

An assignment can supply a text listing in `probe.model_listing` when no structured list exists. The parser groups efforts, retains the first display name, picks high when available and rejects inventories over 100 models. Reporting still requires negotiated model support and a ready sign-in.

Only an attempt explicitly naming its current synthetic session in `fixture_acp_steps` enables the step observer. It opens a closed, marked, single-link rollback-mode database under the fixture directory. The name must be `synthetic-acp-<uuid>.db` and the lowercase UUID must match the active session. The reader rejects links, sidecars, mismatched schemas and files over 1 MiB. SQLite uses immutable read-only mode with symlink traversal disabled. A high-water mark taken before writing the prompt excludes earlier errors. One query reads up to 16 KiB of a terminal error and checks for an answer after that mark. The runner retains only a classification and optional reset time.

The [process cases](../tests/providers/acp_logs.py) exercise a single continuation after a lost answer, both prompts' usage, distinct pre-answer and repeated errors, refusal, cancellation, stale or superseded records and disabled or unavailable snapshots. Concurrent steers and outstanding commands cannot trigger an automatic continuation. The fixture intentionally excludes native user data, arbitrary schemas, live writers, timeout recovery from provider databases and forwarding arbitrary error text.

The same opt-in database may contain a `roster` table with an atomic JSON snapshot for one session. A roster includes the subagent records and their inboxes, the parent inbox and optional swarm members. Only launches from this turn can hold the prompt. A system idle message names a finished child by conversation ID. A swarm worker stays active through board notices until its roster state changes. The observer bounds a snapshot at 256 KiB, 64 subagents and 256 messages per inbox. The test provider constructs snapshots in a temporary directory, so native provider folder traversal remains untested.

The [detached process test](../tests/providers/acp_detached.py) also enables `fixture_acp_wakes` on a synthetic attempt. An acknowledged parked session may submit one asynchronous, scrubbed late reply to that attempt's loopback endpoint. Retry attempts use the same idempotency key. A rejected wake releases the keep, while an accepted one can hold it for 30 minutes. The process owns the raw frames and pending permission choices. Frozen late replies and scrubbed handoffs have separate durable records. The default synthetic runner refuses detached permission requests immediately and includes their titles in the wake. A local fixture can opt in to the deferred policy below. [The late text fixture](../tests/agy_wake.py) checks that one process can take its next prompt. Text already in a submitted wake stays there even across a 503. Later words, or an unfinished reply taken before submission, prefix the next answer once. A partial protocol frame forces a fresh process while preserving previously decoded words. The fixture splits a synthetic private marker across two chunks. It does not cover a marker split between a wake and the next answer. The [cold handoff tests](../tests/agy_cold.py) exercise eviction, peer exit, clean shutdown, lost receipts and runner crashes. Permission requests cross a lease only under the opt-in policy below.

## Evidence boundaries

The provider agent started near 11:14 UTC on 2026-12-28. The first visible time sample was 11:14:27 UTC. The initial combined native tests passed at 11:30:38 UTC. See [the project record](progress.md) for integration times, revisions and worker metadata. Agent-specific usage, cache split, model time and cost are unknown. The initial public Blood documentation matched the JSON Value, object builder and RFC 3339 APIs used here. No Rust adapter is linked. Public field names and required wire messages follow the upstream contract. See the repository LICENSE and NOTICE.

## Managed standing instructions and tool updates

[2ef55e7 passed Ubuntu verification](https://github.com/ticoteam/runner-blood/actions/runs/52331698090).
The [context driver](../tests/codex_context.py) observes the actual Codex
turn request. A peer reporting at least 0.171 receives ordered application
entries. Splitting favors paragraph and line boundaries within 4,000 UTF-8
bytes. The task and user question stay in the input. Concatenation with
the remaining input matches the legacy prompt exactly in six cases.
A separate native test on [549f3f4](https://github.com/ticoteam/runner-blood/actions/runs/52332949367)
reuses a thread without standing lines and restarts it with an older peer.
The normal managed prompt path carries this metadata. Custom fallback
and transcript replacement prompts can still use plain text.

The [Claude progress driver](../tests/claude_progress.py) uses hub receipts
as barriers before the fake peer releases the rest of a tool call. It checks
display order, hidden text, model-specific summaries, one thousand private
deltas, a fresh signal after ten seconds and a task promoted between its first
and final tool frames. The promotion survives input refinement. The later task
failure wins over an ordinary tool launch result.

### Managed provider continuity after the five-hour checkpoint

[Focused Ubuntu run at b20ba1e](https://github.com/ticoteam/runner-blood/actions/runs/52335956640/job/161866712218)
passed ten [Codex process cases](../tests/codex_kept.py). A retained process
that died between turns was replaced. Losing it while the second start
acknowledgment was in flight failed that attempt without sending the question
to a second process. A stopped start did not inherit prior usage. Different
models or effort values opened different processes. Idle expiry is tested
separately with an injected clock.

[Claude standing instructions](../tests/agent_rules.py) were resent for a
symlink, an unreadable file, a preferred file change and compaction. The
fixture's file content never entered the prompt. Missing or unsafe local
files disable shortening, while a development root without an instructions
tree retains the default built-in rules.

[The next focused job](https://github.com/ticoteam/runner-blood/actions/runs/52336636186/job/161869012471)
also passed [five task fallback cases](../tests/side_session.py). The fake Pi
provider received the original primary thread after a model switch and
returned to the existing fallback thread for a later limit on that model.
The fixture restarted the runner before returning from a third model and
before repeating unchanged pipeline and stage notes. These are process and
SQLite observations on synthetic sessions. They exercise no real account.

## Local and remote Antigravity identity

[The managed restart fixture](../tests/agy_identity.py) reads the local UUID from SQLite while handling `/started`. A separate `acp-conversation:<uuid>` key in `session_repo_rules` binds that thread to the peer after work or successful completion. The runner saves the pair in one transaction. Calls to the provider and lookups in its synthetic activity store use the remote ID. Session cursors, continuation receipts and the pool keep the local one.

[Eleven cases at 73de46a](https://github.com/ticoteam/runner-blood/actions/runs/52363512593/job/161961262718) include both resume and load, changes of model settings across processes, a refusal before output, a refusal after a chunk, and an unpaired row. A rejected replacement leaves the prior binding. A partial replacement keeps the new binding and records outstanding history. The next success clears that debt. An unpaired thread with no history marker fails a mandatory continuation and forces a fresh local ID on an ordinary claim. No legacy provider directories are read. Imported or early development rows missing the pairing cannot resume their old conversations. Clearing a session can leave an unused mapping.

[Voice checks at 0abc22a](https://github.com/ticoteam/runner-blood/actions/runs/52361539591/job/161954481275) cover delayed Codex starts, interruption after an unsolicited start notification, and waiting for the outstanding response after completion. The Claude final carries the observed root model. A subagent model and the previous question's model are excluded.

The separate [broken transcript regression](../tests/providers/broken_acp.py) follows [the reference recovery case](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/hosts/antigravity.rs#L5384). When the marked activity log confirms a broken thinking signature, one SQLite transaction checks both identities, removes the affected remote mapping and records that the local thread needs full history. It leaves the message cursor alone. A required continuation fails while the mapping is absent. An ordinary prompt opens a new conversation on that same local UUID. A refusal before work leaves the thread unpaired. Partial work saves the new mapping and keeps history due, so a required continuation can now resume it. A successful prompt with the filtered history clears the markers. A newer mapping survives a late failure from its predecessor.

The [storage test](../src/storage/storage_tests.blood) rejects the restore marker write to check rollback of the removal. The [managed regression](../tests/agy_commit.py) rejects the history write on first output and inspects the old mapping while the provider waits. It allows the final save to retry, kills the runner during completion and checks that only the stored receipt is replayed. These follow-up tests are separate from the [comparison freeze](review-results.md). They use disposable SQLite triggers and fake peers. [The optimized job at 268e9e2](https://github.com/ticoteam/runner-blood/actions/runs/52401860430/job/162092057811) passed all four pairing scenarios and the provider process suite. The [debug job](https://github.com/ticoteam/runner-blood/actions/runs/52401860430/job/162092057976) passed the native storage regression.

[Waiting for the provider and hub](../tests/agy_commit.py) separates two durable milestones. On [2be2c05](https://github.com/ticoteam/runner-blood/actions/runs/52365758258/job/161968876701), the first visible output from a replacement changed the pairing and marked history owed before the peer answered. The last completed message cursor still pointed at the previous turn. A silent refusal left the old pairing intact. The hub then withheld acceptance for success, partial failure and silent refusal. In each case the restarted runner replayed identical bytes and key once without starting another attempt or prompting again.

[Confirmed cancellation](../tests/agy_cancel.py) requires the answer to the outstanding prompt. [Eight cases](https://github.com/ticoteam/runner-blood/actions/runs/52365393298/job/161967642072) checked the process at settlement and the following prompt. An explicit cancellation or an ordinary end racing a requested stop allows reuse, including a silent prompt. An error, an unrelated ID, unfinished command or unsolicited cancellation retires the process. Drains and background work still use more conservative retirement rules.

## Parked requests in temporary fixtures

The [twelve-case hosted check at 9db3704](https://github.com/ticoteam/runner-blood/actions/runs/52367605551/job/161975210104) exercised both policies. With `synthetic.defer_acp_permissions` in the runner configuration, the peer can leave up to 32 small requests on its own parked process. It receives no affirmative response until the same process has a lease, a matching conversation and another wake-enabled turn. A declined wake or a next turn with wakes disabled returns cancellation. The selected fixture option is inert. These tests never execute the action named in a request. Asking before text, omitting a title and continuing to speak during wake preparation all have separate cases. A hold expires 30 minutes from the first words or request. New words and wake acceptance cannot restart it.

The Linux burst case checked more than 64 KiB still queued when the hub received the claim. It included a marker split around another conversation's frames and an unrequested permission. Only the scrubbed text entered the next final message. At takeover the runner reads up to 1 MiB without blocking. A continuously full pipe, undecodable frame or unfinished line forces replacement. Unread bytes can be lost in those cases. The bound on a held request is 4 KiB. Permission choices are not transferred across a cold process replacement.

## Recovery across a cold handoff

[The reference](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/hosts/antigravity.rs#L7077) tests taking back a still-running process before its reply ends. Its complete words prefix the next answer and no wake is sent. The reference does not establish durable delivery after that process exits. Blood extends recovery for the synthetic late-reply endpoint.

* A cold retirement drains complete frames up to the existing 1 MiB limit. If the earlier attempt has no wake yet, its scrubbed words and request titles go to that attempt. Only a successful original settlement permits submission. A refused completion discards the pending wake.
* Once a wake is frozen, later words have a separate owner. A handoff requires the same bot, conversation key, local thread and remote conversation. The runner deletes the saved prefix in the transaction that inserts its event. A refused resume followed by a fresh conversation cannot consume it.
* [Two lost receipts](https://github.com/ticoteam/runner-blood/actions/runs/52377415656/job/162008900217) exercised byte-identical wake and completion replay with no repeated prompts. [A second crash](https://github.com/ticoteam/runner-blood/actions/runs/52378254656/job/162011797152) separated an exited peer from the next claim. [Shutdown and refused resume](https://github.com/ticoteam/runner-blood/actions/runs/52378907754/job/162014025240) and [pending settlement](https://github.com/ticoteam/runner-blood/actions/runs/52379481053/job/162016030098) have separate checks.

The private development database uses reserved keys in `session_repo_rules` for `acp-wake:` and `acp-tail:`. The public table definitions, expression index and completion cursors are unchanged. A stale binding may leave an unused tail. A hard kill before a durable write, a partial JSON line, text beyond the capture or clipping limit, and a continuously full pipe past the drain limit remain outside the guarantee. The runner never resumes a partial frame on another process.

## Codex interruption and cleanup

[The optimized managed fixture](https://github.com/ticoteam/runner-blood/actions/runs/52373421146/job/161995214040) observed a stop, its confirmation and the next turn on a single process. The anonymous marker was blank at settlement and before start acceptance, and changed to the new attempt before its prompt. A missing turn end retired the old process. A repeated weekly reading after parked output was drained supplied the second failure's exact reset. A model-specific reading and API-key billing supplied none. The runner drains parked output without treating it as a leased turn. It does not account for a reading which only arrives while parked.

[The cleanup fixture](https://github.com/ticoteam/runner-blood/actions/runs/52371357453/job/161988125050) holds two real synthetic process locks. A pending watch returns one incomplete cleanup diagnostic at six seconds. A disconnected watch reports a failed wait immediately. Neither fabricates a leftover count. The group stays owned after settlement and a subsequent release or bounded stop removes it. This asynchronous path is limited to stateless Codex turns without a checkout, plan home or service channel. The simulation controls the wait result. It does not produce a failed kernel wait. Other providers follow the path below.

### Stopping a provider without holding the scheduler

This section describes the design. It has not been compiled, tested or measured yet.

`stop_child` revokes the anonymous marker, closes stdin, sends SIGKILL to the group and returns. The leader stays waitable, so its process ID cannot be reused. The turn renews its lease and uploads while it waits for that exit. Retry, publication and completion start only once the child is gone. A parked host given up by the keeper moves to the [reaper](../src/reaping.blood) in the same way.

* **Exclusive access:** a dying group keeps its thread, checkout and plan homes. A new turn that needs one of them waits. Unrelated claims start normally.
* **Reporting:** a kept session stays in `kept_sessions` until its group is gone. A turn whose parking evicted another host completes after that host exits.
* **Saved output:** a forced interrupt, a closed provider input and an orderly shutdown first read at most 16 blocks of 64 KiB per turn without waiting. Complete frames enter the outbox. Terminal events in them cannot change a result already decided.

These paths still wait for one group that already has SIGKILL: replacing a thread's own host with changed inputs, rejecting a kept host at takeover, reopening Claude after compaction, restarting a voice call, a failed dispatch, falling back from a stateless Codex turn, dropping an unstarted Make Page turn, an update while idle, and process shutdown. Output after a provider's own terminal frame and parked Codex output have no turn to belong to and are not saved.

## Antigravity prompt inactivity

The [watchdog](../src/providers/acp_silence.blood) uses the pinned 15-minute deadline. A tool in progress or a successful child launch holds the prompt open, even when the roster has yet to show that child. A failed launch removes that exemption. Once the provider returns, the existing background work and roster checks govern the hold. Only progress on this conversation or a request from the peer resets the prompt clock. Metadata, a steer sent by the runner and another conversation's output cannot extend it. A marked, current log error can explain the timeout. A broken thinking signature can still fail earlier at the one-second log poll. The public runner checks it when the silence period expires.

The [managed cases](../tests/agy_silence.py) use a [disposable build](../ci/agy_silence.py) with the reference test interval of three seconds. The failure message rounds up to a minute. The driver checks the peer lock at completion, then requires a fresh initialize and resume on the same local and remote IDs. The success controls keep a tool or child active for 4.5 seconds, or send terminal progress before the deadline. Normal binaries use the full interval. The native tests advance a logical clock through that boundary. No test waits 15 real minutes. The separate timing job is outside the full verification inventory.

[All seven cases passed at 2b6e362](https://github.com/ticoteam/runner-blood/actions/runs/52403255980/job/162096809756). Time from the fake peer's initial mark to the first parsed completion was 3.008 seconds each for silence, metadata and a failed launch. A current error in the marked activity log produced a sanitized 401 at 3.006 seconds. The child, tool and terminal progress cases completed at 4.506, 4.505 and 4.007 seconds. The [earlier failed job](https://github.com/ticoteam/runner-blood/actions/runs/52402576533/job/162094502717) stopped at the third case before a peer helper argument was corrected.
