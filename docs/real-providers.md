# Real provider commands, sign-ins and plan readings

Status: the launch, plan and import paths compile and their native tests pass in hosted verification at ef38cae. `login` did not pass there. It stopped in `launches`, because a Codex reply was masked as if it held a secret, and b9cf12b corrects that. The terminal sign-ins, account switching, Codex renewal during a turn and Tico's own tool entry are newer. They have not been compiled or run yet, and hosted verification has to pass before any row here counts as parity.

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
| A plan's sign-in file is removed when the last command on its home ends, and at the next start after a crash. Its sessions stay | `src/accounts/plan_homes.blood` | Native tests. `antigravity`, `leftovers` |
| MCP servers a harness can receive | `src/providers/real_mcp.blood` | Native tests |
| Tico's own tool server named in the settings of all four commands, with the lease descriptor and never the token. The server itself is not there yet, see below | `src/providers/real_mcp.blood`, `src/providers/real_launch.blood` | Native tests. `launches` and `antigravity` check the entry, not a tool call |
| Antigravity usage after a turn, once in ten minutes for each plan, with a private copy of the sign-in | `src/accounts/agy_usage.blood` | Native tests. `antigravity` |
| Leased Claude and Codex refreshes with a saved receipt, Codex usage and models, Claude usage | `src/accounts/real_plans.blood`, `src/accounts/codex_talk.blood` | Native tests. `plan_jobs`, except the Claude usage request, which has one fixed vendor address and is never made in a test |
| A Codex plan token that expires during a turn. The turn waits up to eight seconds for a newer one from the hub and then goes on | `src/accounts/codex_renewals.blood`, `src/providers/codex.blood` | Native tests. `renewal` |
| Codex Connect, sign-in and sign-out | `src/accounts/real_signin.blood` | Native tests. `sign_ins` covers Connect. Sign-in and sign-out share the code that `own_accounts` runs for the other two |
| Claude Connect with a setup token or a full login, sign-in and sign-out, on a private terminal | `src/accounts/signin_terminal.blood`, `src/accounts/real_signin.blood` | Native tests. `terminals`, `own_accounts` |
| Antigravity Connect, sign-in and sign-out | `src/accounts/agy_signin.blood`, `src/accounts/real_signin.blood` | Native tests. `terminals`, `own_accounts` |
| Account switching for Codex and for Claude outside macOS. The old login is kept until the new one works and is put back if it does not | `src/accounts/real_signin.blood` | Native test. `terminals` and `own_accounts` cover Codex only |
| Credential imports from a bot's secrets file | `src/accounts/real_imports.blood` | Native test. `imports` |
| Separate settlement of overlapping model calls in one turn | `src/services/model.blood` | Native test of the ledger only |

## What is missing

### Sign-in and plans

* Switching an Antigravity account, or a Claude account on macOS, is refused in plain words, because that login may be in the system key store. The person can sign out and then sign in. The shared-key choice and account removal are refused too.
* A terminal sign-in needs `/usr/bin/script`. Its macOS form was tried by hand with a fake prompt. Its Linux form has not been tried.
* A sign-in reads only the link and the token from the terminal. It reports a fixed sentence for each failure and never the command's own words, so an unusual failure is less clear to the person.
* A sign-out leaves no lasting mark that this computer was signed out on purpose.
* If the runner is killed in the middle of a switch, the old login stays in `login-kept` and is not put back by itself.
* A Codex turn cannot get a new token while the runner is stopping. The token is held in memory only.
* A Claude login refreshed during a turn is not written into that turn.
* The Claude model list for a plan is not reported. A Codex model list is not checked for being cached.
* Sign-in progress lines and trace are empty. A Codex device code is read from standard output only.
* A Codex or Claude login its command refreshed and the hub did not take stays on disk until a later turn on that home. Removing it would end the plan's sign-in everywhere. If the plan is taken away first, that file stays.
* A lent Codex plan that signs in from a file keeps no session history after its turn.

### Launch

* A real turn still has no working hub tools. Each command is told to start `fixture-tools` with its lease, but that program accepts only a synthetic fixture and the host takes only fixture lease names. In a real turn it exits at once and the command reports a failed server. The other half belongs in `src/main.blood` and `src/host.c`.
* Codex and the Node commands may close inherited descriptors before they start an MCP server. If one does, the lease name leads nowhere. This has not been checked against the real commands.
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
