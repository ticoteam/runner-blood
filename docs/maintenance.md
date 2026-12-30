# Synthetic maintenance

Run `python3 tests/maintenance.py "$BINARY"` in the trusted hosted workflow. The script supplies its own temporary directory, synthetic registration, local HTTP listener and fake files. See the [coverage map](../tests/storage_coverage.json) for the assertions and the [reference inventory](reference.md) for verification status.

`runner maintenance ACTION` accepts the actions below. `all` uses one SQLite handle and can also run at a scheduler heartbeat. The command accepts no arbitrary filesystem path.

| Action | Scope |
| --- | --- |
| `imports` | With `synthetic.credential_imports` enabled, ask the loopback hub for pending bot names. Post name, source and type metadata from `synthetic.migration_by_bot` only for matching local assignments. Never open a grants file or read any values. |
| `health` | Drive synthetic monotonic ticks through the same idle-load and error logic as the scheduler. Send local HTTP reports using only supplied fixture data. |
| `retire-mail` | Exercise the active retirement pass against dummy data in `retired-mail-fixture`. Remove recognized files from `projects/runtime/mail`, `projects/secrets` and immediate `state-*` directories. Unlink known symlink entries without following them. Preserve paths named by `synthetic.operator_files`. |
| `instructions` | Submit changed files from `instructions/BOT` for owned assignments. Confirm only the versions accepted by the loopback hub. Repeat when more remain. |
| `sizes` | Walk the immediate worktrees of each `sessions/bot-NAME` directory. Sum allocated blocks including directories. Count hardlinked files once per bot and skip symlinks and foreign devices. Report the largest 200 bots by bytes, breaking ties by name. |
| `clean` | Consider only named `scratch/fixture-*.tmp` files and explicitly listed disposable directories below three fixed scratch roots. Require regular files with a single link, on the same device and unchanged at the final metadata check. |
| `scan` | Read safe documents from configured subfolders of `publish/BOT`. Check the attempt marker, suffix, path, digest and file metadata. Compare content dates with the local hub in groups of 500, recording up to 40 new deliveries per scan. |
| `pending` | Return true for a queued delivery under the selected root. An unreadable outbox also returns true to prevent a cleanup decision based on missing data. |
| `drain` | Read up to 20 pending files in insertion order. Re-open and revalidate their paths, digests and idempotency keys. Mark changed files stale. POST a binary body on success and keep transient failures eligible for retry. A permanent HTTP failure or the twentieth failed request triggers a best-effort empty failure marker. Also attempt diagnostics if enabled. |
| `diagnostics` | With `synthetic.run_diagnostics` enabled, submit up to ten pending stderr tails and ten groups of failed tools. A successful response or terminal client error consumes the reported revision. |

The size report uses a private 30-minute cache during `all` and scans afresh for `sizes`. A failed scan can retain an older snapshot. The cleanup fixture reads capacity and free bytes from the registration. Below 35 percent free, files must be at least a day old. Under low space, four hours suffice. The low mark is 15 percent, bounded to 10–40 GiB and at most a quarter of the volume. Held, busy and protected entries stay. A task cache also requires low space and only closed task links. An active child, person owner, failed cleanup or reopened task can veto removal. Directory ownership and live turns are synthetic observations. This does not inspect or retire real worktrees, caches, repositories or container resources.

During `all`, two private marker files reserve separate intervals for low space (30 minutes) and routine sweeps (24 hours). They survive a restart, unlike the reference's in-process timing. The explicit `clean` action exercises the policy immediately. Reports group freed allocation by class and add it to the supplied free-space sample. They do not measure free space on the host. A second snapshot of arriving turns protects a task under review. Lock activity is simulated.

### Disposable directories

Each entry in `synthetic.scratch_sets` supplies a `kind` and a relative `name`. The list is limited to 128 entries. Only a directory containing exactly one private, non-executable `fixture-cache.tmp` file with allocated blocks is eligible. Every component must be a real directory on the workspace device. The walker refuses additional entries, links, repository markers and sensitive names. It checks directory and file identities again before removing the file and then its empty parent. It never recursively deletes a directory.

| Kind | Fixed root | Policy |
| --- | --- | --- |
| `tmp` | `scratch/fixture-temp` | Oldest first. Protected runner names stay. The four-hour low-space and one-day daily cutoffs apply to both directory and file. |
| `orphaned_bot_data` | `scratch/fixture-data` | Low space only. A `bot-*.data` or `emp-*.data` directory must be older than a day, with an explicit `assigned_dirs` list that omits its owner. A return in `arriving_dirs` vetoes removal. |
| `home_cache` | `scratch/fixture-home` | Both sweeps may consider an allowlisted cache such as `.cache/pip`, `.npm/_cacache` or `.cargo/registry/cache`. Larger caches go first. Git checkouts are excluded. |

An explicit `scratch_held` array lists paths relative to the synthetic runner root. Any matching ancestor or descendant protects the directory. `arriving_held` can add a second veto. Missing initial hold information or malformed evidence protects these directories. Real process, assignment, same-device bind mount and concurrent hostile mutation detection remain unverified.

### Heartbeat reports

The scheduler retains its latest completed sweep in memory across heartbeats. With `synthetic.disk_details` enabled, the shared loopback config poll checks `readiness_disk_cleanup_details`. Only boolean true enables `volumes`, the five largest `blocked` groups by bytes and count, and `reclaimed_bytes` per class. A later unsupported response removes those fields while preserving the summary. The direct maintenance result keeps its numeric `blocked` count and lists the groups in `blockers`. Optional `disk_volumes` samples supply a name, device number and before/after free bytes. The report retains the first distinct device per workspace, home, tmp and Docker name. Without samples it reports the fixture workspace. Reclaimed space equals removed allocation in this simulation.

The five file tables are created only when publishing is requested. They follow [the pinned publishing schema](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/files_publish.rs), Apache-2.0. A restart can resume a queued upload. Invalid roots, hardlinks, symlinks and documents above 25 MiB are refused. Path rules are deliberately narrow.

### Publication dates

A synthetic repository under `publish/BOT` can supply the last local commit time for each document. It must have the worktree fixture's exact config, a matching `.git/tico-managed` marker containing `publish/BOT`, and a main branch. The [history lookup](../src/maintenance/publish_git.blood) checks Git metadata and refuses hooks, locks, external object stores, common-directory redirection and linked entries. It uses the worktree subsystem's fixed Git executable and replacement environment with transports disabled. A raw file hash must match both the index and the committed tree. Git then reports the last commit touching that path. Staged differences, edits, untracked files and failed lookups retain the file's modification time. The runner never assigns a pushed commit ID from local history.

Without a `.git` entry, `synthetic.file_commits` remains available for digest-matched fixture dates and commit IDs. With a Git entry, these overrides are ignored even if the metadata fails validation.

Periodic `all` scans visit at least one path when available. They stop taking additional files after 40 new candidates or a 250 ms soft budget. A lookup already in progress runs to completion or the Git command timeout. Once the batch is durable, the scanner stores the last visited relative path in SQLite's `import_cursors` using the reserved key `publish-files:BOT`. It resumes at the first sorted path after that key, wrapping to the beginning as needed. Only freshly enumerated paths can be opened. The explicit `scan` action always examines the full walk within its 2,000-entry traversal limit and leaves the periodic cursor alone. The 40-delivery enqueue limit still applies in both modes.

`publication_rotation` changes all 45 documents between processes and replaces the first cursor's file with a name earlier in sort order. It checks progress through the final document, wraparound to the new name, and a full explicit scan.

`publication_history` in [maintenance.py](../tests/maintenance.py) compares the hub date request, SQLite outbox and subsequent upload after an unrelated commit. It also covers a legacy undated publication, changed and missing files in history, a missing Git object, changed config, a lock and common-directory redirection. It checks that the index remains unchanged. Remote push status, linked or shallow repositories, concurrent hostile changes, and production timeout behavior remain unverified.

Mail retirement stays separate from the omitted obsolete data migration. The test only removes recognized synthetic files and empty mail directories. It leaves unknown content and hardlinks in place. No installed mail store, account, credential or environment variable is inspected. The plain relative keep list models an operator's file selection without resolving aliases outside the fixture.

The instruction reporter uses modification time and size as the version, and a missing file clears the previous text. It caps each file at 100,000 bytes, each changed batch at 100 entries and the complete request target at 1,800,000 bytes. The mail map repeats up to 20 entries and 600,000 encoded bytes. A 413 halves the offered instruction count, then clears mail if necessary. If the base body itself exceeds the limit, the request can still fail. `synthetic.refresh_instructions` enables an idempotent rewrite of regular fixture files, including legacy `AGENT.md` and the old template phrases. The section has the reference's exact words. A real bot's repository is brought up to date before its turns instead, with one Git commit; see [real mode](real-mode.md).

The health reporter only consumes ordered `synthetic.health.samples` and `synthetic.health.panics`. A supplied UTC epoch and elapsed milliseconds drive timestamps. The first sample is due after one minute and later samples an hour apart. Two consecutive busy readings qualify a name for the top 50 findings. Panic reports discard messages and outside paths, suppress duplicate locations for one hour and carry at most five entries. No OS process list, Docker socket, environment variable or actual runtime panic hook is used. The local HTTP calls run on a scheduler tick and may occupy it until the transport timeout.

Synthetic diagnostic events enter through `stderr_tail` and `failed_tool`. The formatter applies explicit nonempty masks before truncation and removes lines matching common sensitive patterns. Stderr retains at most 200 lines and 64 KiB. Each of the 20 retained failed items per attempt can contain up to 40 lines and 4096 bytes of output. Pattern filtering cannot guarantee removal of unrecognized sensitive values. The scheduler fixture has no genuine credentials. Raw subprocess stderr capture and production mask propagation remain separate gaps.
