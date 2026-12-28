# Synthetic compute and side jobs

Run `python3 tests/jobs.py <binary>` on the hosted worker. The harness starts a disposable loopback hub in a private workspace. It sends one JSON line per heartbeat to the guarded `jobs` command with `port`, `now_ms`, optional `wait_ms` and the same `compute_jobs` field as a heartbeat reply. The clock and requested wait are separate. Each answer describes `compute_running`, `readiness.compute`, `holds_restart` and the simulated side-job assignments. No accounts or external service settings are read.

| Behavior | Evidence |
| --- | --- |
| Assignment fence, keyed start, private HOME and log, disk receipt before sending, retry across process restart | environment_and_retry |
| Stop, closure gate, interrupted assignment reported as runner_restart, new assignment of a restartable job | cancel_and_restart, replace_after_crash |
| 60 s report cadence, 25 min hub cutoff, time limit and 16,000 byte log tail | limits_and_logs |
| Lost assignment, read-only workspace, abandoned record and private checkout, 404 on lookup | abandoned_jobs, abandoned_checkout |
| One background wake per group, partial outcomes across a restart and session reminders | grouped_watches, watch_redaction |
| Deadline for a process group, independent peer, refusal and retry timing | watch_groups_stop, background, late_reply |
| Rejection of arbitrary commands, refusal of Docker, removal from assignment list | constraints |
| Bounded gzip tar input and output, invalid encoding, malformed archive and linked input | files, corrupt_files |
| New process session, stop of three generations, independent helper and signal exit | independent_session, stop_family, watch_groups_stop |
| Requested hours, measured memory and critical disk thresholds using injected observations | budget_limits |
| Importer filtering, hints, Close worker, crash report and restart | side_jobs and Blood backoff test |

Compute recognizes only the fixed `fixture:` operations `success`, `failure`, `environment`, `environment-failure`, `resume`, `until-release`, `long-log`, `hold`, `copy`, `family` and `terminate`. The C adapter creates a new POSIX session, replaces the environment, requests lower priority, controls cancellation and reaps the leader. The launcher waits for confirmation of the new session before returning a handle. Linux uses a parent-death signal and a checked address-space limit. The macOS fixture checks limits of 25 CPU seconds and 1 MiB per file. Both paths preserve any lower inherited ceiling. The scripted worker reports the last observed `termination_signal` for that tick. The hub receives the numbered reason for a command that exits by signal. A requested stop remains a stopped outcome.

Archive input accepts one regular `input.txt` member up to 256 KiB. Validation checks the member name, prefix, type, checksum, length and zero padding before staging and renaming the file. Invalid base64 and malformed archive bytes produce separate reasons before the start request. Only `result.txt` can enter an output archive. The importer allowlist is Granola, Zoom and Google Meet. Close is enabled by an injected boolean. Mail and calendar remain server-side.

The lead agent reported the hosted run at `065d271` passed the initial scenarios, including the archive round trip. A later change adds a one-minute receipt retry interval and settles a pending receipt under the original assignment when a replacement is already waiting.

## Remaining differences

The job table is a serialized heartbeat consumer. Report timing depends on caller ticks. Crash recovery reads saved assignment records when listed again, with accepted tombstones retained to prevent duplicate execution. Authenticated private checkout, arbitrary job archives, general command execution, dedicated OS users, cgroup or Docker probes, OOM accounting and full side-service business logic remain unverified. Readiness explicitly declines protected plain and Docker placements. A synthetic disk-pressure flag chooses one running job per tick. The side workers use synthetic batches only. No real imports occur. Status of jobs tests must be taken from the corresponding hosted run.

## Scheduler and recovery extensions

Each heartbeat can opt into side jobs and provide synthetic `fixture_imports` batches. The fixture contains a source, scope, expected cursor, next RFC 3339 cursor and items with external IDs and revisions. A matching revision is skipped. New revisions are submitted to the local hub using a stable key. Only the last acknowledged item allows cursor advancement. `fixture_calls` adds pending Close calls or meetings. Each unfinished entry is checked again after five minutes and expires after 30 days. Missing entries are removed on HTTP 404. Completion is recorded by type. `tests/bridge.py` exercises replay, cursor advancement, correction and pending transcript completion after process restarts. No provider API or live transcript participates.

For repo jobs, `repo` must name an existing local synthetic mirror and `revision` must be the exact lowercase object ID of its main tip or a published ancestor. A fixed Git fetch allows only the local file transport and a derived absolute path, with depth one, no tags, submodules or FETCH_HEAD. A detached checkout has no remote or other branch. A stopped runner's checkout is removed once the interrupted assignment is settled. `tests/jobs.py` checks the revision, branch set, absence of a remote, unpublished revision rejection and cleanup.

After 25 minutes without hub contact, the job stops and its workspace and start record stay in place. A later assignment list determines whether to report the interrupted command or clear abandoned data. An explicit, well-formed list permits cleanup of unlisted IDs with no live command or receipt retry. A missing list leaves these records alone. The runner removes a private checkout and workspace before discarding the corresponding receipt. The cleanup adapter operates relative to directory descriptors under the two fixture roots. It refuses linked roots and follows no links. Each pass handles at most 4096 entries and 32 nested levels per directory tree. Readable directories owned by the fixture user can regain write access during cleanup.

## Inbox rewrites

A boolean `inbox_rewrites` on a heartbeat wakes a serial drain. The login polling fixture also checks this bit with `fixture_poll_inbox`. The worker posts to loopback `runner-inbox-rewrites/claim` and `runner-inbox-rewrites/complete` endpoints. It coalesces another wake while busy, limits a drain to 24 jobs or 80 seconds, and bounds a child to 25 seconds. Shutdown blocks new claims and waits for pending work. The scheduler and the scripted worker share this state machine.

Only the test-owned `fake-rewriter` executable can run. The fixture receives a replacement environment and private stdin, and tests require synthetic markers for each subscription shape. The runner checks Claude CLI flags and JSON results, Codex sandbox policy and terminal agent messages, and Antigravity model selection, reply kind and end reason. Malformed replies, unknown jobs, denied agency, oversized text and unsuccessful exits yield null. `tests/jobs.py` checks the protocol and limits. `tests/bridge.py` exercises a full heartbeat-driven request.

These are fixed request and response sequences. Codex and ACP fixture thread and session IDs are deterministic, with no interactive client negotiation. Unsupported message interleavings fail closed. Authentication, persistent subscriptions, real credential binding, model quality, token refresh, actual Docker isolation and vendor CLI compatibility are unproved.

## Background wake notifications

The completed synthetic attempt may carry a `fixture_background` command or a `kept` list inside that object. The scheduler validates the whole list first. It allows up to eight commands per attempt and 64 overall. Each has a separate process group and the group of commands shares a deadline. In addition to fixed success, failure and waiting fixtures, `fixture:summary` writes a synthetic masked-value example. The `fixture:family` leader, child and grandchild take separate file locks. The grandchild signals readiness after all three acquisitions. Tests check all three releases on a stop and verify an independent group still holds its three locks. Descendants that detach into another session remain unverified.

When every command finishes the scheduler submits one keyed `background-done` asynchronously. Its ordered command list includes the first 300 characters of each scrubbed description, the exit code if known, deadline termination, a boolean CI flag if supplied and up to 2000 trailing characters of scrubbed output. It polls children on scheduler ticks. Retryable replies wait ten seconds. The scripted `jobs` driver uses synchronous requests so its injected clock controls retry timing. It accepts attempts in `fixture_watches`. A `fixture_reminder` with `bot` and `session` returns a reminder for only the unfinished commands on that session.

The runner stages and renames `background.json` before delivery, including partial outcomes. A drained file contains an empty list. Process IDs, executable text, output paths and late replies stay out of the saved records. A restart preserves known exits and reports unknown ones as null. A turn that needed redaction loses access to its output on restart. An older record without a redaction flag also receives a generic description. The worker never reattaches to arbitrary processes or reads supplied status files. A synthetic late reply uses a separate keyed `late-reply` request. Text and questions are scrubbed in memory. The worker makes up to six attempts during one process lifetime and counts only affirmative wakes. The scheduler test exercises delivery after a completed turn. Real provider background shells and redactors remain outside these fixtures.

## Resource pressure

The scheduler applies the requested hours limit. On either platform the synthetic heartbeat can supply `fixture_memory_bytes` on a listed job for the over-budget diagnostic. The fixture does not exhaust memory or inspect other host processes. Top-level `fixture_disk_total` and `fixture_disk_free` give a synthetic disk reading in bytes. A reading below 8 GiB free or below eight percent free triggers victim selection. The `budget_limits` case covers both cutoffs and equality at each limit. See [job offers](job-offers.md) for platform conditions, triggers and remaining scope.

While `fixture_disk_busy` is set, the scheduler interprets `fixture_search` on advertised jobs as a synthetic argument list. Two observations of the same active fixture job with a broad search cause a stop. The job's actual child still runs the fixed fixture workload. No search command is executed and no host process is discovered. See `search_pressure` in `tests/jobs.py`.

The `fixture_disk_pressure` flag measures allocated filesystem blocks inside each running job directory. The largest overage against a requested disk allowance has priority, followed by simulated container placements and then the largest folder. One victim remains selected through receipt delivery. `fixture_container` permits at most one synthetic placement if `fixture_residue` is zero. These placements use the same fixed POSIX child as a plain fixture. Real Docker and privileged plain-job readiness remain false. No container, image, engine or compose service runs. See `simulated_placement` and the single-victim unit test.
