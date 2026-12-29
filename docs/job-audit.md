# Compute job follow-up, 2026-12-28

This follows the five gaps in [the lifecycle review](lifecycle-audit.md) for
[computer jobs](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/jobs.rs)
and [repository checkout](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/job_repo.rs).
The changes add synthetic observations in `tests/jobs.py`. A hosted jobs
result for the measured revision is required before counting coverage.

| Pinned behavior | Hosted case and assertions |
| --- | --- |
| Working directory, bare environment, log and output on failure | `unassigned_environment` starts a legacy job with no assignment stamp. It checks the start and end fields, exit 3, the work directory and HOME, absence of inherited fixture variables, archived result bytes and directory removal. `environment_and_retry` separately inspects the environment through a real child executable. |
| Restart after an interrupted command | `interrupted_progress` exercises both restart policies. Each reports the original assignment as interrupted without another start. Only a restartable job keeps its work directory. A new assignment reads the saved numeric checkpoint and returns it in its log exactly once. |
| Planned restart admission | `planned_restart` holds a nonrestartable job until a restartable peer starts. It checks the restart hold before and after normal completion, a single start and exit, and no start or saved state for another nonrestartable job offered during closing. |
| Abandoned private checkout | `abandoned_checkout` leaves a synthetic private fetch in place while listed. An explicit empty list removes it. A symbolic link and an unrelated directory survive. |
| Abandoned jobs and locked folders | `abandoned_jobs` checks a record without a folder, a read-only work tree, unlisted and listed checkouts and a linked path. It also checks cleanup on HTTP 404 and protection on absent or malformed lists. |
| Silent hub | `limits_and_logs` verifies that the child stays active until the cutoff, then stops with its workspace intact. The next process reports the interrupted assignment once. |
| Background delivery | `grouped_watches` checks ordered results and a partial restart. `watch_groups_stop` checks a shared lock held by a worker and its parent, plus the continued lock of an independent workload. `watch_redaction` checks known masks, output suppression, legacy recovery and the reminder. `late_reply` checks affirmative and negative replies, refusal, retry timing and the six-request ceiling. |
| Pinned job checkout | `job_checkout` reads the tip and a previous commit after a later publication. It checks detached HEAD, single-commit history, requested content, no remote or other ref, no FETCH_HEAD and absence of source path, branch and fixture markers throughout the checkout. Missing, malformed, unpublished or misowned sources and invalid names must fail before a start. |

## Boundaries

Only fixed workloads run. No command text from the hub becomes an executable.
The failed probe prints the child environment allowlist. The host replaces the
private root with `<job>` in the report. The progress operation reads a small,
single-link regular file of digits. The completion gate has a five-second limit.

The runner stages a stable write and renames it over a job record. This
exercise covers process restart and a retried receipt. Power-loss recovery
remains unverified. Cleanup requires canonical job IDs under the synthetic
roots. A start record survives loss of contact. Acknowledged assignments
retain a marker until ownership changes to prevent a stale heartbeat from
launching them again. The pinned implementation forgets an accepted receipt
immediately.

Checkout uses managed local mirrors with a verified ownership marker and
configuration. Only full lowercase commit IDs on the history of main are
eligible. No remote credential or transport is exercised. The synthetic
marker scan covers the checkout bytes without testing a real token exchange.
