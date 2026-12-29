# Real credentials, remotes, disk and bot users

This page covers the code that can act on a real computer, and what still separates it from the [pinned runner](https://github.com/ticoteam/tico/tree/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src). The commands on this page still need the guarded fixture directory. A runner in [real mode](real-mode.md) uses the same code in its run loop for Git credentials, `gh`, disk space and leftover processes.

**Evidence:** none so far. This code was written without a compiler, as builds run only on hosted workers. Until a hosted run passes, read each row as intent. The Linux-only C branches have not been syntax checked either.

## Credentials and gh

`runner.json` with `"git_credentials": "socket"` selects this path. Without it, `git-credential` gives the synthetic reply and `gh` is refused.

| Reference | Here | Check in `tests/full_git_creds_disk.py` |
| --- | --- | --- |
| `gitcred.rs` socket | `worktree credential-serve` answers a set number of requests on a mode 0600 socket. It checks the caller's user, the bearer, the purpose, the expiry and the repository. | `credentials` |
| `gitcred.rs` helper | `get` prints a token or `quit=true` with one line on stderr. `store` and `erase` do nothing. Other hosts and plain HTTP get no output. | `credentials`, including `git credential fill` |
| Token order | Other-company token, held token with ten minutes left, socket, then the token the turn started with. | `credentials` |
| `gh` shim | Finds the repository from flags, addresses, `api` paths, `GH_REPO` or the origin. Replaces itself with the configured `gh`, which sees only the chosen token. | `shim`, with a fake `gh` |

In real mode the socket is the run loop's own and the tokens come from the hub. `tests/full_e2e_real_mode.py` covers that, including `gh` as the program's own name. Gap: mail access.

## Remotes and adoption

Requests come from `.remote-request.json`. One lock per repository is held across processes, for at most ten seconds of waiting.

| Action | Rule | Check |
| --- | --- | --- |
| `fetch-remote` | Moves only the tracking ref, and reports a rewritten branch. | `remotes` |
| `push-remote` | Refuses `main` and `master`, and any remote commit the checkout lacks. Uses a lease and reads the branch back. | `remotes` |
| `adopt-remote` | Records an existing clone without changing it. Refuses hooks, shared objects, locks, links, another origin and any setting outside a short list. | `adoption` |

`local` transport reaches only bare repositories in the fixture's `remotes/` folder. `https` reaches only `github.com` and needs `git_credentials`. No test uses `https`.

Merge recovery already proves a conflict is untouched before it acts, see [worktrees](worktrees.md). Whether a bot recovers without being asked is still a per-bot setting in the scheduler.

## Disk

`worktree clean-disk` reads `.disk-request.json`. A `total` of zero asks `statvfs`. Cleaning starts below 35% free and gets stricter below 15%, with limits for small and large volumes. Finished task checkouts go first, through their existing proof, and only when space is low. Then temporary folders and package caches go, oldest first, until there is enough room.

These always stay: listed paths, links, hidden entries, sign-ins and keys, mounts, sockets, Git checkouts, other users' files, recent files, and anything a process uses. The C side checks again at the moment of removal. The `disk` check covers these except mounts and other users' files. The one exception for hidden entries is a removal that was cut short: a folder named `.tico-removing-PID-INODE` whose process is gone and whose inode is the one in its name. It has to pass the same checks, four hours of age included. The `interrupted` check kills a clean-up half way and covers folders that only look like one.

Gaps:

* Only Linux can say whether a folder is in use. On macOS nothing is removed unless the fixture vouches for it.
* Some caches stay that the reference would remove, as any secret-looking file name keeps the whole cache.
* `git worktree prune` is not run, because recovery records need the registrations.
* Docker means only an opt-in `builder prune` through a program inside the fixture. Containers are not swept.

## Bot users, environment and sweeping

These are operations of the `isolation` command.

| Operation | Rule | Check in `tests/full_os_isolation.py` |
| --- | --- | --- |
| `launch` | Starts a program with only the allowed settings, in its own session, and ends its group afterwards. | `launching` |
| `launch` with `uid` | Root drops to the bot user for good. Any other user runs as itself and says `unprivileged`, or refuses when `strict`. | `identity`, for the fallback and refusal only |
| `sweep_turn` | Finds what a turn left by its mark, asks it to stop, then insists. Each process is matched by number and start time. | `sweeping` |
| `adopt` | Hands a tree to the bot user, or only sets permissions without root. Refuses hard links and never follows links. | `adopting`, without root |

Gaps: dropping to a bot user, changing owners and cgroup tracking need root and have no test. Group 0 is refused for a bot user, although the reference allows it. No access control lists are written: sharing uses the group and the setgid bit. On macOS the system hides the environment of its own programs, so a sweep leaves those running.
