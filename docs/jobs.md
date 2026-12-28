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

The job table is a serialized heartbeat consumer. Report timing depends on caller ticks. Crash recovery reads saved assignment records when listed again, with accepted tombstones retained to prevent duplicate execution. Production private checkout, arbitrary job archives, general command execution, dedicated OS users, cgroup or Docker probes, OOM accounting, disk usage measurement and side-service business logic remain unverified. Readiness explicitly declines protected plain and Docker placements. A synthetic disk-pressure flag chooses one running job per tick. The side workers only exercise their lifecycle. No real imports occur. Status of jobs tests must be taken from the corresponding hosted run.
