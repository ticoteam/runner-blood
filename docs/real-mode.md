# Real mode

The runner has two sets of rules. A `.synthetic` file in the working folder keeps every command inside that folder's fixture, exactly as before, whatever `--config` or the environment say. Without the mark, `enroll`, `run`, `status`, `doctor`, `adopt`, `update`, `service`, `live`, `gh`, `git-credential` and `fixture-tools` are real. All other commands still need a fixture. One binary holds everything.

This is experimental. It has only run against local stand-ins. No live enrollment, hub, account, release or service manager has been used, and this repository publishes no binary. The evidence is `tests/full_transport_auth.py` for the registration, `tests/full_providers_login.py` for provider commands and sign-ins, `tests/full_e2e_real_mode.py` for a whole turn with hub tools, Git, `gh`, the model gateway and the browser, and `tests/full_real_scheduler.py` for what must not wait or get lost. Their hosted steps decide the outcome on each revision. The hubs in the last three fail a run that asks for a route they do not know, except the event stream, which they leave out.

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
| Leftovers | A process that a turn moved out of its group is found by the turn's mark and stopped after the turn. The token files of a killed runner go at the next start. |
| Disk | Free space is checked every ten minutes and written to `disk-space.json`. When it is low, old package caches in the home folder are removed at most once an hour, with the result in `disk-cleanup.json`. |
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

## A bot's folder

* The folder is `bot-NAME` in the projects folder. The runner does not create it. A bot without one is reported as not ready, and its turn works in an empty folder of its own. Readiness also accepts `emp-NAME`, which a turn uses only when the bot's configuration names it.
* One bot runs one turn at a time, and every turn works in that folder.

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
* `runners/desired` is never read, so a result leaves out every optional field: its failure kind, limit reset, session and timings.
* There are no task worktrees. An existing folder is not pulled, a bot's changes to its own rules are not committed, and folders shared from another bot are not copied. `worktree add`, `attach` and `setup`, which `tico task worktree` calls, exist only in the fixture.
* No profile, screen or maintenance command works outside the fixture.
* Memory and processor load do not hold back a new turn.
* The runner reports version 0.5.4, whatever it was built from.
* The binary has no embedded root list. On macOS it reads `/etc/ssl/cert.pem`, so a CA that exists only in the keychain needs `TICO_CA_BUNDLE`.
* Updates start only from the command. There is no polling, deferral or default release source, and releases carry a checksum but no signature.
* Capacity is measured from the whole computer. cgroup CPU limits are ignored.
* Installed provider CLIs, GitHub, a real Chrome and a real gateway have never been used. The tests use fakes for all four.
* A relay that stops cuts the calls under way. If another program takes its port before it is back, that turn's later calls fail.
* Tool connections go to the hub's own proxy with the token the hub gave, so a turn never uses the relay's `tool` leases.
* A voice turn's processes carry no mark. Marks left by a runner that crashed are not swept.
* macOS removes no caches, because it cannot say whether one is in use. It also hides the environment of its own programs, so a sweep can miss those.
* `doctor` reports a bot as not ready until login facts exist for its account. It does not use the checkup of the running runner.
