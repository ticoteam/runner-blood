# Synthetic worktrees

The development CLI accepts `worktree <action> <owner/repository> <task>`. Use a private temporary workspace with the fixture guard described by the main CLI. The executable holds the exclusive workspace lock. All Git operations are local. The CLI never fetches, pushes, resolves an account or runs repository setup scripts. Each successful operation returns a JSON object. A refusal has `error.detail` and exit code 1.

| Action | Local effect | Coverage in tests/worktrees.py |
| --- | --- | --- |
| sync | Initialize a managed base from one synthetic file, record its ownership and verify a Git bundle of main, reused by commit | add_and_restore |
| add | Write initialization proof, create a branch and linked checkout, verify identity, run fixture setup, mark ready. A repeated add leaves ready setup unchanged | add_and_restore, recovery |
| attach | Require the expected path, real worktree link, matching common directory, reciprocal Git registration and branch. Adopt that checkout without rerunning setup | attach_and_groups |
| setup | Mark setup running, check for missing tracked files, verify the fixture and commit tree, record success or failure. Failed or interrupted setup requires an explicit retry | recovery |
| inspect | Read actual branch, head, dirty status and validated checkout identity | add_and_restore, attach_and_groups |
| backup | Keep the committed head under a local recovery ref, verified by object ID | add_and_restore |
| cleanup, restore | Move a verified worktree between active and retired roots, preserving drafts and the recovery ref. A retiring record can be retried | add_and_restore |
| grant, revoke | Record synthetic turn access to a per-path group in the range 20000 through 59999, stable across CLI invocations | attach_and_groups |

The `safety` scenario also rejects traversal, symbolic-link roots, unmanaged worktree links and repositories with hooks. Git runs via an absolute executable path with a replacement environment and a 30 s budget. Existing repositories must carry the synthetic marker and the exact local configuration created by this runner. Metadata checks reject links and alternate object directories. These checks assume trusted synthetic inputs and the exclusive application lock. They do not isolate against another process racing filesystem changes.

Use `python3 tests/worktrees.py <binary>` on the hosted runner. Fixtures use local temporary directories and remove only their own data. Test outcomes belong in the centralized CI log.

## Scope compared with the pinned runner

* The registry uses synthetic link IDs and per-task JSON files. The original marker digest, legacy adoption, hub registration, aliases, wait queues, PATCH retries, GitHub identities and mirror refresh services remain unverified. The fixture uses one local bundle per main revision, without remote mirrors or credential helpers.
* Setup is a deterministic local integrity check. An empty `.fixture-setup-fail` file inside a checkout induces failure. No arbitrary setup command, package installation or network access is needed.
* Retired worktrees keep uncommitted edits locally. No remote WIP push, retirement TTL, disk-pressure deletion, job archive delivery or restore from a lost workspace is exercised. A missing or altered registration returns an error and leaves existing data alone.
* The group map and grants model access decisions only. Actual Docker group ownership, ACLs, supervisor access, interrupted ownership repair and leased-user process isolation are unproved. This implementation requires POSIX Git at `/usr/bin/git`.

At revision `4b0d897`, the lead agent reported the hosted worktree scenarios passed.
