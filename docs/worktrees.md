# Synthetic worktrees

The development CLI accepts `worktree <action> <owner/repository> <task>`. Use a private temporary workspace with the fixture guard described by the main CLI. The executable holds the exclusive workspace lock. All Git operations are local. The worktree CLI never contacts a remote, pushes, resolves an account or runs repository setup scripts. Each successful operation returns a JSON object. A refusal has `error.detail` and exit code 1.

| Action | Local effect | Coverage in tests/worktrees.py |
| --- | --- | --- |
| sync | Initialize a managed base from one synthetic file, verify a Git bundle of main, import into a managed bare mirror, advance main only if it is a fast-forward | add_and_restore, repositories, preserve_metadata |
| report | Recheck dirty state, revision and registration count, then refresh repositories.json | repositories |
| fetch | Use the local main ref as a synthetic upstream, writing separate tracked and behind refs | freshness |
| watch | Read synthetic watcher output through a bounded child process, split events from the log, commit watcher state only after acceptance | watcher |
| add | Write initialization proof, create a branch and linked checkout, verify identity, run fixture setup, mark ready. A repeated add leaves ready setup unchanged | add_and_restore, recovery |
| attach | Require the expected path, real worktree link, matching common directory, reciprocal Git registration and branch. Adopt that checkout without rerunning setup | attach_and_groups |
| setup | Mark setup running, check for missing tracked files, verify the fixture and commit tree, record success or failure. Failed or interrupted setup requires an explicit retry | recovery |
| inspect | Read actual branch, head, dirty status and validated checkout identity | add_and_restore, attach_and_groups |
| backup | Keep the committed head under a local recovery ref, verified by object ID | add_and_restore |
| cleanup, restore | Move a verified worktree between active and retired roots, preserving drafts and the recovery ref. A retiring record can be retried | add_and_restore |
| grant, revoke | Record synthetic turn access to a per-path group in the range 20000 through 59999, stable across CLI invocations | attach_and_groups |

The `safety` scenario also rejects traversal, symbolic-link roots, unmanaged worktree links and repositories with hooks. Git runs via an absolute executable path with a replacement environment and a 30 s budget. Existing repositories must carry the synthetic marker and the exact local configuration created by this runner. Metadata checks reject links and alternate object directories. These checks assume trusted synthetic inputs and the exclusive application lock. They do not isolate against another process racing filesystem changes.

Use `python3 tests/worktrees.py <binary>` on the hosted runner. Fixtures use local temporary directories and remove only their own data. Test outcomes belong in the centralized CI log.

## Repository fixture requests

For `fetch`, the task argument identifies a turn. The optional workspace file `.repository-request.json` sets `now_ms`, `chat`, `hint` and `pushed`. A second synchronization within 15 seconds of the same turn can use its cached revision. A chat within 300 seconds of a recent synchronization can consume an earlier result and stage the newest one under `refs/tico/fetched/origin/main`. The test first changes main in the synthetic base. It then checks that the background result leaves the current tracking ref and FETCH_HEAD alone. Both operations are synchronous in the fixture. A push hint forces a foreground refresh.

For `watch`, the task identifies a watcher. The controlled program reads `watcher-<task>.txt` from the synthetic base. Use `every` and `timeout` in seconds, `enabled`, `accepted`, `now_ms` and `fixture_timeout` in the optional request. Rejected reports do not advance the counter. Execution is serialized by the workspace lock. The fixture redacts a known sentinel only. It has no secrets, arbitrary executables, live report endpoint, multi-program scheduling, or transactional rollback of a user program's directory.

## Scope compared with the pinned runner

* The registry uses synthetic link IDs and per-task JSON files. The original marker digest, legacy adoption, hub registration, aliases, wait queues, PATCH retries, GitHub identities and mirror refresh services remain unverified. The fixture uses one local bundle per main revision, without remote mirrors or credential helpers.
* Setup is a deterministic local integrity check. An empty `.fixture-setup-fail` file inside a checkout induces failure. No arbitrary setup command, package installation or network access is needed.
* Retired worktrees keep uncommitted edits locally. No remote WIP push, retirement TTL, disk-pressure deletion, job archive delivery or restore from a lost workspace is exercised. A missing or altered registration returns an error and leaves existing data alone.
* The group map and grants model access decisions only. Actual Docker group ownership, ACLs, supervisor access, interrupted ownership repair and leased-user process isolation are unproved. This implementation requires POSIX Git at `/usr/bin/git`.

The [hosted run at 4b0d897](https://github.com/ticoteam/runner-blood/actions/runs/52285681699) passed the original four worktree scenarios. The parent reported a passing mirror, freshness and watcher run at `1cf8b1f`. Later optimized runs reported intermittent first-sync failures. Check the latest hosted evidence before interpreting reliability.
