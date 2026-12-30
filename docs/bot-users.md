# A user for each bot

On Linux a runner can give every bot a user of its own. Without this setting nothing changes: every turn runs as the runner's own user.

| Setting | Meaning |
| --- | --- |
| `TICO_RUNNER_BOT_UIDS=20000-20999` | Turns it on. The runner must be root. No account of the computer may have a number of the range. |
| `TICO_TURN_LIMITS=1`, `TICO_TURN_MEMORY_MAX`, `TICO_TURN_CPU_QUOTA` | Each turn also gets a systemd scope with these limits. The runner must then be a root service that `TICO_SYSTEMD_UNIT` names. |

It fails closed. The runner does not start when the range, a folder or systemd is not as it has to be, and says why. When the user or the scope of one turn cannot be set up, that turn fails with the reason. It never runs as the runner's user, or without its limits.

## What a bot has

* The first turn, checkout or look at a bot takes the next free number. The owner of `STATE/users/BOT` is the record of it, so a bot has the same user after a restart. That folder is also the bot's `HOME` and holds its scratch folder.
* Its repositories are below `PROJECTS/.bots/BOT`. Bots that share a repository get a clone each.
* Its process has this user and group alone, no privileges, and `no_new_privs`, so `sudo` does nothing for it.
* The credential socket, the relays of its tools and the model Gateway look at who connects, and answer that user only.

The runner stays root. For work in a bot's folders (Git, files, starting a provider) it takes that bot's rights for the moment, so a link that a bot planted leads nowhere that the bot could not go itself. The SQLite store, the relay with the real keys and the vault are used with the runner's own rights. The code is in `src/isolation/users.c` and `src/bot_users.blood`.

## Memory

The child that becomes the provider enters its scope while it is still root, and only then becomes the bot. The runner stays in its service's own group, outside every scope. A turn that ends because its scope ran out of memory says so in plain words.

## Jobs

A compute job gets one of 64 users of its own, which no bot has and which the next job may have after it. Its files are in `STATE/users/.job-N/ID` and are gone before the user is given out again. The process that keeps it takes that user's rights for everything but the record of the job and the hub.

With `TICO_TURN_LIMITS` each job also gets a scope with the memory it asked for. Only then does the computer say that it keeps plain jobs apart (`compute_jobs_v2`). At the end of a job every process of its user is ended, whatever name or environment it gave itself.

Docker is not offered to jobs. Whoever may use Docker on a computer can become root on it and read what every bot has.

## What is different with it

* A turn on Tico's own models works on any such computer. The company's key stays with the relay, and the relay's address answers only the bot it was opened for. The computer reports `isolated`.
* The computer's own sign-in to Claude, Codex or Antigravity belongs to a person, so bots do not get it. They need a plan or a key from the hub.
* A projects folder that already has bots' checkouts, or that others may write in, is refused. Start with an empty one.
* Inbox rewrites are not offered, because they would run as the runner. Task worktrees are not saved, moved or prepared ahead of time.
* The caches in the bots' own folders are not cleaned.
* Removing `STATE/users/BOT` of the bot with the highest number frees that number for the next new bot. Remove its other files too.
* The state folder has to be within every user's reach, so it cannot be below a private `/root`.

On a hosted machine a turn started as fast with a user as without one (medians of 255 and 253 ms), and 15 ms later with a scope.

`tests/real_os_bots.py` and `tests/real_os_bot_limits.py` check this with real users as root.
