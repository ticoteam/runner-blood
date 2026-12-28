# Local command fixtures

Run `python3 tests/commands.py "$BINARY"` on a trusted hosted worker. The test creates a private temporary directory, an empty fixture marker and a synthetic registration. It never contacts an installed provider, a live hub, a Git helper or a screen server. The CLI reads only the guarded directory's `runner.json`, requiring the literal synthetic registration token. Writes use a durable atomic replacement and the guard's private umask.

| Command | Observable behavior exercised | Limits |
| --- | --- | --- |
| `profile add NAME [--share-operator]` and `profile list` | Lowercase names with digits and single hyphens, length cap 80, first default, metadata, Codex and Claude homes, symlink refusal, persistent settings | Relative fixture paths only. Operator sharing records a choice without reading the operator's home. No ownership handoff or repair of external registrations. |
| `profile login NAME RUNTIME` | Reject unsupported runtimes, non-default and shared profiles. Return the injected outcome for a dedicated Codex or Claude profile. | No interactive subprocess, OAuth callback, credential storage or sign-out. |
| `screen on`, `off`, `status` | Cloud default, explicit choice, simulated environment precedence, Linux tools and 1440 × 900 readiness | No X server, window manager, VNC listener or input stream starts. |
| `flight summary [--since 1h] [--dir DIR]` | Read current and four rotated files oldest first. Filter numeric and RFC 3339 timestamps, tolerate malformed rows, summarize turns, phase gaps, start-place asks, refresh paths, heartbeats, Git and process peaks. | One fixture directory component, at most 10 MiB per file. Output includes only selected fields. |
| `flight record` | With `synthetic.flight` enabled, write allowed fields from up to 4,096 supplied `flight_rows`. Rotate four private generations before overflow, drop writes on rotation failure and omit Git arguments. | Synchronous fixture writer. No background queue, periodic process sampler or concurrent writers. |
| `git-credential [--socket PATH] [--bot BOT] [get]` | Ignore other verbs and hosts. Match HTTPS and an exact synthetic repository grant. Return a fixed dummy response or a quit signal. | Never opens a socket, runs Git or reads real credentials. No `gh` shim. |
| `doctor` | Build a readiness report from provider catalog checks. Reject unsupported harnesses, filter unsafe repository names, report simulated installation and sign-in. Return 1 when checks fail. | Uses synthetic observations and optional loopback assignment and repository lists. No model calls, disk inspection outside the fixture or provider probes. |

Two development interfaces expose inputs normally supplied by a running installation.

* `config status` reports the machine, owner and routine limits. The synthetic model uses five turns per CPU and three per GiB, with automatic capacity bounded to 4–64. The owner can pause at zero or request up to 256. `config migrate` changes an unmarked numeric four to automatic once. It preserves unknown registration keys.
* `login status RUNTIME` reports a simulated state. A pending Antigravity startup without a link reaches its 30-second warning. A session at 900 seconds expires. No typed code, token, terminal transcript or personal identifier is an input.

Two additional fixture commands cover registration changes. `profile select` takes the server choice from `synthetic.assignment`, then falls back to the local bot override and default. When both sides advertise computer logins, the default wins. A binding is SHA-256 of Python-compatible JSON containing the relative directory and sharing flag. The returned environment contains only the chosen home override. `profile remove NAME` refuses the default, removes the registration and bot links, and retires only a recognized empty profile skeleton. A foreign path or extra content stays in place. Real account files and external directories are never cleanup targets.

The fixture fields live under `synthetic` in the registration. See `tests/commands.py` for concrete values, error exits and privacy assertions. See [the comparison inventory](reference.md) for the distinction between synthetic evidence and full reference behavior. No entry in this table implies a passing run.
