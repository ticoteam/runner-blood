# Local command fixtures

Run `python3 tests/commands.py "$BINARY"` on a trusted hosted worker. The test uses private temporary directories, an empty fixture marker and a synthetic loopback hub. It never contacts an installed provider, a live hub, a Git helper or a screen server. Without the marker, seven commands use a real registration under the rules in [real mode](real-mode.md). This page covers the marked fixtures. Commands that require registration read only the guarded directory's `runner.json` and require the literal synthetic registration token. Writes use a durable atomic replacement and the guard's private umask.

| Command | Observable behavior exercised | Limits |
| --- | --- | --- |
| `--version`, `--release`, `--build-id`, `--help` | Show protocol version, development release, source fingerprint and command usage before registration. | The hosted bootstrap stamps the executable. Builds without this step print `unstamped`. Help documents the fixture syntax. |
| `run` | SIGINT stops the runner at the next scheduler check. SIGTERM does the same by default. With `synthetic.drain_on_stop` true, the first SIGTERM begins a five-minute drain and the next TERM or INT stops immediately. | A synchronous operation may delay the next scheduler check. No host environment setting is read. |
| `status` | Return `runner_id`, `assignments` and `eligible`. A failed assignment read exits 1 before requesting eligibility. | HTTP diagnostics omit the response body. |
| `adopt [--team TEAM] [--bot BOT]...` | Require explicit scope before querying eligibility. Combine selections in eligibility order, skip local bots and send each listed generation with an idempotency key. Unknown arguments and empty selections exit 2. | Only synthetic bots on the loopback server. Output is withheld on a later refusal. Earlier successful assignments remain applied. |
| `profile add NAME [--share-operator]` and `profile list` | Lowercase names with digits and single hyphens, length cap 80, first default, metadata, Codex and Claude homes, symlink refusal, persistent settings | Relative fixture paths only. Operator sharing records a choice without reading the operator's home. No ownership handoff or repair of external registrations. |
| `profile login NAME RUNTIME` | Check the manifest's runtime and profile capability, the default profile, operator sharing and explicit synthetic installation failures. Preserve the simulated CLI exit status for a dedicated Codex or Claude profile. | No interactive subprocess, OAuth callback, credential storage or sign-out. |
| `screen on`, `off`, `status` | Cloud default, explicit choice, simulated environment precedence, Linux tools and 1440 × 900 readiness | No X server, window manager, VNC listener or input stream starts. |
| `flight summary [--since 1h] [--dir DIR]` | Explicit directories work without registration. Read current and four rotated files oldest first. Filter numeric and RFC 3339 timestamps, tolerate malformed rows, summarize turns, phase gaps, start-place asks, refresh paths, heartbeats, Git and process peaks. | Relative fixture paths through ordinary directories only, at most 1,024 path bytes and 10 MiB per file. Output includes only selected fields. |
| `flight record` | With `synthetic.flight` enabled, write allowed fields from up to 4,096 supplied `flight_rows`. Rotate four private generations before overflow, drop writes on rotation failure and omit Git arguments. | Synchronous fixture writer. No background queue, periodic process sampler or concurrent writers. |
| `git-credential [--socket PATH] [--bot BOT] [get]` | Other verbs exit before registration and stdin. Ignore other hosts. Match HTTPS and an exact synthetic repository grant. Return a fixed dummy response or a quit signal. | By default it never opens a socket, runs Git or reads real credentials. The socket helper and `gh` are [opt-in](real-host.md). |
| `doctor` | Build a readiness report from provider catalog checks. Resolve active assignments and shared login negotiation, report the build ID and identify unavailable subscriptions, unsupported harnesses and unsafe repository names. Return 1 when checks fail. | Uses synthetic observations and loopback replies. No model calls, disk inspection outside the fixture or provider probes. |

Two development interfaces expose inputs normally supplied by a running installation.

* `config status` reports the machine, owner and routine limits. The synthetic model uses five turns per CPU and three per GiB, with automatic capacity bounded to 20–64. The owner can pause at zero or request up to 256. `config migrate` changes an unmarked numeric four to automatic once. It preserves unknown registration keys.
* `login status RUNTIME` reports a simulated state. It uses the [account fixture](accounts.md) clock for both an active login and a standalone observation in `synthetic.logins`. Status output contains fixed labels only.

Additional configuration fixtures use only synthetic metadata. `config device` hashes the supplied device test vector, suppressing placeholder and container identifiers. It never queries the machine. `config grants` plans migration from lists of declared variable names, recording the winning source and kind without reading or transmitting any values. `config restore` merges prior profile registrations if the private fixture folder and profile metadata still match. Existing entries, current bot mappings, endpoint and default take precedence. It never performs enrollment.

Two additional fixture commands cover registration changes. `profile select` takes the server choice from `synthetic.assignment`, then falls back to the local bot override and default. When both sides advertise computer logins, the default wins. A binding is SHA-256 of Python-compatible JSON containing the relative directory and sharing flag. `profile remove NAME` refuses the default, removes the registration and bot links, and retires only a recognized empty profile skeleton. A foreign path or extra content stays in place. Real account files and external directories are never cleanup targets.

## Profile and harness evidence

`private_profile_peer` in `tests/commands.py` exercises `profiles.rs:1108`. A private Claude profile selects its own home and drops the inherited configuration directory. Shared Claude profiles and Codex preserve the fixed `outside` marker supplied through `synthetic.profile_environment`. With `synthetic.profile_peer` enabled, a successful synthetic login starts only the fixture's private `./fake-provider` with a fresh environment. The child checks the selected variables and creates an empty-account marker. Tests verify the directory outside the profile is unchanged and a linked peer is refused.

`doctor_harnesses` checks `harness_tools.rs:3022`. The runtime row retains `rejected`, its harness row reads `failed`, and a later ready login reads `ready`. A unit test checks numeric version ordering and a tagged release against `harness_tools.rs:2887`. Doctor accepts numeric version labels and optional `synthetic.harnesses` observations for source, latest release and pin. Optional `events` add a simulation to that row. Each entry has a time `at` in seconds and an operation such as `step`, `reply`, `publish`, `request` or `restart`. Tests check pins, broken releases, staged copies, the daily quiet period, owner requests and exponential backoff. Doctor replays each row independently.

The managed runner enables a shared queue only when `synthetic.harnesses` is present. It combines configuration and assignment reads, polls owner actions, accepts stream hints, waits for busy turns, and reports progress and settlement. Pins, checked versions, failure delays and simulated copies survive restart in the temporary root. [Ten hosted checks](https://github.com/ticoteam/runner-blood/actions/runs/52352890823/job/161924849856) passed including ordered requests, retry keys and a turn starting while a poll was pending. The job failed a separate replay assertion. Copies are metadata only. [The later relay check](https://github.com/ticoteam/runner-blood/actions/runs/52358611868/job/161944448438) passed fifteen groups. Installed state follows the simulated switch. The latest successful config, the owner's off setting and available login probes guide company fallback. An explicit named choice is exempt from this off gate. Both a fresh stream catch-up and a targeted hint trigger a read. A pin can cancel a pending daily switch before the first step after restart. A selected hop and the preceding company rows stay fixed during the turn. [Live fallback checks](https://github.com/ticoteam/runner-blood/actions/runs/52362034907/job/161956185645) exercise login holds before binding a held primary, across failed reads and through provider changes. Locally observed limits survive a hop. A working login or sign-out can release its hold. The synthetic profile map groups shared logins and marks them in negotiated readiness. Profile observation without an assigned bot remains incomplete. Unsent reports depend on the hub reoffering the action after restart. There is no installer, registry, real executable switch or PATH change.

The two registration tests at `commands.rs:313` and `:372` are covered by the [real-mode driver](real-mode.md), pending its first hosted run. The adoption test also verifies team-only scope, a skipped local assignment and exactly one post using the generation from eligibility.

The fixture fields live under `synthetic` in the registration. See `tests/commands.py` for concrete values, error exits and privacy assertions. See [the comparison inventory](reference.md) for the distinction between synthetic evidence and full reference behavior. No entry in this table implies a passing run.

## Hosted source and shutdown checks

The build ID follows the [pinned source digest format](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/main.rs#L694-L751) over Blood's inputs. On the hosted checkout, `ci/bootstrap.sh` sorts the relative names of `package.blood`, `ci/bootstrap.sh` and all files under `src/`. For each file it hashes the UTF-8 name, a NUL byte, decimal byte length, another NUL byte and file contents. The `BUILD_ID` declaration is restored to its unstamped form for hashing. The first eight SHA-256 bytes become 16 lowercase hexadecimal characters in the temporary build tree. Use `bash ci/bootstrap.sh --stamp-only` after editing a hosted sample to refresh the fingerprint without fetching the compiler. The commands test independently reconstructs the digest and checks the executable.

The hosted admission test runs a waiting provider with a descendant that holds a file lock. It checks that an opted-in drain continues polling for input, a second signal or immediate stop releases the lock, and the interrupted receipt remains available for restart. A separate scenario checks that a draining runner replays a claim with a lost response and returns the recovered attempt without launching a provider. These checks do not measure the five-minute deadline.

## Command and maintenance comparison, 2026-12-28

The references below point to [the pinned runner](https://github.com/ticoteam/tico/tree/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src).
The hosted commands and maintenance steps determine the outcome on each revision.

| Reference | Assertions in the development fixture |
| --- | --- |
| `commands.rs` · `doctor_reports_the_summarized_keys_and_a_bot_that_is_not_ready` | `tests/commands.py` checks the six top-level keys in order, the bot, failed status and unsupported harness reason, runtime and bot objects, a single valid repository and the relative credentials directory. |
| `commands.rs:161`, `repositories.rs::inspect` | `hub_commands` checks the assignment, company and repository requests in order. Failed assignments stop the command. Failed configuration falls back to legacy selection. Failed repository inspection returns an empty list. |
| `runner.rs::readiness_candidates`, `readiness.rs::preflight`, `profiles.rs::assignment_profile` | `doctor_candidates` checks last active row per bot, alphabetical order, archived exclusions, the company and assignment handshake, fallback for a mixed server, missing and incompatible subscription failures, owner name filtering and the engine stamp. |
| `profiles.rs` · `add_and_list_write_the_registration`, `computer_login_selection_waits_for_the_server_handshake_and_survives_rollback` | The profile scenarios inspect metadata, private homes and registration persistence. They test a local override, server request, default, missing profile and a server rollback with a cached handshake. Both shared and dedicated binding digests are checked. |
| `main.rs:300` | The login cases independently refuse an unknown profile, a non-default profile, a shared default, invalid runtimes and a missing executable. A simulated Claude login succeeds when installed. The missing-executable observation is explicit. Without it the simulated login state decides the outcome. |
| `main.rs:300–385` | `login_status` checks the simulated login process exits 2, 17 and 255, with the sign-in announcement still on standard output. A missing usable exit status falls back to 1. The fixture never invokes the provider. |
| `login.rs:665–699,1549–1573,1688,1822–1837` | `login_status` checks silent startup, a delayed first output, the five-minute Connect deadline, the ordinary 15-minute lifetime, the 30-second confirmation wait and a cancelled switch. The CLI and account fixture share the same clock rules. |
| `main.rs:233–244,451–462` | `flight summary --dir` accepts nested archive directories before registration. Tests exercise a rotated file, missing directory, symlinked parent, linked leaf, a regular file in place of a directory, traversal and an absolute path. |
| `main.rs:256` | The screen checks exercise cloud defaults, persisted choices, environment overrides in both directions, missing and alternate Linux tools, the macOS reason and the override note. The missing-tools note describes the fixture instead of prescribing installation. |
| `flight.rs` · `summary_lists_turn_phases_and_slow_calls_in_the_window` | `flight_phases` checks four in-window turns, both refresh paths and medians, one start-place request in two acknowledged turns, slow handoff steps, equal-time ordering, slow heartbeat and Git rows, dropped records and stale exclusion. |
| `runner.rs:415–469`, `state.rs:276–339` | `tests/maintenance.py` checks opt-in upload, retries after 408, 429 and 503, retirement after 400 and 403, and independent limits of ten tail attempts and ten tool groups per pass. During two POSTs a second SQLite connection replaces the tail and adds another tool. The next pass must retain precisely those unsent records. |

The development-only `maintenance` command rejects an absent, unknown or
extra action before opening SQLite. No cleanup or publishing action runs
on those usage errors. The diagnostic tests inject synthetic records in a
temporary database. They do not collect stderr from installed applications
or prove lossless diagnostic capture from a live provider.

## Reading login status

For an Antigravity Connect, set `synthetic.logins.antigravity` to a
descriptor such as `{"action":"connect","state":"starting","elapsed_s":65,"first_output_s":30}`.
The status stays `waiting`. A `no_link` hint appears after more than
30 seconds from first output. Without any output the first hint is
`not_started` after more than 90 seconds. Connect expires at 300 seconds.
Other sign-ins expire at 900 seconds. Completed states remain visible.
For a switch in `finishing`, `finishing_s` measures the wait for confirmation.

Account operations take precedence over standalone observations. During a
switch the CLI can report `state` as `finishing` and `account_state` as
`ready` while the previous account remains active. For a standalone
`profile login`, the observation may specify `exit_code` from 0 through
255. Without an explicit code, ready succeeds and other states return 1.
The observations do not model terminal I/O or real sign-in links.
