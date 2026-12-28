# Synthetic compute and side jobs

Run `python3 tests/jobs.py <binary>` on the hosted worker. The harness starts a disposable loopback hub in a private workspace. It sends one JSON line per heartbeat to the guarded `jobs` command with `port`, `now_ms`, optional `wait_ms` and the same `compute_jobs` field as a heartbeat reply. The clock and requested wait are separate. Each answer describes `compute_running`, `readiness.compute`, `holds_restart` and the simulated side-job assignments. No accounts or external service settings are read.

| Behavior | Evidence |
| --- | --- |
| Assignment fence, keyed start, private HOME and log, disk receipt before sending, retry across process restart | environment_and_retry |
| Stop, closure gate, interrupted assignment reported as runner_restart, new assignment of a restartable job | cancel_and_restart, replace_after_crash |
| 60 s report cadence, 25 min hub cutoff, time limit and 16,000 byte log tail | limits_and_logs |
| Rejection of arbitrary commands, refusal of Docker, removal from assignment list | constraints |
| Bounded gzip tar input and output, copy through a child process | files |
| Importer filtering, hints, Close worker, crash report and restart | side_jobs and Blood backoff test |

The runner recognizes only `fixture:success`, `fixture:failure`, `fixture:environment`, `fixture:long-log`, `fixture:hold` and `fixture:copy`. A small C adapter creates a process group, replaces the environment, sets an address-space ceiling and lower priority, controls cancellation and reaps the child. Linux also uses a parent-death signal. The synthetic copy task accepts one regular `input.txt` member up to 256 KiB. The only possible output member is `result.txt`. The importer allowlist is Granola, Zoom and Google Meet. Close is enabled by an injected boolean. Mail and calendar remain server-side.

The lead agent reported the hosted run at `065d271` passed the initial scenarios, including the archive round trip. A later change adds a one-minute receipt retry interval and settles a pending receipt under the original assignment when a replacement is already waiting.

## Remaining differences

The job table is a serialized heartbeat consumer. Report timing depends on caller ticks. Crash recovery reads saved assignment records when listed again, with accepted tombstones retained to prevent duplicate execution. Authenticated private checkout, arbitrary job archives, general command execution, dedicated OS users, cgroup or Docker probes, OOM accounting and full side-service business logic remain unverified. Readiness explicitly declines protected plain and Docker placements. A synthetic disk-pressure flag chooses one running job per tick. The side workers use synthetic batches only. No real imports occur. Status of jobs tests must be taken from the corresponding hosted run.

## Scheduler and recovery extensions

Each heartbeat can opt into side jobs and provide synthetic `fixture_imports` batches. The fixture contains a source, scope, expected cursor, next RFC 3339 cursor and items with external IDs and revisions. A matching revision is skipped. New revisions are submitted to the local hub using a stable key. Only the last acknowledged item allows cursor advancement. `fixture_calls` adds pending Close calls or meetings. Each unfinished entry is checked again after five minutes and expires after 30 days. Missing entries are removed on HTTP 404. Completion is recorded by type. `tests/bridge.py` exercises replay, cursor advancement, correction and pending transcript completion after process restarts. No provider API or live transcript participates.

For repo jobs, `repo` must name an existing local synthetic mirror and `revision` must be the exact lowercase object ID of its current main branch. A fixed Git fetch allows only the local file transport and a derived absolute path, with depth one, no tags, submodules or FETCH_HEAD. A detached checkout has no remote or other branch. A stopped runner's checkout is removed once the interrupted assignment is settled. `tests/jobs.py` checks the revision, branch set, absence of a remote, stale revision rejection and cleanup.

## Inbox rewrites

A boolean `inbox_rewrites` on a heartbeat wakes a serial drain. The login polling fixture also checks this bit with `fixture_poll_inbox`. The worker posts to loopback `runner-inbox-rewrites/claim` and `runner-inbox-rewrites/complete` endpoints. It coalesces another wake while busy, limits a drain to 24 jobs or 80 seconds, and bounds a child to 25 seconds. Shutdown blocks new claims and waits for pending work. The scheduler and the scripted worker share this state machine.

Only the test-owned `fake-rewriter` executable can run. The fixture receives a replacement environment and private stdin, and tests require synthetic markers for each subscription shape. The runner checks Claude CLI flags and JSON results, Codex sandbox policy and terminal agent messages, and Antigravity model selection, reply kind and end reason. Malformed replies, unknown jobs, denied agency, oversized text and unsuccessful exits yield null. `tests/jobs.py` checks the protocol and limits. `tests/bridge.py` exercises a full heartbeat-driven request.

These are fixed request and response sequences. Codex and ACP fixture thread and session IDs are deterministic, with no interactive client negotiation. Unsupported message interleavings fail closed. Authentication, persistent subscriptions, real credential binding, model quality, token refresh, actual Docker isolation and vendor CLI compatibility are unproved.

## Background wake notifications

The completed synthetic attempt may carry a `fixture_background` command. The scheduler starts one fixed success, failure or waiting workload in a separate child group, tracks its deadline and posts a keyed `background-done` when the child finishes. A late synthetic reply instead uses `late-reply`, scrubbing its text and questions before saving or posting. Retryable errors wait ten seconds, with a six-attempt limit for late replies. The scripted worker accepts the same attempt shape in `fixture_watches`.

`background.json` records a scrubbed description and completion fields. Process IDs stay in memory. After restart a previous child cannot be signaled from disk. If the turn needed redaction or the older record has no redaction setting, the restored worker withholds the output. The CLI test checks retry timing, deadlines, release, known-mask replacement, legacy descriptions and output suppression. The scheduler test checks delivery after the original turn completes. This path does not reattach to arbitrary legacy processes, inspect a user session or load real secrets.

## Resource pressure

While `fixture_disk_busy` is set, the scheduler interprets `fixture_search` on advertised jobs as a synthetic argument list. Two observations of the same active fixture job with a broad search cause a stop. The job's actual child still runs the fixed fixture workload. No search command is executed and no host process is discovered. See `search_pressure` in `tests/jobs.py`.

The `fixture_disk_pressure` flag measures allocated filesystem blocks inside each running job directory. The largest overage against a requested disk allowance has priority, followed by simulated container placements and then the largest folder. One victim remains selected through receipt delivery. `fixture_container` permits at most one synthetic placement if `fixture_residue` is zero. These placements use the same fixed POSIX child as a plain fixture. Real Docker and privileged plain-job readiness remain false. No container, image, engine or compose service runs. See `simulated_placement` and the single-victim unit test.
