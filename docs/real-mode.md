# Real mode

The runner has two sets of rules. A `.synthetic` file in the working folder keeps every command inside that folder's fixture, exactly as before, whatever `--config` or the environment say. Without the mark, `enroll`, `run`, `status`, `doctor`, `adopt`, `update` and `service` use a real registration. All other commands still need a fixture.

This is experimental. It has only been written against local fixtures. No live enrollment, hub, account, release or service manager has been used, and this repository publishes no binary. `tests/full_transport_auth.py` is the evidence for this page, and its hosted step decides the outcome on each revision.

| Command | Behavior |
| --- | --- |
| `enroll --url URL --code-file FILE --label LABEL --projects DIR [--environment ENV]` | Exchanges a one-time code for a registration. Retries a lost reply under the same key and drops the device ID for an older hub that refuses it. An existing file is never replaced. |
| `status`, `adopt` | Same output and scope rules as the fixture commands. |
| `doctor` | Checks assignments against this computer. No model calls. |
| `run` | Holds one lock per registration, migrates older state, sends heartbeats and follows events. **It takes no work unless the registration has `"claim_work": true`.** |
| `update --target VERSION --releases URL [--install PATH] [--apply]` | Downloads one named version, checks its SHA-256 and that it starts as that version. Only `--apply` replaces the binary, atomically, keeping the old one for `update --rollback`. |
| `service print\|install [--kind systemd\|launchd]` | Writes a user unit or launch agent. It never loads, starts or stops one. |

## Files and settings

* The registration is `--config PATH`, then `TICO_RUNNER_CONFIG`, then `~/.config/tico/runner.json`. It is saved as 0600 in a 0700 folder. Its token can be `tico-file:/absolute/path`.
* State lives beside it in `state-RUNNER_ID`, with the lock, SQLite store and update status.
* The hub URL must be an HTTPS origin. Plain HTTP is accepted only for loopback and private one-label hosts.
* TLS is 1.2 or later with certificate and host checks always on. Roots come from `TICO_CA_BUNDLE`, then the system store, then `tico-ca-bundle.pem` beside the binary. A named bundle that cannot be read is an error, not a reason to fall back.
* `TICO_RUNNER_PINNED` and `TICO_RUNNER_SELF_UPDATE=0` refuse `--apply`. A running supervised runner sees an applied update, finishes its work and exits so its manager starts the new binary.

## Upgrades on the first run

* An older `runner.sqlite` gains missing columns in place. Unknown tables and all rows stay.
* Google keys, grants and mail copies left by the retired mail job are removed once. Files named by `GOOGLE_SA_KEY` or `GOOGLE_OAUTH_GRANTS` stay, and a link is removed without touching its target.
* An unmarked capacity of four becomes automatic.

## Known gaps

* While the hub is away each request blocks the scheduler until its timeout.
* The binary has no embedded root list. On macOS it reads `/etc/ssl/cert.pem`, so a CA that exists only in the keychain needs `TICO_CA_BUNDLE`.
* Updates start only from the command. There is no polling, deferral or default release source, and releases carry a checksum but no signature.
* Capacity is measured from the whole computer. cgroup CPU limits are ignored.
* Turns with installed provider CLIs, real Git remotes and browsers depend on work outside this page.
* `doctor` reports a bot as not ready until login facts exist for its account.
