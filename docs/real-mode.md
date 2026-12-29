# Real mode

The runner has two sets of rules. A `.synthetic` file in the working folder keeps every command inside that folder's fixture, exactly as before, whatever `--config` or the environment say. Without the mark, `enroll`, `run`, `status`, `doctor`, `adopt`, `update`, `service`, `live`, `gh`, `git-credential` and `fixture-tools` are real. All other commands still need a fixture. One binary holds everything.

This is experimental. No live enrollment, hub, account or release has been used, and this repository publishes no binary. The evidence is `tests/full_transport_auth.py` for the registration, `tests/full_e2e_real_mode.py` for a whole turn, and the `tests/real_os_*.py` drivers for services, updates, cgroups, users and full disks on real machines, see [real hosts](real-host.md). Their hosted steps decide the outcome on each revision.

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
| Leftovers | A process that a turn moved out of its group is found by the turn's mark and stopped after the turn. Marks not yet swept are in `turn-marks.json`, so the next runner stops what a killed one left. |
| Limits | With `TICO_TURN_LIMITS=1` on Linux with a user service manager, each turn runs in a scope of its own. `TICO_TURN_MEMORY_MAX` and `TICO_TURN_CPU_QUOTA` set its limits. Anything in the scope ends with the turn, also a process that dropped its mark. |
| Disk | Free space is checked every ten minutes and written to `disk-space.json`. When it is low, old package caches in the home folder are removed at most once an hour, with the result in `disk-cleanup.json`. A runner that starts with less than 64 MB free removes them first, because its store cannot open on a full disk. |
| Hub outage | Lease, claim, event and heartbeat transfers run without blocking. Once the hub is known to be unreachable, blocking calls fail at once until one of these transfers reaches it again. |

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

* A blocking call on a connection that was open and went silent can still hold the scheduler once, for up to 15 seconds, or 3 seconds while connecting. Jobs, skills, attempt starts and a few smaller requests still block.
* The binary has no embedded root list. On macOS it reads `/etc/ssl/cert.pem`, so a CA that exists only in the keychain needs `TICO_CA_BUNDLE`.
* Updates start only from the command. There is no polling, deferral or default release source, and releases carry a checksum but no signature.
* Capacity respects CPU affinity and the CPU and memory limits of cgroup v2, for the runner's own group and those above it. cgroup v1 is not read.
* A turn that runs out of its memory limit ends with the exit code of its program. Nothing says that memory was the reason.
* Installed provider CLIs, GitHub, a real Chrome and a real gateway have never been used. The tests use fakes for all four.
* If the relay stops during a turn, that turn's gateway calls fail. The next turn starts a new one.
* Tool connections go to the hub's own proxy with the token the hub gave, so a turn never uses the relay's `tool` leases.
* A voice turn's processes carry no mark.
* On a full disk the store fails and the runner ends. Its supervisor starts it again, and turns continue once there is room. The Rust runner stays up, but a turn it took while the disk was full was neither started nor reported within two minutes of there being room again. The test hub does not give a turn out again when its lease ends, so that comparison is not part of the suite.
* An update is checked before it is installed, not after. A new version that starts and then fails needs `update --rollback`.
* macOS removes no caches, because it cannot say whether one is in use. It also hides the environment of its own programs, so a sweep can miss those.
* `doctor` reports a bot as not ready until login facts exist for its account.
