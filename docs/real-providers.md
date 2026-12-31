# Real provider commands, sign-ins and plan readings

Status: `tests/full_providers_login.py` runs these paths on Linux and macOS on each revision. It proves them against copies of itself that stand in for the provider commands. No vendor command, account or service has been used.

A runner started from a registration uses the paths below. A runner started from a synthetic fixture never does. `is_synthetic()` alone decides, because the in-memory configuration of a real runner also carries a `synthetic` key. Work is taken only when the registration sets `claim_work` to true.

Parts of the contract are adapted from Tico's Apache-2.0 runner at c4cf6bd113. Each such file names its source.

## What is implemented

`login` means `tests/full_providers_login.py`. It copies itself to a private `PATH` as `claude`, `codex`, `agy`, `pi` and `op`, and serves a loopback hub. It installs nothing and contacts no vendor. `scheduler` means `tests/full_real_scheduler.py`, which works the same way.

| Feature | Source | Evidence to run |
| --- | --- | --- |
| Command search in `PATH` and the managed `bin` folder, version probe, minimum and broken releases from the shipped manifests | `src/catalog/discovery.blood` | Native tests. `login` cases `launches` and `refusals` |
| Child environment from an allow list, grants, removed operator keys, key files and `op://` values | `src/providers/real_env.blood`, `src/providers/real_launch.blood` | Native tests. `launches` |
| Attempt token passed through a descriptor and masked output | `src/providers/real_launch.blood` | `launches` |
| A secret cut over several streamed pieces, for all four providers and a saved stream | `src/veil.blood` | Native tests. `scheduler` case `pieces` |
| Private homes per plan and bot for Codex and Antigravity, token sign-in for Claude | `src/providers/real_launch.blood` | `launches`, `antigravity` |
| A plan's sign-in file is removed when the last command on its home ends, and at the next start after a crash. Its sessions stay | `src/accounts/plan_homes.blood` | Native tests. `antigravity`, `leftovers` |
| Conversations of a plan lent to one attempt. Its home and sign-in go away with the turn. The folders that hold its transcripts are links to a lasting place: the computer's own `.claude` and `.gemini` folders, and the plan's folder for Codex | `src/turn_homes.blood`, `src/turn_homes.c`, `src/providers/real_launch.blood` | Native test. `lent_plans` |
| MCP servers from the company's grants and from the bot's `bot.yaml`. A server that cannot be used is named in the turn. Reading `bot.yaml` needs Python with PyYAML, as Tico's own installation has | `src/providers/real_mcp.blood`, `src/declared_servers.blood`, `src/bot_manifest_reader.blood` | Native tests. `tests/manifest_reader.py`, `tests/real_hub.py` |
| A person's own Codex tool servers are turned off in a bot's turn | `src/providers/codex_own.blood` | Native tests. `tests/real_clis.py` |
| `GH_TOKEN` and `GITHUB_TOKEN` of the turn's own lent access, never the owner's and never in a person's own chat | `src/turn_github.blood` | Native tests. `tests/full_e2e_real_mode.py`, `tests/real_clis.py` |
| Tico's own tool server named in the settings of all four commands, with the lease descriptor and never the token. The hub lists the tools. An ordinary agent of Tico 0.7.0 gets none and uses the `tico` command | `src/providers/real_mcp.blood`, `src/providers/real_launch.blood` | Native tests. `launches` and `antigravity` check the entry. `tests/full_e2e_real_mode.py` makes a tool call through `fixture-tools`, and `tests/real_hub.py` uses the `tico` command |
| Antigravity usage after a turn, once in ten minutes for each plan, with a private copy of the sign-in | `src/accounts/agy_usage.blood` | Native tests. `antigravity` |
| Leased Claude and Codex refreshes with a saved receipt, Codex usage and models, Claude usage | `src/accounts/real_plans.blood`, `src/accounts/codex_talk.blood` | Native tests. `plan_jobs` and `garbled_logins`, except the Claude usage request, which has one fixed vendor address and is never made in a test |
| A Codex plan token that expires during a turn. The turn waits up to eight seconds for a newer one from the hub and then goes on | `src/accounts/codex_renewals.blood`, `src/providers/codex.blood` | Native tests. `renewal` |
| The same while the runner stops | `src/scheduler.blood` | `scheduler` case `stopping_renewal` |
| A Claude login renewed during a turn, here or on another computer, written into that turn's home without its refresh token | `src/accounts/claude_renewals.blood` | Native tests. `scheduler` case `claude_login` |
| Codex Connect, sign-in and sign-out | `src/accounts/real_signin.blood` | Native tests. `sign_ins` covers Connect. Sign-in and sign-out share the code that `own_accounts` runs for the other two |
| Claude Connect with a setup token or a full login, sign-in and sign-out, on a private terminal | `src/accounts/signin_terminal.blood`, `src/accounts/real_signin.blood` | Native tests. `terminals`, `own_accounts` |
| Antigravity Connect, sign-in and sign-out | `src/accounts/agy_signin.blood`, `src/accounts/real_signin.blood` | Native tests. `terminals`, `own_accounts` |
| Account switching for Codex and for Claude outside macOS. The old login is kept until the new one works and is put back if it does not, also at the next start after a crash | `src/accounts/real_signin.blood` | Native tests. `terminals` and `own_accounts` cover Codex only. `scheduler` case `killed_switch` |
| Credential imports from a bot's secrets file | `src/accounts/real_imports.blood` | Native test. `imports` |
| Separate settlement of overlapping model calls in one turn | `src/services/model.blood` | Native test of the ledger only |

## What is missing

### Sign-in and plans

* Switching an Antigravity account, or a Claude account on macOS, is refused in plain words, because that login may be in the system key store. The person can sign out and then sign in. The shared-key choice and account removal are refused too.
* A terminal sign-in needs `/usr/bin/script`. Its macOS form was tried by hand with a fake prompt. Its Linux form has not been tried.
* A sign-in reads only the link and the token from the terminal. It reports a fixed sentence for each failure and never the command's own words, so an unusual failure is less clear to the person.
* A sign-out leaves no lasting mark that this computer was signed out on purpose.
* After a crash in the middle of a switch, the next start puts the old login back, unless somebody signed in by hand meanwhile. The hub shows the switch as failed. A login that cannot be put back stays in `login-kept` and is tried again at each start.
* A turn learns of a login renewed on another computer when the plans are next read, up to a minute later. A Codex turn that waits for one asks every second.
* The Claude model list for a plan is not reported. A Codex model list is not checked for being cached.
* Sign-in progress lines and trace are empty. A Codex device code is read from standard output only.
* A Codex or Claude login its command refreshed and the hub did not take stays on disk until a later turn on that home. Removing it would end the plan's sign-in everywhere. If the plan is taken away first, that file stays.

### Launch

* Tico's tools in a real turn are those of the Tico installation on the computer: its `clients/hubmcp.py` and its `tico` command, found through `TICO_ROOT` or in a folder above the runner. Without an installation a turn is given the runner's own `fixture-tools`, whose names and arguments are not the hub's.
* The published Claude Code 2.1.358, Codex 0.180.0 and Pi 1.12.0 start Tico's hub tools with the turn's lease and get an answer. This is checked on Linux by `tests/real_clis.py`. Other versions, macOS and Antigravity are not checked.
* Third-party MCP connections that need the hub's relay are not offered.
* A bot's existing Claude or Gemini settings are not linked into a plan's home.
* An environment grant with several lines is refused. A file grant is not.
* Browser variables are not passed to a real turn.
* A provider argument with a line break fails its turn, because the host reads one argument a line.
* A secret the model writes in pieces is masked only when the pieces belong to the same stream of text.
* Reading an Antigravity reply back from its step database is not part of this work.

### Concurrent model calls

The ledger can hold several calls for one turn. The inherited socket and the browser endpoint still carry one at a time, so the limit is not lifted from end to end. The private model exit is refused for a real turn. A real provider command calls its vendor itself and has no such limit.
