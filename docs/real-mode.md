# Real mode

The runner has two sets of rules. A `.synthetic` file in the working folder keeps every command inside that folder's fixture, exactly as before, whatever `--config` or the environment say. Without the mark, `enroll`, `run`, `status`, `doctor`, `adopt`, `update`, `service`, `live`, `gh`, `git-credential`, `worktree`, `profile` and `fixture-tools` are real. All other commands still need a fixture. One binary holds everything.

This is experimental. [tests/real_hub.py](../tests/real_hub.py) runs it, and the Rust runner beside it, against Tico's own server on a new database with a stand-in provider, in [its own workflow](../.github/workflows/real-hub.yml). [tests/real_jobs.py](../tests/real_jobs.py) does the same for the work around a turn, in [another](../.github/workflows/real-jobs.yml). Everything else meets local stand-ins. No live enrollment, hub, account or release has been used, and this repository publishes no binary. The other evidence is `tests/full_transport_auth.py` for the registration, `tests/full_providers_login.py` for provider commands and sign-ins, `tests/full_e2e_real_mode.py` for a whole turn with hub tools, Git, `gh`, the model gateway and the browser, `tests/full_real_scheduler.py` for what must not wait or get lost, and the `tests/real_os_*.py` drivers for services, updates, cgroups, users and full disks on real machines, see [real hosts](real-host.md). Their hosted steps decide the outcome on each revision. The hubs in the three `full_` drivers after the first fail a run that asks for a route they do not know, except the event stream, which they leave out.

| Command | Behavior |
| --- | --- |
| `enroll --url URL --code-file FILE --label LABEL --projects DIR [--environment ENV]` | Exchanges a one-time code for a registration. Retries a lost reply under the same key and drops the device ID for an older hub that refuses it. An existing file is never replaced. |
| `status`, `adopt` | Same output and scope rules as the fixture commands. |
| `doctor` | Checks assignments against this computer. No model calls. |
| `run` | Holds one lock per registration, migrates older state, sends heartbeats and follows events. **It takes no work unless the registration has `"claim_work": true`.** |
| `update --target VERSION --releases URL [--install PATH] [--apply]` | Downloads one named version, checks its SHA-256 and that it starts as that version. Only `--apply` goes on to use it. The installed version then starts the new one on trial, and installs it, atomically, once it has reached the hub and run for a minute. The old one stays for `update --rollback`, which also ends a trial. A supervised runner also follows the version its hub wants by itself, see [updates](#updates). |
| `service print\|install [--kind systemd\|launchd]` | Writes a user unit or launch agent. It never loads, starts or stops one. |
| `live browser\|relay` | The [live browser and relays](live.md), one JSON command a line. `run` starts these itself. |
| `profile add NAME [--share-operator]`, `profile list`, `profile login NAME RUNTIME` | A folder of logins that belong to the runner and not to the person. Turns, the sign-in report and a sign-out use it once it is the registration's `default_profile`. It touches this computer only. |
| `git-credential`, `gh` | Ask the running runner for a token for one repository. A turn's Git and `gh` call them. |
| `fixture-tools '${HUB_TOKEN}'` | Tico's hub tools over MCP. It needs `HUB_API_URL`, `HUB_BOT` and `HUB_TOKEN`, and rereads the token before each call, so an ended lease gives `no_active_turn`. |

## During a turn

This applies only with `"claim_work": true`. Only the check of free space runs without it.

| Part | Behavior |
| --- | --- |
| Git | Git and `gh` in a turn ask over a private socket. Where the hub says that the company has no GitHub App, this computer's own Git helpers and `gh` sign-in answer instead. The attempt's token names the turn and the hub decides which repositories its bot may use. A finished turn is refused. `gh` is offered only where the computer has one. |
| Model gateway | The gateway key stays in the runner. The turn gets a loopback address and a token of its own from one `live relay` child, and both end with the turn. |
| Browser | The hub's browser commands go to a `live browser` child for each profile, eight at most. `upload` and `copy` are answered with `unsupported`. Profiles are in `state-RUNNER_ID/browsers`. Stopping the runner closes every browser. |
| Leftovers | A process that a turn moved out of its group is found by the turn's mark and stopped after the turn. Marks not yet swept are in `turn-marks.json`, so the next runner stops what a killed one left. The token files of a killed runner go at the next start. |
| Users | With `TICO_RUNNER_BOT_UIDS` on Linux a runner that is root gives every bot a user of its own, see [a user for each bot](bot-users.md). |
| Limits | On a Tico cloud machine whose bots have no users, and elsewhere with `TICO_TURN_LIMITS=1`, on Linux with a user service manager, or as a root service with a user for each bot, each turn runs in a scope of its own. `TICO_TURN_LIMITS=0` turns it off. `TICO_TURN_MEMORY_MAX` and `TICO_TURN_CPU_QUOTA` set its limits. Anything in the scope ends with the turn, also a process that dropped its mark. A turn that ran out of its memory says so. |
| Open files | The runner raises its own soft limit on open files at the start, to 10,240 or to the hard limit when that is lower. Turns and the browser get the limit the runner was started with. Small helpers such as `git` keep the raised one. `tests/real_os_files.py` runs sixty turns at once in a service that starts with 256. |
| Disk | Free space of the home folder's volume is checked every ten minutes and written to `disk-space.json`. Another volume that holds the projects is not watched. When it is low, old package caches in the home folder are removed at most once an hour, with the result in `disk-cleanup.json`. A runner that starts with less than 64 MB free removes them first. The runner keeps 16 MB for itself in `reserve`. With less than 4 MB free beside it, or without it, no turn begins, and no job that may run only once. A full disk costs the reserve, so that running turns can still be saved and reported. If that is used up too, a write waits ten seconds. Then the runner stops its turns, waits for room, starts afresh by itself and reports them as after a crash. |
| Questions | Sign-ins, credential imports, plan work, credential grants and the hub's settings are asked for when the hub's event stream says that they changed, and otherwise every five minutes. Without the stream, or when it has been silent for 55 seconds, each is asked for at its own interval again: 2, 5, 60, 15 and 60 seconds. A sign-in under way is followed every two seconds. The names of the company and the app are asked for once, at the start. When a bot becomes ready, work is asked for at once. `tests/real_idle.py` counts the requests and measures the delays, with the Rust runner beside it. |
| Stop of one turn | The hub says that a turn must stop only in the answer to a renewal, which a turn sends every ten seconds. When the event stream says `renew` for a bot, its turns renew at once. The case `stop_hint` of `tests/full_real_scheduler.py` covers this. Without the stream or with an older hub the next renewal finds out. |
| Hub outage | No call to the hub and no check of a command holds the run loop. Each runs beside it, and only the turn that needs the answer waits. |
| Secrets | A turn's own secrets are hidden in everything that leaves it, also when a provider cuts one over several streamed pieces. The end of a piece that could begin a secret waits for the next piece. A saved stream keeps whole masked lines and says how many bytes of pieces it left out. |
| Long replies and events | A reply over the hub's 200,000 characters is cut at its end and says so. An event over two million bytes is replaced by a short one, and the turn goes on. The Rust runner loses that turn. |
| Error output and failed calls | The end of what a provider wrote to its error output, and each failed tool call, go to the hub after the turn with the turn's secrets hidden. Until the program ends, its error output is in a file in the state folder that only the runner's user can read. A lost upload never costs the turn its result. |
| Background commands | A Claude turn that has answered and waits only for commands it started ends after `background_wait_s` of its bot, five minutes when unset and never when 0. The commands run on until they end or the run limit is over, also when the runner restarts. The hub then gets one report with their exit codes and the end of their output, and wakes the bot. The exit code is unknown on a Mac and after a restart, and after a restart the output is withheld if the turn had secrets. |
| Tico models | On a Tico cloud machine, which an administrator marks in `/etc/tico/cloud-machine.json`, and on one where each bot has a user of its own, the runner asks for the Gateway's key and keeps it. Anywhere else such a turn is refused. |
| Company fallback | A turn whose login is out of quota, and whose bot names no fallback, goes on with the company's next provider that is ready here. A login that only a key signs in is left out, because a key costs money for every word. The runner asks for the owner's choice and for the limits that the hub saved at the start, every minute and when the hub says that they changed. |
| A key for Claude | A key that Tico keeps for this computer comes first, then one in `secrets/_shared.env` or the runner's environment, then the company's. The last two count only where Claude has no login. A bot's own key or plan goes before all of them. The hub hears the name of the variable and never its value, and only Claude's turns get it. |
| Sandboxed kernel | With `TICO_SANDBOX_RUNTIME=gvisor` a browser starts without a sandbox of its own, which gVisor cannot give it. |
| Run limit | `max_run_minutes` of the bot, or 24 hours, shared by a turn and its fallbacks. |
| Stopping | A stop ends the turns at once and gives them back. With `TICO_STOP_DRAIN=1` or `TICO_RUNNER_KIND=docker` the first SIGTERM lets them run for up to 14 minutes, takes nothing new, and keeps heartbeats, plans and tools going. A second one stops at once. |
| Killed runner | Every turn it had recorded is settled once at the next start as interrupted, and the hub gives it out again. Its token is only ever in memory, so it never goes on by itself. A claim that was not recorded yet returns to the hub when its lease ends. The Rust runner does the same. |
| Model gateway restart | A relay that stops is started again at the same address with the same tokens, at first at once and then more and more slowly, up to ten seconds apart. |

## Between turns

| Part | Behavior |
| --- | --- |
| Holding back | A turn waits while memory is 85 percent full or the kernel says that work stalls on it (Linux). A container's, a service's or a slice's limit counts as the computer's when it leaves less room. A turn that started in the last 20 seconds counts as 300 MB still to come, so a burst starts only as many turns as fit, one at least. Idle providers without background work end one by one while a turn waits. The hub is told why, and the turn starts when there is room. |
| Readings | Processor, memory, disk and the busiest programs go to the hub, which chooses a computer of the Pool by them. |
| Plain compute jobs | A command from the Pool runs as this runner's own user with its files, log, limits and result. It gets none of the runner's keys. A runner that restarts ends what was left, and runs a job again only when the job allows it. Where each bot has a user, [each job has one too](bot-users.md#jobs). |
| Importers | With `TICO_SIDE_JOBS=1`, as in Tico's image, the runner keeps the meeting importers and the Close import running while they are wanted, and starts one again after a crash. |
| Inbox summaries | Short prompts of the hub are answered with Claude or Codex on the asking person's own plan, in a home that is deleted after each one. |
| Files | After a turn, the reports and artifacts in its bot's folder are published to Tico once. What could not be sent is tried again. |
| Idle exit | With `TICO_IDLE_EXIT_SECS` the runner ends with code 0 after that long without work. Every other clean end then carries `TICO_RESTART_EXIT_CODE`. |

## What the hub is told

| Part | Behavior |
| --- | --- |
| Capabilities | `src/capabilities.blood` keeps one list for a real computer. It leaves out other model and browser exits, Antigravity plans, burst machines, voice, the screen, and the relay hints. It says that compute jobs are confined only where they have users and limits. Without `"claim_work": true` it leaves out the push hints, compute jobs, inbox rewrites and all account work too. The drivers compare the whole list. |
| Readiness | `src/checkup.blood` looks for each provider command and asks for its version, looks for the computer's own sign-in, and checks that each bot's folder holds its rules. It says whether the installed Claude Code or Codex takes goals and which commands a chat can offer, with the skills and commands of the bot's own repository. The text of each bot's `AGENTS.md` goes along when it changed. What it has not seen yet is not reported as ready. |
| A bot's repository | `src/repository_facts.blood` says whether the bot's folder is a repository, at which commit, and whether all of it is published. Git runs beside the loop. The hub refuses to move a bot whose history is only here. |
| Results | A result carries the optional fields that the hub lists in `runners/desired`: session, timings, kind of failure and the reset of a limit. A hub that lists none gets none. |
| Task worktrees | Each heartbeat holds what the last look found in every checkout the hub knows here. See below. |

## A bot's folder

The run loop never waits for Git. It starts `tico-runner folder` for each step and goes on with other work. [tests/bot_folder.py](../tests/bot_folder.py) checks what each step does to files.

* The folder is `bot-NAME` in the projects folder, or `emp-NAME` when only that one is there. A branch of another bot works in its original's folder.
* One that is missing is cloned beside its place and takes it with one rename. Health says that the clone is under way or why it failed, and a failed one is tried again after two minutes. Git gets the bot's token through the credential socket. Where the company gives none, the computer's own sign-in is used.
* Before a turn the folder is fetched and moved forward, only when it has no unsaved work and no other turn is in it. When the two histories went apart, both stay and the bot is told how to join them. A folder that people's branches share puts its own commits on top instead.
* A person's chat does not wait for that fetch when this runner fetched or pushed the folder less than five minutes ago. (`"chat_fetch_ms"` in `runner.json` can make that time shorter, never longer.) It starts on what is here, and once the model has its prompt a fetch beside it brings the newest files for the next chat, into `refs/tico/fetched/`, which the running turn does not see. The first chat after a restart or a new placement fetches first. So does one after a fetch beside a turn failed, after the remote's branch was rewritten, or after the hub told of a push that no fetch has followed yet. So does every task, every folder that branches share, and every turn no person waits for. One task turn fetches its repository once, for the bot's folder and the worktree together, when both come within 15 seconds. [src/fetch_fresh.blood](../src/fetch_fresh.blood) has the rule and [tests/folder_fetch.py](../tests/folder_fetch.py) checks it with a whole runner.
* A task works in its own worktree, `sessions/bot-NAME/TASK`, on the branch `tico-session/TASK`, so several tasks of one bot run at once. Every other turn, and a task that can have no worktree, works in the bot's folder, one at a time and people first.
* A person's own chat works in a copy of the committed files that is made anew for each turn. The copy has no remote. Its turn gets no GitHub token, no SSH agent and none of the computer's Git helpers. What is written in it is not kept.
* After a turn, secrets it was given are masked in changed text files. A file of more than 50 MB, or one with a secret that cannot be masked, stays out of the runner's own commit, and the reply names it. A task's `memory/` and `knowledge/` are committed for it.
* Then the branch is pushed, never by force. A commit that holds a secret stays on this computer, with everything after it, until the history no longer contains it, also after a rebase. What a turn committed before its runner died, or before a look over it failed, stays too, until a turn that was given the same credentials has looked at it. Nothing is pushed either while the runner cannot read its own notes about a checkout, even when Git can read it. A finished task's worktree is removed when all of it is on the remote and its reports are in Tico. It stays on the computer if a file could not be sent within five minutes, or if a command of the turn still runs in it.
* Every minute the runner looks for worktrees that no turn's end took away ([src/session_sweep.blood](../src/session_sweep.blood)). It asks the hub which tasks are finished and removes theirs. A bot with 30 loses the ones it used longest ago until a new task finds a place. A bot that now works on another computer loses those nobody touched for a day, at most ten in one look. One with a file in no commit stays, except for what a build made, and so does one that a turn, a kept provider, a command, a file to publish or any other program still needs. A task that is not finished keeps its commits on its branch and gets its worktree back with its next turn. What had to stay is looked at again after an hour. Every half hour a process of its own measures them all for Health.
* Before each turn the runner brings `AGENTS.md` up to date in the folder that the turn uses: Tico's own section is the current one, an older `AGENT.md` becomes `AGENTS.md`, and a `state.md` moves to `memory/archive`. What changed is one commit, in the same words as the Rust runner's, so either runner leaves the other nothing to change. Without the installation's name from the hub, or when the file cannot be changed, the turn goes on and the log says why.
* A bot made from a template follows the catalog that Tico ships. This program carries no templates: it asks Tico's own Python, `runner_support ... catalog`, with the request that the Rust runner sends. A built-in bot that has no repository anywhere is set up that way, and Health says why when it cannot be. The files of every such bot are compared with its template once per start of the runner, before its first turn in the folder. Refreshed files are pushed before a task's worktree starts from the origin. A computer without Tico's own files leaves the templates out. `TICO_VERSION` names the release and `TICO_CATALOG_DIR` another catalog. A failure is a line in the log, never a failed turn.
* A move that was killed halfway is taken back at the next turn. A file that somebody changed since then stays as it is.

## Task worktrees

* The hub asks a computer to remove, restore or prepare a checkout. `src/worktree_desk.blood` runs each round of that work as one child process, `worktree-pass`, and `worktree-copy` for each copy. A turn that would use a checkout waits while it is being changed, and a change waits for such turns.
* A checkout goes only when its commits and files are on the origin: on its task's branch, or in `wip/TASK-LINK`. One with a possible secret, a file such as `.env`, ignored files, a merge under way or edits that Git hides stays, and the hub hears why.
* Commits that only this computer has are copied to `wip/TASK-LINK` while their task is open, soon after a turn and at most every five minutes.
* A commit that has to stay on this computer goes into no copy and no saved branch. After a turn, every checkout that the hub gave it or that it made is looked through like the bot's folder. [src/commit_guard.blood](../src/commit_guard.blood) has the one way out: it asks about the exact commit just before it is pushed. The hub hears once why a copy or a cleanup is held back. The copy is not tried again until a look, which asks no remote, finds that the commit may go. A checkout with unsaved files stays too when a turn that was given secrets was cut off in it.
* A checkout of a bot that moved away is saved and removed, and its ignored files move to `.left-behind` beside it. The bot's new computer prepares it again from the task's branch or its copy. So does a computer that follows a retired one.
* Nothing is checked out with less than 5 GB free.
* A look costs one request and runs after a turn, every minute while turns run and every five minutes otherwise. A computer that never had a task worktree makes none.
* There are no mirrors. The base clone in `repos` fetches straight from the origin with the bot's own access, so there is no mirror to refresh through the credential socket. If the origin does not answer, the clone is used as it is and the command says so.

## Files and settings

* The registration is `--config PATH`, then `TICO_RUNNER_CONFIG`, then `~/.config/tico/runner.json`. It is saved as 0600 in a 0700 folder. Its token can be `tico-file:/absolute/path`.
* State lives beside it in `state-RUNNER_ID`, with the lock, SQLite store and update status.
* The hub URL must be an HTTPS origin. Plain HTTP is accepted only for loopback and private one-label hosts.
* TLS is 1.2 or later with certificate and host checks always on. Roots come from `TICO_CA_BUNDLE`, then the system store, then `tico-ca-bundle.pem` beside the binary. A named bundle that cannot be read is an error, not a reason to fall back.
* `TICO_RUNNER_PINNED` and `TICO_RUNNER_SELF_UPDATE=0` refuse `--apply` and stop the runner from following its hub. A version that was rolled back is left alone for six hours. One of them has to be set to stay on the older one. A running supervised runner sees an applied update, finishes its work and exits so its manager starts it again, with the new version on trial. Without a manager the running process keeps its version until somebody restarts it.
* `"clean_caches": false` keeps every cache. `"browser": false` turns the browser off, and `"browser_window": true` shows its window.

## Updates

[src/release_desk.blood](../src/release_desk.blood) does this. `tests/full_transport_auth.py` and the `tests/real_os_*.py` drivers check it against made-up releases.

* The hub names the wanted release in `runners/desired`, which the runner reads at the start, when the event stream says that it changed, and on a timer otherwise.
* The release comes from `TICO_RUNNER_RELEASES`, then `"releases"` in `runner.json`, then the releases page of this repository. This repository has published none. A development build follows only where a source is named.
* The download is checked like that of `update`. The runner then takes no new turn, lets the running ones finish, or gives them back after `drain_timeout_seconds` when that is set, and exits for its manager. A failed try waits 2, 5, 15, 30 and then 60 minutes.
* The installed version then has the new one on trial, as after `update --apply`. One that does not last or does not reach the hub is undone. The hub hears why, and the runner leaves that version alone for six hours.
* A runner without a manager, or in Docker, reports `blocked` and changes nothing. The Rust runner's image had an updater beside it, which this repository does not have.

## Upgrades on the first run

* An older `runner.sqlite` gains missing columns in place. Unknown tables and all rows stay.
* Google keys, grants and mail copies left by the retired mail job are removed once. Files named by `GOOGLE_SA_KEY` or `GOOGLE_OAUTH_GRANTS` stay, and a link is removed without touching its target.
* An unmarked capacity of four becomes automatic.

## Known gaps

* A compute job that asks for Docker goes to another computer. This runner claims that a plain job is kept out of Docker and to its memory (`compute_jobs_v2`) only with [a user for each bot and limits](bot-users.md#jobs). Elsewhere jobs run as the runner's own user, while the Rust runner can give them one of their own.
* A user for each bot needs Linux and a runner that is root, and has gaps of its own, see [a user for each bot](bot-users.md). The Rust runner has one user for all bots, and gives a user per turn only to Pi and to turns on Tico models. In Tico's Docker image this runner does the same.
* Not built for real use, so not offered: voice, another computer as the exit for models or the browser, a second Antigravity plan, the computer's screen, burst machines, and a virtual display for a turn.
* Older computers' secrets are not moved into the vault.
* A runner that ends by a trap or a fatal signal leaves one line in `crash.txt`. Its next start sends the version and, for a trap, the source file and line. The same crash is sent once an hour at most. An end by `kill -9`, for want of memory or with a power cut leaves nothing to send, and neither does one on a full disk whose `reserve` is used up. A version that crashed on trial is named in the report, also when the version before it sends that.
* Inbox summaries are not answered with Antigravity. The Codex path is covered by unit tests only.
* A file of a turn whose runner was killed before the scan is published with the bot's next turn.
* A limit above 24 hours is kept. The Rust runner shortens it for a turn on a Tico model.
* A credential read that the hub refuses for good fails its turn in plain words. The Rust runner gives the turn back. Both give it back when the hub cannot answer.
* An OpenAI key that Tico keeps for this computer signs its Codex in, and a changed or removed one follows. One that the operator put on the computer (`_shared.env`, or the environment) signs Codex in where it has no login at all and a bot there uses Codex. As with the Rust runner, a new key in that place does not replace the login that the old one made.
* The email and plan of a login come from `claude auth status` and from Codex's app server, with each check of the logins every five minutes. A ChatGPT login that can no longer be renewed is then shown as missing. The app server runs as the runner's own user.
* A refresh of a Claude plan with a setup token spends a few tokens of that plan, as with the Rust runner, because such a token may only run prompts.
* A goal command fails if the hub does not answer its check within 15 seconds.
* As many idle providers are kept for their next turn as this computer runs turns at once, eight at least. The Rust runner counts Pi apart from the others, this one counts them together. It also goes back to eight on Linux while 85% of the memory is in use, or when the open file limit leaves no room.
* One frame to a provider is at most four million bytes.
* A bot has at most 30 task worktrees. For the next task the runner removes the ones that have been idle longest: no process works in them, every commit is on the remote and there is no other work in them. The branch stays. If none can go, the new task works in the bot's folder. The Rust runner also removed worktrees with unsaved work after it had put that work in a Git reference. This runner keeps them.
* With a GitHub App, each repository of this computer's bots is cloned into `repos` ahead of time and fetched every 15 minutes, one after another. The heartbeat reports each clone. A failure waits 5 minutes, then longer, up to 6 hours, and a restart tries again at once. A clone that the hub has not listed for 30 days is removed unless it has a worktree, a file or a commit that is nowhere else, or a program works in it. The runner keeps no private mirror beside the clone, which the Rust runner did.
* No screen, flight or maintenance command works outside the fixture.
* `version` is 0.5.4, the number of the protocol. The Rust runner sends the same one. The hub reads `release`, which is `dev` here.
* The binary has no embedded root list. On macOS it reads `/etc/ssl/cert.pem`, so a CA that exists only in the keychain needs `TICO_CA_BUNDLE`.
* Releases carry a checksum but no signature. [old-runner-parity.md](old-runner-parity.md) lists everything else that the Rust runner of v0.6.618 did and this one does not.
* Capacity respects CPU affinity and the CPU and memory limits of cgroup v2, for the runner's own group and those above it. cgroup v1 is not read.
* GitHub and a real gateway have never been used. The tests use fakes for both. The published Claude Code, Codex and Pi commands run whole turns against [made-up vendors](../tests/real_clis.py) on Linux only. Google Chrome is driven directly by [its own checks](../tests/real_chrome.py), while the run loop has only met a made-up browser. Antigravity and every live vendor are untested.
* A relay that stops cuts the calls under way. If another program takes its port before it is back, that turn's later calls fail.
* Tool connections go to the hub's own proxy with the token the hub gave, so a turn never uses the relay's `tool` leases.
* A voice turn's processes carry no mark.
* Room is noticed for the store of the runner. A program inside a turn meets the full disk itself, as it does under the Rust runner. That one keeps taking turns it cannot save. It neither starts nor reports them, so each ends as failed once its lease has lapsed three times. A turn whose provider is being launched at the moment the disk fills up ends as failed here too.
* A new version on trial is undone when it ends three times soon after its start, or when the hub answers the version before it for 180 seconds and never hears from the new one. A computer that is offline or has a full disk waits. A power cut leaves the old version installed, and the trial goes on at the next start. A version that fails later than that needs `update --rollback`. What a new version changed in the store is not taken back. Without a state folder there is nothing to try a version with, and it is installed at once. A version from before trials existed cannot say that it works, so going back to one is undone as well. After a successful trial the old version waits as a small parent process until the next restart.
* macOS removes no caches, because it cannot say whether one is in use. It also hides the environment of its own programs, so a sweep can miss those.
* `doctor` reports a bot as not ready until login facts exist for its account. It does not use the checkup of the running runner.
