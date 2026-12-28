# Synthetic maintenance

Run `python3 tests/maintenance.py "$BINARY"` in the trusted hosted workflow. The script supplies its own temporary directory, synthetic registration, local HTTP listener and fake files. See the [coverage map](../tests/storage_coverage.json) for the assertions and the [reference inventory](reference.md) for verification status.

`runner maintenance ACTION` accepts the actions below. `all` uses one SQLite handle and can also run at a scheduler heartbeat. The command accepts no arbitrary filesystem path.

| Action | Scope |
| --- | --- |
| `sizes` | Walk the immediate worktrees of each `sessions/bot-NAME` directory. Sum allocated blocks including directories. Count hardlinked files once per bot and skip symlinks and foreign devices. Report the largest 200 bots by bytes, breaking ties by name. |
| `clean` | Consider only named `scratch/fixture-*.tmp` files in the fixture. Require regular files with a single link, on the same device and unchanged at the final metadata check. |
| `scan` | Read safe documents from configured subfolders of `publish/BOT`. Check the attempt marker, suffix, path, digest and file metadata. Compare content dates with the local hub in groups of 500, recording up to 40 new deliveries per scan. |
| `pending` | Return true for a queued delivery under the selected root. An unreadable outbox also returns true to prevent a cleanup decision based on missing data. |
| `drain` | Read up to 20 pending files in insertion order. Re-open and revalidate their paths, digests and idempotency keys. Mark changed files stale. POST a binary body on success and keep transient failures eligible for retry. A permanent HTTP failure or the twentieth failed request triggers a best-effort empty failure marker. Also attempt diagnostics if enabled. |
| `diagnostics` | With `synthetic.run_diagnostics` enabled, submit up to ten pending stderr tails and ten groups of failed tools. A successful response or terminal client error consumes the reported revision. |

The size report uses a private 30-minute cache during `all` and scans afresh for `sizes`. A failed scan can retain an older snapshot. The cleanup fixture reads capacity and free bytes from the registration. Below 35 percent free, files must be at least a day old. Under low space, four hours suffice. The low mark is 15 percent, bounded to 10–40 GiB and at most a quarter of the volume. Held, busy and protected entries stay. A task cache also requires low space and only closed task links. An active child, person owner, failed cleanup or reopened task can veto removal. Directory ownership and live turns are synthetic observations. This does not inspect or retire real worktrees, caches, repositories or container resources.

During `all`, two private marker files reserve separate intervals for low space (30 minutes) and routine sweeps (24 hours). They survive a restart, unlike the reference's in-process timing. The explicit `clean` action exercises the policy immediately. Reports group freed allocation by class and add it to the supplied free-space sample. They do not measure free space on the host. A second snapshot of arriving turns protects a task under review. Lock activity is simulated.

The five file tables are created only when publishing is requested. They follow [the pinned publishing schema](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/files_publish.rs), Apache-2.0. A restart can resume a queued upload. Invalid roots, hardlinks, symlinks and documents above 25 MiB are refused. Path rules are deliberately narrow. Dates come from file modification time. Git commit times, remote history, every publishing source, race-proof traversal under hostile concurrent changes and production timeouts remain unverified.

Synthetic diagnostic events enter through `stderr_tail` and `failed_tool`. The formatter applies explicit nonempty masks before truncation and removes lines matching common sensitive patterns. Stderr retains at most 200 lines and 64 KiB. Each of the 20 retained failed items per attempt can contain up to 40 lines and 4096 bytes of output. Pattern filtering cannot guarantee removal of unrecognized sensitive values. The scheduler fixture has no genuine credentials. Raw subprocess stderr capture and production mask propagation remain separate gaps.
