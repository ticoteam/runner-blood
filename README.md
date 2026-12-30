# Tico runner in Blood

An independent development implementation of the [Tico runner at c4cf6bd113](https://github.com/ticoteam/tico/tree/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs).
Review is open in [PR 1](https://github.com/ticoteam/runner-blood/pull/1).
The [coverage ledger](docs/evidence/reference-summary.md) tracks the current
evidence checkpoint. **Full functional parity remains open.**

A folder marked `.synthetic` limits the executable to private temporary
fixtures, synthetic accounts and an IPv4 loopback test hub. Provider commands
there use fixed test executables and an isolated environment. All tests run
this way or against local hubs in temporary homes.

Without the mark, an experimental [real mode](docs/real-mode.md) can enroll,
connect over HTTPS, update itself and write service files. It has never been
used with a live hub and takes no work unless its registration allows it.
Nothing here is released. Do not point it at a runner you depend on.

## How a turn runs

1. Read assignments, report readiness, negotiate supported fields and claim
   work. A lost claim response keeps its original key and request.
2. Record the receipt in SQLite. Select an isolated session, obtain start
   admission and open or reuse a fake Codex, Claude Code, Antigravity or Pi host.
3. Decode provider frames, persist events and track input confirmations.
   Concurrent uploads send ordered prefixes. The database holds the durable
   acknowledgement and final result across process restarts.
4. Release scoped services and checkout grants. Handoff to the simulated
   updater waits for active work and retires reusable hosts.

Blood owns runner decisions, state transitions, protocols and SQL. Narrow
native bindings provide system SQLite, libcurl, POSIX process groups, file
metadata and resource controls. The Python harness supplies the loopback hub,
fake vendor peers, independent database assertions and measurements.

## Review and verification

Start with the [managed recovery results](docs/review-results.md), [five CI pairs](docs/recovery-ci.md) and [remaining gaps](docs/review.md#largest-remaining-limits). Use `4c2e391` for the managed comparison. The [subsequent Antigravity and Git changes](docs/follow-up.md) have separate verification.

| Area | Evidence and limits |
|---|---|
| Reference and omissions | [Method](docs/reference.md), [assertion audit](docs/lifecycle-audit.md), [update states](docs/update-audit.md), [runner](docs/runner-audit.md), [providers](docs/provider-audit.md), [per-file and test ledger](docs/evidence/reference.csv), [comparison requirements](COMPARISON.md) |
| Advertised behavior | [Heartbeat order, action tests and withheld names](docs/offers.md), [MCP tool selection](docs/mcp.md) |
| Commands, readiness and identity | [Core wire checks](docs/wire.md), [browser peer](docs/browser.md), [CLI](docs/commands.md), [synthetic accounts](docs/accounts.md), [manifest and prompts](docs/catalog.md) |
| Provider protocols | [Replay and process scenarios](docs/providers.md), [interactive replay](docs/peer.md), [strict trace fixtures](tests/providers/traces) |
| Concurrency and recovery | [Admission scenarios](tests/admission.py), [main loop](tests/integration.py), [lifecycle and EveryState](docs/lifecycle.md) |
| Real transport and enrollment | [Behavior, settings and gaps](docs/real-mode.md), [registration driver](tests/full_transport_auth.py), [whole-turn driver](tests/full_e2e_real_mode.py) |
| Persistence and resources | [SQLite and pacing](docs/storage.md), [worktrees](docs/worktrees.md), [maintenance](docs/maintenance.md), [isolation](docs/isolation.md), [a user for each bot](docs/bot-users.md), [scope and identity audit](docs/isolation-audit.md) |
| Integrations | [Compute and side jobs](docs/jobs.md), [optional services](docs/services.md), [joint scenarios](tests/bridge.py) |
| Engineering study | [Progress and failures](docs/progress.md), [elapsed HTTP](docs/loopback.md), [paired CI](docs/paired.md), [worker variability](docs/variance.md), [concurrent process memory](docs/overlap.md), [retry study](docs/retry.md), [modeled workload and resources](docs/measurements.md), [benchmark against the production Rust runner](docs/benchmarks.md) |

Use the [hosted verification workflow](.github/workflows/verify.yml) on
the trusted development branch. It checks the pinned compiler archive,
builds Blood 0.0.26, runs native tests and executable scenarios, and compares
the trace projections with the public EveryState models. The separate
[platform workflow](.github/workflows/platform.yml) exercises optimized
builds. All build and test commands in this repository are for standard
GitHub-hosted workers. Keep the Mac free of builds, suites and benchmarks.

The public reference is licensed under Apache-2.0. See [LICENSE](LICENSE),
[NOTICE](NOTICE) and [third-party terms](MIT-T3-Code.txt).
