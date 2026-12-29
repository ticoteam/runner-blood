# Real mode

The runner has two sets of rules. A `.synthetic` file in the working folder keeps every command inside that folder's fixture, exactly as before, whatever `--config` or the environment say. Without the mark, `enroll`, `run`, `status`, `doctor`, `adopt`, `update`, `service`, `live`, `gh`, `git-credential`, `worktree` and `fixture-tools` are real. All other commands still need a fixture. One binary holds everything.

This is experimental. [tests/real_hub.py](../tests/real_hub.py) runs it, and the Rust runner beside it, against Tico's own server on a new database with a stand-in provider, in [its own workflow](../.github/workflows/real-hub.yml). Everything else meets local stand-ins. No live enrollment, hub, account or release has been used, and this repository publishes no binary. The other evidence is `tests/full_transport_auth.py` for the registration, `tests/full_providers_login.py` for provider commands and sign-ins, `tests/full_e2e_real_mode.py` for a whole turn with hub tools, Git, `gh`, the model gateway and the browser, `tests/full_real_scheduler.py` for what must not wait or get lost, and the `tests/real_os_*.py` drivers for services, updates, cgroups, users and full disks on real machines, see [real hosts](real-host.md). Their hosted steps decide the outcome on each revision. The hubs in the three `full_` drivers after the first fail a run that asks for a route they do not know, except the event stream, which they leave out.

| Command | Behavior |
| --- | --- |
| `enroll --url URL --code-file FILE --label LABEL --projects DIR [--environment ENV]` | Exchanges a one-time code for a registration. Retries a lost reply under the same key and drops the device ID for an older hub that refuses it. An existing file is never replaced. |
| `status`, `adopt` | Same output and scope rules as the fixture commands. |
| `doctor` | Checks assignments against this computer. No model calls. |
| `run` | Holds one lock per registration, migrates older state, sends heartbeats and follows events. **It takes no work unless the registration has `"claim_work": true`.** |
| `update --target VERSION --releases URL [--install PATH] [--apply]` | Downloads one named version, checks its SHA-256 and that it starts as that version. Only `--apply` replaces the binary, atomically, keeping the old one for `update --rollback`. |
| `service print\|install [--kind systemd\|launchd]` | Writes a user unit or launch agent. It never loads, starts or stops one. |
| `live browser\|relay` | The [live browser and relays](live.md), one JSON command a line. `run` starts these itself. |
| `git-credential`, `gh` | Ask the running runner for a token for one repository. A turn's Git and `gh` call them. |
| `fixture-tools '${HUB_TOKEN}'` | Tico's hub tools over MCP. It needs `HUB_API_URL`, `HUB_BOT` and `HUB_TOKEN`, and rereads the token before each call, so an ended lease gives `no_active_turn`. |

## During a turn

This applies only with `"claim_work": true`. Only the check of free space runs without it.

| Part | Behavior |
| --- | --- |
| Git | Git and `gh` in a turn ask over a private socket. The attempt's token names the turn and the hub decides which repositories its bot may use. A finished turn is refused. `gh` is offered only where the computer has one. |
| Model gateway | The gateway key stays in the runner. The turn gets a loopback address and a token of its own from one `live relay` child, and both end with the turn. |
| Browser | The hub's browser commands go to a `live browser` child for each profile, eight at most. Profiles are in `state-RUNNER_ID/browsers`. Stopping the runner closes every browser. |
| Leftovers | A process that a turn moved out of its group is found by the turn's mark and stopped after the turn. Marks not yet swept are in `turn-marks.json`, so the next runner stops what a killed one left. The token files of a killed runner go at the next start. |
| Limits | With `TICO_TURN_LIMITS=1` on Linux with a user service manager, each turn runs in a scope of its own. `TICO_TURN_MEMORY_MAX` and `TICO_TURN_CPU_QUOTA` set its limits. Anything in the scope ends with the turn, also a process that dropped its mark. |
| Disk | Free space is checked every ten minutes and written to `disk-space.json`. When it is low, old package caches in the home folder are removed at most once an hour, with the result in `disk-cleanup.json`. A runner that starts with less than 64 MB free removes them first, because its store cannot open on a full disk. |
| Questions | Sign-ins, credential imports, plan work, credential grants and the hub's settings are asked for when the hub's event stream says that they changed, and otherwise every five minutes. Without the stream, or when it has been silent for 55 seconds, each is asked for at its own interval again: 2, 5, 60, 15 and 60 seconds. A sign-in under way is followed every two seconds. `tests/real_idle.py` counts the requests and measures the delays, with the Rust runner beside it. |
| Hub outage | No call to the hub and no check of a command holds the run loop. Each runs beside it, and only the turn that needs the answer waits. |
| Secrets | A turn's own secrets are hidden in everything that leaves it, also when a provider cuts one over several streamed pieces. The end of a piece that could begin a secret waits for the next piece. A saved stream keeps whole masked lines and says how many bytes of pieces it left out. |
| Run limit | `max_run_minutes` of the bot, or 24 hours, shared by a turn and its fallbacks. |
| Stopping | A stop ends the turns at once and gives them back. With `TICO_STOP_DRAIN=1` or `TICO_RUNNER_KIND=docker` the first SIGTERM lets them run for up to 14 minutes, takes nothing new, and keeps heartbeats, plans and tools going. A second one stops at once. |
| Killed runner | Every turn it had recorded is settled once at the next start as interrupted, and the hub gives it out again. Its token is only ever in memory, so it never goes on by itself. A claim that was not recorded yet returns to the hub when its lease ends. The Rust runner does the same. |
| Model gateway restart | A relay that stops is started again at the same address with the same tokens, at first at once and then more and more slowly, up to ten seconds apart. |

## What the hub is told

| Part | Behavior |
| --- | --- |
| Capabilities | `src/capabilities.blood` keeps one list for a real computer. It leaves out several turns of one bot at once, other model and browser exits, Antigravity plans, removing an account, burst machines, compute jobs, inbox rewrites, voice, and the relay and push hints. Without `"claim_work": true` it leaves out all account work too. The drivers compare the whole list. |
| Readiness | `src/checkup.blood` looks for each provider command and asks for its version, looks for the computer's own sign-in, and checks that each bot's folder holds its rules. What it has not seen yet is not reported as ready. |
| A bot's repository | `src/repository_facts.blood` says whether the bot's folder is a repository, at which commit, and whether all of it is published. Git runs beside the loop. The hub refuses to move a bot whose history is only here. |
| Results | A result carries the optional fields that the hub lists in `runners/desired`: session, timings, kind of failure and the reset of a limit. A hub that lists none gets none. |
| Task worktrees | Each heartbeat holds what the last look found in every checkout the hub knows here. See below. |

## A bot's folder

* The folder is `bot-NAME` in the projects folder. The runner does not create it. A bot without one is reported as not ready, and its turn works in an empty folder of its own. Readiness also accepts `emp-NAME`, which a turn uses only when the bot's configuration names it.
* One bot runs one turn at a time, and every turn works in that folder.

## Task worktrees

* The hub asks a computer to remove, restore or prepare a checkout. `src/worktree_desk.blood` runs each round of that work as one child process, `worktree-pass`, and `worktree-copy` for each copy. A turn that would use a checkout waits while it is being changed, and a change waits for such turns.
* A checkout goes only when its commits and files are on the origin: on its task's branch, or in `wip/TASK-LINK`. One with a possible secret, a file such as `.env`, ignored files, a merge under way or edits that Git hides stays, and the hub hears why.
* Commits that only this computer has are copied to `wip/TASK-LINK` while their task is open, soon after a turn and at most every five minutes.
* A checkout of a bot that moved away is saved and removed, and its ignored files move to `.left-behind` beside it. The bot's new computer prepares it again from the task's branch or its copy. So does a computer that follows a retired one.
* Nothing is checked out with less than 5 GB free.
* A look costs one request and runs after a turn, every minute while turns run and every five minutes otherwise. A computer that never had a task worktree makes none.
* There are no mirrors. The base clone in `repos` fetches straight from the origin with the bot's own access, so there is no mirror to refresh through the credential socket. If the origin does not answer, the clone is used as it is and the command says so.

## Files and settings

* The registration is `--config PATH`, then `TICO_RUNNER_CONFIG`, then `~/.config/tico/runner.json`. It is saved as 0600 in a 0700 folder. Its token can be `tico-file:/absolute/path`.
* State lives beside it in `state-RUNNER_ID`, with the lock, SQLite store and update status.
* The hub URL must be an HTTPS origin. Plain HTTP is accepted only for loopback and private one-label hosts.
* TLS is 1.2 or later with certificate and host checks always on. Roots come from `TICO_CA_BUNDLE`, then the system store, then `tico-ca-bundle.pem` beside the binary. A named bundle that cannot be read is an error, not a reason to fall back.
* `TICO_RUNNER_PINNED` and `TICO_RUNNER_SELF_UPDATE=0` refuse `--apply`. A running supervised runner sees an applied update, finishes its work and exits so its manager starts the new binary. Until then, and without a manager, the running process keeps its own version and starts its helpers from the updated file.
* `"clean_caches": false` keeps every cache. `"browser": false` turns the browser off, and `"browser_window": true` shows its window.

## Upgrades on the first run

* An older `runner.sqlite` gains missing columns in place. Unknown tables and all rows stay.
* Google keys, grants and mail copies left by the retired mail job are removed once. Files named by `GOOGLE_SA_KEY` or `GOOGLE_OAUTH_GRANTS` stay, and a link is removed without touching its target.
* An unmarked capacity of four becomes automatic.

## Known gaps

* Compute jobs, side jobs, importers, inbox rewrites and publishing for a bot run only fixture workloads, so a real runner never offers them. An agent's command goes to another computer in the Pool.
* A turn on a Tico model needs the Gateway's key from `runner-gateway-credentials`. This runner never asks for it, because it does not run a bot as a user of its own, and the Rust runner refuses such a turn for the same reason. The gateway grant in `tests/full_e2e_real_mode.py` exercises the relay and is not something a hub sends.
* A limit above 24 hours is kept. The Rust runner shortens it for a turn on a Tico model.
* A credential read that the hub refuses for good fails its turn in plain words. The Rust runner gives the turn back. Both give it back when the hub cannot answer.
* A goal command fails if the hub does not answer its check within 15 seconds.
* One event over two million bytes is refused by the hub, and the turn is then dropped here. The Rust runner loses the same event.
* One frame to a provider is at most four million bytes. What a provider writes to its error output is not kept.
* A person's own chat with the Assistant is given back before it starts, because the runner cannot yet prepare its private folder. The hub ends it after a few tries.
* A bot that is new to this computer does not get a clone of its repository.
* An existing folder is not pulled, a bot's changes to its own rules are not committed, and folders shared from another bot are not copied.
* With a GitHub App, the Rust runner clones each repository of its bots into `repos` ahead of time, reports each clone to the hub, and removes one that nobody used for 30 days. This runner clones a repository for its first worktree, reports nothing about it, and keeps it.
* No profile, screen or maintenance command works outside the fixture.
* Memory and processor load do not hold back a new turn.
* The runner reports version 0.5.4, whatever it was built from.
* The binary has no embedded root list. On macOS it reads `/etc/ssl/cert.pem`, so a CA that exists only in the keychain needs `TICO_CA_BUNDLE`.
* Updates start only from the command. There is no polling, deferral or default release source, and releases carry a checksum but no signature.
* Capacity respects CPU affinity and the CPU and memory limits of cgroup v2, for the runner's own group and those above it. cgroup v1 is not read.
* A turn that runs out of its memory limit ends with the exit code of its program. Nothing says that memory was the reason.
* GitHub and a real gateway have never been used. The tests use fakes for both. The published Claude Code, Codex and Pi commands run whole turns against [made-up vendors](../tests/real_clis.py) on Linux only. Google Chrome is driven directly by [its own checks](../tests/real_chrome.py), while the run loop has only met a made-up browser. Antigravity and every live vendor are untested.
* A relay that stops cuts the calls under way. If another program takes its port before it is back, that turn's later calls fail.
* Tool connections go to the hub's own proxy with the token the hub gave, so a turn never uses the relay's `tool` leases.
* A voice turn's processes carry no mark.
* On a full disk the store fails and the runner ends. Its supervisor starts it again, and turns continue once there is room. The Rust runner stays up, but a turn it took while the disk was full was neither started nor reported within two minutes of there being room again. The test hub does not give a turn out again when its lease ends, so that comparison is not part of the suite.
* An update is checked before it is installed, not after. A new version that starts and then fails needs `update --rollback`.
* macOS removes no caches, because it cannot say whether one is in use. It also hides the environment of its own programs, so a sweep can miss those.
* `doctor` reports a bot as not ready until login facts exist for its account. It does not use the checkup of the running runner.
