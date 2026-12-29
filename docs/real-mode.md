# Real mode

The runner has two sets of rules. A `.synthetic` file in the working folder keeps every command inside that folder's fixture, exactly as before, whatever `--config` or the environment say. Without the mark, `enroll`, `run`, `status`, `doctor`, `adopt`, `update`, `service`, `live`, `gh`, `git-credential` and `fixture-tools` are real. All other commands still need a fixture. One binary holds everything.

This is experimental. It has only run against local fixtures. No live enrollment, hub, account, release or service manager has been used, and this repository publishes no binary. The evidence is `tests/full_transport_auth.py` for the registration, `tests/full_providers_login.py` for provider commands and sign-ins, and `tests/full_e2e_real_mode.py` for a whole turn. Their hosted steps decide the outcome on each revision. The hubs in the last two fail a run that asks for a route they do not know, except the event stream, which they leave out.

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
| Leftovers | A process that a turn moved out of its group is found by the turn's mark and stopped after the turn. |
| Disk | Free space is checked every ten minutes and written to `disk-space.json`. When it is low, old package caches in the home folder are removed at most once an hour, with the result in `disk-cleanup.json`. |
| Hub outage | Lease, claim, event and heartbeat transfers run without blocking. Once the hub is known to be unreachable, blocking calls fail at once until one of these transfers reaches it again. |

## What the hub is told

| Part | Behavior |
| --- | --- |
| Capabilities | `src/capabilities.blood` keeps one list for a real computer. It leaves out what only the fixture can do: several turns of one bot at once, task and private lanes, burst machines, compute jobs, inbox rewrites, voice, pages and the relay and push hints. The drivers compare the whole list. |
| Readiness | `src/checkup.blood` looks for each provider command and asks for its version, looks for the computer's own sign-in, and checks that each bot's folder holds its rules. What it has not seen yet is not reported as ready. |

## A bot's folder

* The folder is `bot-NAME` in the projects folder. The runner does not create it. A bot without one is reported as not ready, and its turn works in an empty folder of its own. Readiness also accepts `emp-NAME`, which a turn uses only when the bot's configuration names it.
* One bot runs one turn at a time, and every turn works in that folder.

## Files and settings

* The registration is `--config PATH`, then `TICO_RUNNER_CONFIG`, then `~/.config/tico/runner.json`. It is saved as 0600 in a 0700 folder. Its token can be `tico-file:/absolute/path`.
* State lives beside it in `state-RUNNER_ID`, with the lock, SQLite store and update status.
* The hub URL must be an HTTPS origin. Plain HTTP is accepted only for loopback and private one-label hosts.
* TLS is 1.2 or later with certificate and host checks always on. Roots come from `TICO_CA_BUNDLE`, then the system store, then `tico-ca-bundle.pem` beside the binary. A named bundle that cannot be read is an error, not a reason to fall back.
* `TICO_RUNNER_PINNED` and `TICO_RUNNER_SELF_UPDATE=0` refuse `--apply`. A running supervised runner sees an applied update, finishes its work and exits so its manager starts the new binary.

* `"clean_caches": false` keeps every cache. `"browser": false` turns the browser off, and `"browser_window": true` shows its window.

## Upgrades on the first run

* An older `runner.sqlite` gains missing columns in place. Unknown tables and all rows stay.
* Google keys, grants and mail copies left by the retired mail job are removed once. Files named by `GOOGLE_SA_KEY` or `GOOGLE_OAUTH_GRANTS` stay, and a link is removed without touching its target.
* An unmarked capacity of four becomes automatic.

## Known gaps

* A person's own chat with a bot fails before it starts, because the runner cannot yet prepare its private folder.
* A bot that is new to this computer does not get a clone of its repository.
* A Tico model has no gateway key. A hub gives that key only to isolated runners, which this is not. The gateway grant in `tests/full_e2e_real_mode.py` exercises the relay and is not something such a hub sends.
* `runners/desired` is never read, so a result leaves out every optional field: its failure kind, limit reset, session and timings.
* A provider that names its session after the start, such as Codex, is known to the hub only by a stand-in name.
* There are no task worktrees. An existing folder is not pulled, a bot's changes to its own rules are not committed, and folders shared from another bot are not copied. `worktree add`, `attach` and `setup`, which `tico task worktree` calls, exist only in the fixture.
* No profile, screen or maintenance command works outside the fixture.
* Memory and processor load do not hold back a new turn.
* The runner reports version 0.5.4, whatever it was built from.
* A blocking call on a connection that was open and went silent can still hold the scheduler once, for up to 15 seconds, or 3 seconds while connecting. Jobs, skills, attempt starts and a few smaller requests still block.
* The binary has no embedded root list. On macOS it reads `/etc/ssl/cert.pem`, so a CA that exists only in the keychain needs `TICO_CA_BUNDLE`.
* Updates start only from the command. There is no polling, deferral or default release source, and releases carry a checksum but no signature.
* Capacity is measured from the whole computer. cgroup CPU limits are ignored.
* Installed provider CLIs, GitHub, a real Chrome and a real gateway have never been used. The tests use fakes for all four.
* If the relay stops during a turn, that turn's gateway calls fail. The next turn starts a new one.
* Tool connections go to the hub's own proxy with the token the hub gave, so a turn never uses the relay's `tool` leases.
* A voice turn's processes carry no mark. Marks left by a runner that crashed are not swept.
* macOS removes no caches, because it cannot say whether one is in use. It also hides the environment of its own programs, so a sweep can miss those.
* `doctor` reports a bot as not ready until login facts exist for its account. It does not use the checkup of the running runner.
