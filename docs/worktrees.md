# Synthetic worktrees

The development CLI accepts `worktree <action> <owner/repository> <task>`. Use a private temporary workspace with the fixture guard described by the main CLI. The executable holds the exclusive workspace lock. All Git operations are local. The worktree CLI never contacts a remote, pushes, resolves an account or runs repository setup scripts. Each successful operation returns a JSON object. A refusal has `error.detail` and exit code 1.

| Action | Local effect | Coverage in tests/worktrees.py |
| --- | --- | --- |
| sync | Initialize a managed base from one synthetic file, verify a Git bundle of main, import into a managed bare mirror, advance main only if it is a fast-forward | add_and_restore, repositories, preserve_metadata |
| policy | Check a proposed relative path, classify a file name and compute a work-in-progress branch without creating a checkout | policy |
| report | Recheck dirty state, revision and registration count, then refresh repositories.json | repositories |
| fetch | Use the local main ref as a synthetic upstream, writing separate tracked and behind refs | freshness, fetch_view |
| fetchrepo | Fetch main from the validated local fixture mirror into a staged repository, verify the result, then publish it with a rename into a vacant destination | placement, staged_clone |
| place | Record a generation and fast-forward a clean returning branch once, preserving dirty and divergent checkouts | placement |
| watch | Read synthetic watcher output through a bounded child process, split events from the log, commit watcher state only after acceptance | watcher |
| add | Write initialization proof, create a branch and linked checkout, verify identity, run fixture setup, mark ready. A repeated add leaves ready setup unchanged | add_and_restore, recovery |
| session | Open a task lane or restore it after parking the oldest idle lane when the repository reaches its limit | session_space, replaced_session, manifest_guards, session_parking, session_receipts |
| attach | Require the expected path, real worktree link, matching common directory, reciprocal Git registration and branch. Adopt that checkout without rerunning setup | attach_and_groups |
| setup | Mark setup running, check for missing tracked files, verify the fixture and commit tree, record success or failure. Failed or interrupted setup requires an explicit retry | recovery |
| inspect | Read actual branch, head, dirty status and validated checkout identity | add_and_restore, attach_and_groups |
| backup | Keep the committed head under a local recovery ref, verified by object ID | add_and_restore |
| cleanup, restore | Move a verified worktree between active and retired roots, preserving drafts and the recovery ref. A retiring record can be retried | add_and_restore, interrupted_move |
| publish | Validate memory-only paths, compute a local merge if necessary and advance main and the managed bare mirror | publish |
| grant, revoke | Record synthetic turn access to a per-path group in the range 20000 through 59999, stable across CLI invocations | attach_and_groups |
| recover-groups | Check the workspace's managed group records and end interrupted scheduler grants. Requires a valid repository name and no task. | group_recovery, managed_group_repair |

The `safety` scenario also rejects traversal, symbolic-link roots, unmanaged worktree links and repositories with hooks. Git runs via an absolute executable path with a replacement environment and a 30 s budget. Existing repositories must carry the synthetic marker and the exact local configuration created by this runner. Metadata checks reject links and alternate object directories. These checks assume trusted synthetic inputs and the exclusive application lock. They do not isolate against another process racing filesystem changes.

Use `python3 tests/worktrees.py <binary>` on the hosted runner. Fixtures use local temporary directories and remove only their own data. Test outcomes belong in the centralized CI log.

Git auto-maintenance, auto-GC and optional locks are disabled on runner invocations. The `locked_metadata` scenario checks old config, index and branch locks and a linked checkout's own index lock. It compares the base index, draft bytes and lock identities before and after refusal, both with a descriptor held open and after closing it. The CLI provides a relative location and age for recognized regular locks at least 30 minutes old. The runner never deletes them. A FIFO in place of a checkout proof must also cause refusal.

Only the fixed mirror fetch enables Git's local file transport. Missing and empty mirrors fail before creating a staging directory. An interrupted clone can restart with an empty staging folder, optionally containing an empty `.git` folder. Partial files require manual inspection. The placement and empty-mirror diagnostics use the reference wording about GitHub. Their source is always the local synthetic mirror.

## Dispatch on the loopback hub

For a CLI registration fixture, set `synthetic.worktree_turn` in the guarded `runner.json` with `task_id`, `lane` and `repo`. A short task ID supplied on the command line must resolve to the configured task before the runner requests writable repositories. The local base must already exist. The hub can select a single-component branch beneath `tico/` for the exact synthetic lane. A registration request uses the task's worktrees endpoint. An attachment first verifies both sides of the existing Git registration and sends its branch, repository and relative path. A setup retry uses the task's links listing.

An explicit UUID is normalized to lowercase and checked against the configured task without an extra request. A numeric task such as `#7` uses an encoded lookup. The `registration_errors` case checks a missing turn context, read-only access, missing API routes, a deleted task or link, and retryable failures. The CLI distinguishes an uncoded route miss from a structured 404. A worktree limit with a valid wait ID returns exit code 3. Only bounded plain error text and selected structured fields are returned. Network failures include the operation ID for reuse. The fixture never falls back to a machine Git identity.

The `registration` scenario checks each PATCH against the saved proof for the same phase. The runner waits for acknowledgement before further work. An already-ready response must agree with the local expected head, target and base. Repeating add in this state makes no further PATCH request. An explicit setup retry can recover a failed checkout. The two setup strings in this fixture select fixed local programs. A fixed printf child supplies the successful marker contents and a fixed awk child exits with code 3 for the failure case. The runner rejects other nonempty setup strings. It neither evaluates strings as shell input nor launches repository code.

Standalone registration retries a network failure, HTTP 429 or a 5xx response up to three times with the same request key. Delays start at one, two and four seconds respectively, with under 200 ms of jitter. The synthetic `fast_retries` option on the turn divides the waits by 100 for the hosted fixture. The shared transport retains its two-second per-request timeout. These waits occur only in the exclusive CLI. Each unacknowledged PATCH is recorded before transmission in the lane marker, including the previous phase and a binding to the synthetic origin, runner, task, branch, link and operation. A matching invocation can resend the same body and request key after a process exit. A changed identity, stale branch or replaced proof prevents further setup. The suite checks exhausted retries, a terminal rejection, an applied update with a lost response and recovery before starting setup.

The scheduler accepts one fixture repository per assignment. It skips burst guests and the failed-helper sentinel, and deduplicates the mirror backlog. The helper string is only compared as text. A returning assignment with a generation consults the local mirror before publishing the local tip. A turn can request the assigned checkout using a task ID. Matching active tasks cannot borrow it concurrently.

The scheduler derives the task from an explicit task lane or session root, falling back to a fixture task ID and then to the attempt ID. Same-path aliases share an exclusion rule. A completed turn commits changes under `memory` and `knowledge` on its task branch, with the attempt ID in a `Tico-Run` trailer. The `memory_lanes` bridge case checks the next borrower sees those changes and unrelated staged deletions and edits survive. Stateless and memory-pass turns skip those commits. No rebasing or publication to a shared upstream occurs, and nightly memory-pass edits remain local.

Each repository has up to 30 synthetic session slots. Tests can lower the limit using `capacity` in the CLI options or `fixture_session_cap` on an attempt. Simulated `free_bytes` or `fixture_free_bytes` below 5 GiB blocks creation while an existing lane remains usable. The tracking name `origin/main` refers to a Git ref initialized from the local fixture mirror. No remote is configured.

Session eviction parks the linked checkout, retains a committed recovery ref and archives entirely ignored top-level build directories separately. When edits exist, an alternate Git index builds a local three-parent snapshot under `refs/tico/session-wip/<task>`. It records the base, staged contents and additional drafts including ignored notes. Generated files are excluded from the additional drafts. A recognized sensitive filename, a nonregular file, more than 512 paths or over 16 MiB of eligible files stops the snapshot. The user's stash stays untouched. Normal restore brings back the parked checkout and releases its snapshot ref. If a replacement registration already matches the task branch and head and the parked path has disappeared, the runner preserves the snapshot under `refs/tico/session-recovery/<task>`. It never reapplies the older draft over the replacement. Existing conflicting refs, interrupted index files and partial archives may require manual review. An ordinary explicit cleanup stays retired until an explicit restore. Parking consumes local storage, so this exercise does not establish space reclamation.

An attempt can opt into `fixture_publish` after committing its local memory. A clean fast-forward advances the local checkout and refreshes the synthetic bare mirror. Divergent branches use Git's `merge-tree --write-tree` to compute a merge before changing the checkout. A conflict leaves both branches and the main index untouched. Prepared markers retain the base, task tip and intended result for retries between local and mirror advancement. The `publish` test checks recovery, preservation of staged edits, a clean merge with two parents and refusal on conflicting notes. This requires Git with modern merge-tree support. It does not implement remote publication or automatic conflict resolution.

Checkout proofs are written to a sibling staging file and renamed into place. Incomplete staging files are ignored and retained, with eight staging names available. The `interrupted_move` test replays markers from both sides of a move, checks the recovery ref and verifies paths occupied by replacement entries remain untouched. Process interruption is modeled by restoring saved markers. Power-loss durability is unproved.

New parking records include the original directory's device and inode. Before making room for a returning session, the runner checks the intended destination, recovery ref, draft ref, branch, commit and directory identity. A replacement parked in the same location stays untouched even when Git reports the right branch and commit. Reopening a session interrupted just before parking can reuse its original directory below the free-space threshold. A receipt records each side of publishing and releasing the draft ref so replay can preserve the live checkout and refuse an unexpected ref. The tests use separate processes and saved metadata. They do not simulate physical loss of parked files or automatically recreate those files from the backup.

### Group recovery

The private `turn-groups.json` map uses the same staging approach. A missing map can be reconstructed from verified checkout proofs before another number is allocated. An unreadable or malformed map leaves `turn-groups.lost` in place across processes until recovery completes. The scheduler checks on startup, and the explicit `recover-groups` fixture uses the same procedure under the workspace lock. A repair checks up to 4,096 proof folders and files, including parked paths. Conflicting IDs, unsafe entries, invalid registrations and an incomplete scan block recovery. A malformed regular map is kept under a numbered damaged-file name before its replacement. A clean scan clears the loss marker. Interrupted turn grants are revoked while explicit grants stay in place. These IDs do not change real file owners, process groups or ACLs.

A heartbeat containing a `worktree_actions` array triggers a listing request to `runners/me/worktrees` when fixture repositories are assigned. Each unique link must match one row with an authorized owner, repository and exact relative path. The handler skips stale explicit cleanup generations, refuses active lanes, and maps prepare, backup, remove and restore to the local operations above. The next heartbeat returns `worktrees` observations. The `worktree_actions` case in `tests/bridge.py` uses feed hints and checks invalid paths, duplicate actions, stale generations, retirement and restoration of an edited checkout.

An empty action list requests inspection alone. The `reporting` case checks branch, head, checkout target, expected revision, dirty paths counted from Git status, commit distances and size without following symlinks. The runner reports the newest regular-file modification time and never sends file names or contents. It echoes the listing's `updated` value as `record_updated` only when the hub requests a record stamp. Inspection leaves checkout proofs unchanged and never creates missing lanes. Processing is synchronous, limited to 32 actions and 256 listed rows. Inspection stops above 64 levels or 100,000 entries. Full asynchronous inspection and periodic recovery scans remain open.

The same fixture verifies older checkouts with a present record, an explicit `legacy_present` state or a previously demoted history. Demoted rows must identify the same branch, a valid commit and a nonnegative dirty count, with no conflicting proof fields or pending setup. Inspection checks the assigned managed base, the reciprocal local Git registration and the actual branch. A deleted tracked file keeps the lane unverified. Recognition is read-only and conveys no grant, setup authority or permanent marker.

The `action_backoff` fixture checks that an action failure waits five minutes before another attempt, doubling the wait with each failure up to six hours. A fresh, matching cleanup generation can bypass this wait once. The runner checks task occupancy and Git locks before consuming a retry. Waits use a monotonic deadline in memory and never sleep on the scheduler. A new inspection failure takes priority over the remembered action error, except when the restore refusal names a specific reason such as an unrelated Git checkout. Removing the link from the listing drops the history. The `live_removal` fixture checks task and subtask occupancy while another closed task on the same bot is removed.

After closing the final link to an idle task with no active turns on the runner, the fixture parks rebuildable scratch directories and clean, detached sibling checkouts under `retired/<task>/.scratch-*`. The sweep stays below the completed task folder, skips symlinks and retained folders, and checks for a virtual environment marker, a cache tag, a pytest temporary directory or `node_modules`. A checkout must belong to the same managed base and its head must already be reachable from the synthetic mirror. Drafts, ignored notes, unpublished commits and logs remain. A release request skips this sweep. The walk considers up to six directory levels, 4,096 entries, eight candidate checkouts and 32 moves. Refused or interrupted work remains on disk. No disk space is reclaimed by parking.

## Repository fixture requests

For `policy`, set `path`, `link_id` and `entry` in `.repository-request.json`. The path check rejects traversal, absolute paths, symlinks and the reserved repositories root. Passing this check never authorizes access. Each worktree operation still derives the exact destination from its validated repository and task.

For `fetch`, the task argument identifies a turn. The optional workspace file `.repository-request.json` sets `now_ms`, `chat`, `hint` and `pushed`. A second synchronization within 15 seconds of the same turn can use its cached revision. A chat within 300 seconds of a recent synchronization can consume an earlier result and stage the newest one under `refs/tico/fetched/origin/main`. The test first changes main in the synthetic base. It then checks that the background result leaves the current tracking ref and FETCH_HEAD alone. Both operations are synchronous in the fixture. A push hint forces a foreground refresh.

With `checkout` set to true in the CLI request, the runner fast-forwards a clean `fixture-view` branch to the selected revision. The `fetch_view` case writes changes from a separate worktree on main and checks file visibility on the first chat, next chat, following chat, task, placement change and cache expiry. Other branches cannot be advanced by this option.

For `watch`, the task identifies a watcher. The controlled program reads `watcher-<task>.txt` from the synthetic base. Use `every` and `timeout` in seconds, `enabled`, `accepted`, `now_ms` and `fixture_timeout` in the optional request. Rejected reports do not advance the counter. The first 50 valid events have field limits in Unicode scalar values. Only a Boolean true forwards the incident flag. Rejected lines and overflow go to a bounded log. Execution is serialized by the workspace lock. The fixture redacts a known sentinel only. It has no secrets, arbitrary executables, live report endpoint, multi-program scheduling, or transactional rollback of a user program's directory.

## Scope compared with the pinned runner

* The registry uses synthetic link IDs and per-task JSON files. The original marker digest, legacy directory migrations, aliases, wait queues, GitHub identities and mirror refresh services remain unverified. The fixture uses one local bundle per main revision, without remote mirrors or credential helpers.
* Setup is a deterministic local integrity check. An empty `.fixture-setup-fail` file inside a checkout induces failure. No arbitrary setup command, package installation or network access is needed.
* Retired worktrees keep uncommitted edits locally. No remote WIP push, retirement TTL, disk-pressure deletion, job archive delivery or restore from a lost workspace is exercised. A missing or altered registration returns an error and leaves existing data alone.
* The group map and grants model access decisions only. Actual Docker group ownership, ACLs, supervisor access, interrupted ownership repair and leased-user process isolation are unproved. This implementation requires POSIX Git at `/usr/bin/git`.

The [hosted run at 4b0d897](https://github.com/ticoteam/runner-blood/actions/runs/52285681699) passed the original four worktree scenarios. The parent reported a passing mirror, freshness and watcher run at `1cf8b1f`. Later optimized runs reported intermittent first-sync failures. Check the latest hosted evidence before interpreting reliability.

### Tracked edits during a managed sweep

[The hosted regression at 4d77499](https://github.com/ticoteam/runner-blood/actions/runs/52322143319/job/161819338676)
used the managed worktree action queue and three eligible detached Git
checkouts under one temporary task. [The test build](../ci/late_edit.py)
inserts only two fixed writes in an isolated source copy. The peer changes
the first byte of a tracked file and restores its nanosecond mtime. Git
status, local mirror ancestry and worktree moves run unchanged.

The first edit after eligibility stayed in place on recheck. The second,
after that recheck, survived verbatim in a moved checkout. The unedited
control left the active tree and remained clean. [The assertions](../tests/worktrees.py)
compare exact bytes, timestamp and raw object hashes against HEAD. Recovery
depends on preserving the entire checkout even if status misses a change.
These checks cover parking on completion. The simulated low-space scratch
sweep is separate. Neither this test nor the managed action deletes a Git
checkout or measures reclaimed disk blocks.
