# A user for each bot

On Linux a runner can give every bot a user of its own. Without this setting every turn runs as the runner's own user.

On a Tico cloud machine, which `/etc/tico/cloud-machine.json` marks, these are on even without it, as in the Rust runner:

* Turns run with memory and processor limits where the runner is a service of systemd. `TICO_TURN_LIMITS=0` turns them off.
* Jobs run only with these limits. One without Docker runs as the account `tico-job` where the computer has it. One at a time may have Docker, where the computer passes the checks for it.

On every computer the runner reads only plain files of a bot, never waits for one, and takes no text larger than 16 MB. The Rust runner did the same with at most 1 MiB.

| Setting | Meaning |
| --- | --- |
| `TICO_RUNNER_BOT_UIDS=20000-20999` | Turns it on. The runner must be root. No account of the computer may have a number of the range. |
| `TICO_RUNNER_BOT_DOCKER=BOT,BOT` | These bots get [a Docker of their own](#docker). |
| `TICO_TURN_LIMITS=1`, `TICO_TURN_MEMORY_MAX`, `TICO_TURN_CPU_QUOTA` | Each turn also gets a systemd scope with these limits. The runner must then be a root service that `TICO_SYSTEMD_UNIT` names. |

It fails closed. The runner does not start when the range, a folder or systemd is not as it has to be, and says why. When the user or the scope of one turn cannot be set up, that turn fails with the reason. It never runs as the runner's user, or without its limits.

## What a bot has

* The first turn, checkout or look at a bot takes the next free number. The owner of `STATE/users/BOT` is the record of it, so a bot has the same user after a restart. That folder is also the bot's `HOME` and holds its scratch folder.
* Its repositories are below `PROJECTS/.bots/BOT`. Bots that share a repository get a clone each.
* Its process has this user and group alone, no privileges, and `no_new_privs`, so `sudo` does nothing for it.
* The credential socket, the relays of its tools and the model Gateway look at who connects, and answer that user only.

The runner stays root. For work in a bot's folders (Git, files, starting a provider) it takes that bot's rights for the moment, so a link that a bot planted leads nowhere that the bot could not go itself. The SQLite store, the relay with the real keys and the vault are used with the runner's own rights. The code is in `src/isolation/users.c` and `src/bot_users.blood`.

A bot's watchers run as the bot's user. Their credential files are in that user's folder and gone after the run. `bot.yaml` and the watcher's state are read and written with that user's rights, and what the runner has to remember of a run stays its own. What Health says of `bot.yaml` is read as the bot, by one Python for each bot, and a tool server that it names is asked with the bot's rights. Unsaved work is put into Git and taken out again, a folder without its instructions is cloned again, and the worktree of a finished task is looked over and removed as the bot too, each in a child with a time limit. The runner's other files, such as the notes of a crash and of an update, are in the state folder, where no bot may read, change or make anything.

A bot that Tico sets up from a template gets its files from Tico's own Python, which runs as the bot's user too, also in Tico's image. It never sees the computer's registration. The runner asks the hub for what the template needs beforehand, and tells it afterwards which files changed.

The AI commands are installed by a user that is no bot, `.tools`, in Tico's image too. npm and the install scripts run as it, in a new folder that is lent to it, with a home that is empty but for the runner's own `~/.npmrc`, and only when no bot could have written that file. All its programs are ended, the runner takes the folder back as its own, and only then checks it and puts it to use. So every bot can run these commands and none can change them. Where a bot could change the tools folder, nothing is installed. The tools folder has to be within every user's reach. Set `TICO_TOOLS_DIR` when the usual one, beside the registration, is not.

When the disk is low, one child clears the folders of one bot after the other, each as that bot. A link leads it no further than the bot could go, Git is not asked about a folder that has a named pipe in it, and one bot's share of the time is two minutes, plus the end of a Git command that was already running. Only what the runner has itself, and a cloud machine's Docker cache, is cleared with its own rights. Health tries Chromium as a user that is no bot. A program that keeps the runner's rights, such as `docker`, is looked for only in folders that no bot can write.

Health shows the runner's last errors to people who may work with one bot only. Here they leave out what Git or another program said, and anything in quotes or parentheses, because a bot can choose those words. The runner's own log has all of it.

The helper that puts a person's copied text on the clipboard runs as the runner, on the runner's own display. The text goes in through a pipe and is in no argument, variable or file. A bot's turn gets neither the display's address nor its cookie, and it cannot look into a process of another user. In Tico's image there is no display, so nothing is copied.

## Memory

The child that becomes the provider enters its scope while it is still root, and only then becomes the bot. The runner stays in its service's own group, outside every scope. A turn that ends because its scope ran out of memory says so in plain words.

## Jobs

A compute job gets one of 64 users of its own, which no bot has and which the next job may have after it. Its files are in `STATE/users/.job-N/ID`. All of `STATE/users/.job-N`, and what the user has in places like `/tmp`, is gone before the user is given out again. The next job checks this once more before it starts. A user that cannot be cleaned rests for ten minutes, and the job takes another one. The process that keeps it takes that user's rights for everything but the record of the job and the hub.

With `TICO_TURN_LIMITS` each job also gets a scope with the memory it asked for. Only then does the computer say that it keeps plain jobs apart (`compute_jobs_v2`). At the end of a job every process of its user is ended, whatever name or environment it gave itself.

Docker is not offered to jobs here. Whoever may use Docker on a computer can become root on it and read what every bot has.

## Docker

No bot gets the computer's own Docker, for the same reason. A bot that `TICO_RUNNER_BOT_DOCKER` names has a rootless one: `dockerd-rootless.sh` as the bot's user, started and stopped with the runner. `DOCKER_HOST` leads its turns there. Images and containers are in the bot's `HOME`, and a container outlives its turn. A turn that comes with the runner's start waits up to 40 seconds for it.

The computer needs the packages `docker-ce-rootless-extras`, `uidmap` and `slirp4netns`, `/etc/subuid` and `/etc/subgid`. Limits such as `docker run --memory` have no effect, because the user of a bot has no service manager. On Ubuntu 24.04 AppArmor must allow `rootlesskit` to make user namespaces, which its own profile does. Without these the bot's turns run without Docker, and the runner's log and `HOME/.docker-daemon.log` say why. The numbers of the containers' users begin at 1000000000. The daemon sees lists of accounts that have the bot in them, and the computer's own lists stay as they are.

The limits of a turn do not count what its containers use. The daemon has no `no_new_privs`, because `newuidmap` needs its rights. `tests/real_os_bot_docker.py` checks this with real containers.

## In Tico's Docker image

The image starts its runner as `ticorun` and names the one user of all bots in `TICO_RUNNER_BOT_UID`. This runner then does as the Rust one:

* Every turn is that user, except a turn on Pi or on a Tico model. Such a turn has a user that no other bot has, so nobody reads the key in its settings. Its number is 20000 or higher and stays its bot's, where the Rust runner lends one of 10100 to 10163 for each turn. That keeps two such turns of one bot apart only on paper: they have the same checkout, key and memory. What a turn leaves running is found by its mark here.
* Each checkout has a group of its own, from 30000 on, and nobody else gets in. A turn with a user of its own gets the groups of the checkouts it works in. The shared user owns every checkout, so ordinary turns can still reach those of other bots. The base repositories in `repos` stay open to the group of all bots.
* The runner cannot see where a program of another user works. While one of a turn with a user of its own runs, no idle worktree and no unused clone that it might be in is removed.
* Before such a turn and after it a child of the runner gives the files to the shared user, also at the next start when the runner was killed.
* A person's own chat gets a copy of the bot's folder. It is the shared user's, with the computer's own sign-in, until it really goes on with Pi or a Tico model. Then the copy goes to that turn's own user, closed to all others, and back before it is removed.
* A sign-in started in Tico, a check of a login and its renewal run as the bots' shared user, so its files stay the bots' to read. The same holds for the logins below a folder that `profile add` made: the folder is the runner's, and the runner gives the logins in it to the shared user before it uses them, once. `PROJECTS/secrets` is the runner's alone. It makes that folder at its start, and does not start when the folder is somebody else's.
* At the Git desk one bot holds at most 16 questions at a time, and connections that ask nothing give way. So no bot keeps the others from their tokens.

A runner that is root may set `TICO_RUNNER_BOT_UID` and `TICO_RUNNER_BOT_GID` as well, on Linux and with a user from 1000 on. Lower numbers and group 0 are refused, because they are the system's own accounts, such as `daemon` or `www-data`; the Rust runner took them. It then does the same outside the image.

Docker is not offered in the image. `tests/real_image.py` checks all this in the published image, and that the attacks work without the protection.

## What is different with it

* A turn on Tico's own models works on any such computer. The company's key stays with the relay, and the relay's address answers only the bot it was opened for. The computer reports `isolated`.
* The computer's own sign-in to Claude, Codex or Antigravity belongs to a person, so bots do not get it. They need a plan or a key from the hub. A key for Claude that Tico keeps for the computer or the company counts too. The runner alone can open `PROJECTS/secrets`, where these keys lie, and puts one only into a turn on Claude.
* A projects folder that already has bots' checkouts, or that others may write in, is refused. Start with an empty one.
* Inbox rewrites are not offered, because they would run as the runner. Task worktrees are not saved, moved or prepared ahead of time.
* No repository is cloned ahead of time, because each bot has clones of its own. The first task in one waits for its clone. In the image they are cloned ahead, by the bots' shared user.
* A number is never given out twice, also after `STATE/users/BOT` was removed. Remove the bot's other files too.
* The state folder has to be within every user's reach, so it cannot be below a private `/root`.

On a hosted machine a turn started as fast with a user as without one (medians of 255 and 253 ms), and 15 ms later with a scope.

`tests/real_os_bots.py` and `tests/real_os_bot_limits.py` check this with real users as root. `tests/real_apart.py` runs the ordinary real suites with it.
