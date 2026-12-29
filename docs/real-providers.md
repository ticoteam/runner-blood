# Real provider commands, sign-ins and plan readings

Status: written against Blood 0.0.25 and not yet compiled. No test on this page has run. The code calls `spawn_at`, `is_synthetic` and `host_env`, which the transport work adds to `src/hub.blood`, so it cannot build without that work. Hosted verification has to pass before any row here counts as parity.

A runner started from a registration uses the paths below. A runner started from a synthetic fixture never does. `is_synthetic()` alone decides, because the in-memory configuration of a real runner also carries a `synthetic` key. Work is taken only when the registration sets `claim_work` to true.

Parts of the contract are adapted from Tico's Apache-2.0 runner at c4cf6bd113. Each such file names its source.

## What is implemented

`login` means `tests/full_providers_login.py`. It copies itself to a private `PATH` as `claude`, `codex`, `agy`, `pi` and `op`, and serves a loopback hub. It installs nothing and contacts no vendor.

| Feature | Source | Evidence to run |
| --- | --- | --- |
| Command search in `PATH` and the managed `bin` folder, version probe, minimum and broken releases from the shipped manifests | `src/catalog/discovery.blood` | Native tests. `login` cases `launches` and `refusals` |
| Child environment from an allow list, grants, removed operator keys, key files and `op://` values | `src/providers/real_env.blood`, `src/providers/real_launch.blood` | Native tests. `launches` |
| Attempt token passed through a descriptor and masked output | `src/providers/real_launch.blood` | `launches` |
| Private homes per plan and bot for Codex and Antigravity, token sign-in for Claude | `src/providers/real_launch.blood` | `launches`, `antigravity` |
| MCP servers a harness can receive | `src/providers/real_mcp.blood` | Native tests |
| Antigravity usage after a turn, once in ten minutes for each plan, with a private copy of the sign-in | `src/accounts/agy_usage.blood` | Native tests. `antigravity` |
| Leased Claude and Codex refreshes with a saved receipt, Codex usage and models, Claude usage | `src/accounts/real_plans.blood`, `src/accounts/codex_talk.blood` | Native tests. `plan_jobs`, except the Claude usage request, which has one fixed vendor address and is never made in a test |
| Codex Connect, sign-in and sign-out | `src/accounts/real_signin.blood` | Native tests. `sign_ins` covers Connect only |
| Credential imports from a bot's secrets file | `src/accounts/real_imports.blood` | Native test. `imports` |
| Separate settlement of overlapping model calls in one turn | `src/services/model.blood` | Native test of the ledger only |

## What is missing

### Sign-in and plans

* Claude Code and Antigravity sign-in need a terminal and are refused in plain words. Account switching, the shared-key choice and account removal are refused too.
* A Codex token that expires in the middle of a turn is not refreshed.
* The list of live logins sent to the hub is always empty. A Claude login refreshed during a turn is not written into that turn.
* The Claude model list for a plan is not reported. A Codex model list is not checked for being cached.
* Sign-in progress lines and trace are empty. A device code is read from standard output only.
* A lent Codex plan that signs in from a file keeps no session history after its turn.

### Launch

* Tico's own hub tools server is not shipped, so a real turn has no hub tools.
* Third-party MCP connections that need the hub's relay are not offered.
* A bot's existing Claude or Gemini settings are not linked into a plan's home.
* An environment grant with several lines is refused. A file grant is not.
* Browser variables are not passed to a real turn.
* A secret split across two streamed pieces is not masked.
* A claim recorded before a restart has no token on disk, so it cannot start again.
* Finding and checking a fallback command can hold the scheduler for up to five seconds.
* Reading an Antigravity reply back from its step database is not part of this work.

### Concurrent model calls

The ledger can hold several calls for one turn. The inherited socket and the browser endpoint still carry one at a time, so the limit is not lifted from end to end. The private model exit is refused for a real turn. A real provider command calls its vendor itself and has no such limit.
