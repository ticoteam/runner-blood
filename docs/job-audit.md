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
| Pinned job checkout | `job_checkout` reads the tip and a previous commit after a later publication. It checks detached HEAD, single-commit history, requested content, no remote or other ref, no FETCH_HEAD and absence of source path, branch and fixture markers throughout the checkout. Missing, malformed, unpublished or misowned sources and invalid names must fail before a start. |

## Boundaries

Only fixed workloads run. No command text from the hub becomes an executable.
The failed probe prints the child environment allowlist. The host replaces the
private root with `<job>` in the report. The progress operation reads a small,
single-link regular file of digits. The completion gate has a five-second limit.

The job record uses the stable write operation. This exercise covers a stopped
runner and a retried receipt. It does not establish power-loss recovery. Cleanup
is limited to unlisted private checkout directories with canonical job IDs.
The fixture preserves other records and work directories for reconciliation.

Checkout uses managed local mirrors with a verified ownership marker and
configuration. Only full lowercase commit IDs on the history of main are
eligible. No remote credential or transport is exercised. The synthetic
marker scan covers the checkout bytes without testing a real token exchange.
