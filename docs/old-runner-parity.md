# What the old Rust runner did and this one does not

This compares the Rust runner of Tico v0.6.618 (`975f3542995b`, folder `runner-rs`) with this repository at `810cb9b`. It was made by reading both, module by module, with the server's code for what each answer is used for. Nothing was measured for it. The Rust runner that came later is left out on purpose.

"Common" means that an ordinary computer meets it in a normal week. Sizes are S (under a day), M (a few days) and L (more). A branch is named without its `mchusma/prod-next-` prefix.

## Needed, and built with this list

All of these are on `updates-worktrees`, each with a test that fails without it.

| What was missing | What a user would notice | How common | Test |
| --- | --- | --- | --- |
| Following the hub's release, waiting for running turns, a default source | A computer stays on its old version until somebody runs a command | Common | `full_transport_auth.py`, `real_os.py`, `real_os_service.py` |
| Room for more than 30 task worktrees of one bot | The 31st task works in the bot's own folder, one at a time | Busy bots | `bot_folder.py`, case `spare_trees` |
| Repositories cloned ahead, reported, and removed after 30 unused days | The first task in a repository waits for its clone, and Health shows no repositories | Common | `repositories.py` |
| Whether goals work, and the commands of a chat | `/goal` is refused and the `/` menu is empty | Common | unit tests in `checkup.blood` |
| The bot's own instructions, skills and commands | The app shows empty instructions for each bot | Common | `full_e2e_real_mode.py`, unit test in `instructions.blood` |
| The address of a tool that is called through the hub | A tool with a company key fails: the bot has a stand-in key and no address | Likely common | `full_e2e_real_mode.py`, unit test in `real_env.blood` |
| A person's click on the live browser's picture | Clicking on the page does nothing | Common | `full_e2e_real_mode.py` |
| Turn limits without a setting on a cloud machine | One heavy turn can take the whole machine | Cloud machines | unit test in `turn_limits.blood` |
| Claude waits for its tool servers when a session goes on | Now and then a bot says that its Tico tools are gone | Common | unit test in `real_launch.blood` |
| The computer's own Git sign-in where a company has no GitHub App | Every push and `gh` call over HTTPS fails | Companies without the App | `full_git_creds_disk.py` |
| On a Mac a login shell finds the turn's `gh`, not the owner's own | A bot could act as the owner on GitHub | Macs with `gh` | `full_e2e_real_mode.py`, unit test in `credential_desk.blood` |
| Commits that were never pushed go out at the start | They wait for the bot's next turn | Occasional | `repositories.py` |
| A person's own chat without the owner's Git access | Such a chat could push as the computer's owner | Every such chat | unit test in `credential_desk.blood` |

These are on `disk-health`, each with a test too.

| What was missing | What a user would notice | How common | Test |
| --- | --- | --- | --- |
| Clean-up of a full disk beyond package caches | A computer fills up sooner. The projects' own volume is not watched, and the hub is not told what was removed | Common on small disks | `real_os_disk.py`, case `room`; unit tests in `disk_sweep.blood` and `disk_desk.blood` |
| `disk`, `github_auth`, `browser_launch`, `container_exec`, `engine` and `recent_errors` in Health | Less to go by when a computer has a problem | Common | `computer_health.py`, unit tests in `health_probes.blood` and `recent_errors.blood` |
| Load of an idle computer | The Pool cannot see what slows one down | Pool only | `computer_health.py`, unit tests in `idle_load.blood` |

The clean-up keeps more than the Rust runner did:

* What a bot that moved away left behind goes only when it is a checkout that its origin has whole. The Rust runner also removed loose files there.
* A temporary folder goes only when a known tool made it. The Rust runner went by age alone.
* An idle task's worktree with unsaved work stays. The Rust runner saved that work to a hidden reference and removed the worktree.
* `engine` says `rust`, because the hub accepts no other name than that and `python`.

## Needed, and built on `logins`

| What was missing | What a user would notice | How common | Test |
| --- | --- | --- | --- |
| The company's default fallback, and saved login limits | A bot at its limit stops where it went on with another provider | Common | `real_hub.py`, case `company_fallback_for_a_spent_login`; unit tests in `company_fallback.blood` |
| A key for Claude from Tico, the computer or the environment | A provider that is paid by key shows as signed out | Some companies | `real_hub.py`, case `computer_key_signs_claude_in`; `full_providers_login.py`; unit tests in `claude_key.blood` |
| Email and plan of the computer's own login, and a ChatGPT login that ended | The app shows no account, and a dead login still counts as signed in | Common | `real_hub.py`, case `accounts_have_names_and_an_ended_login_shows`; unit tests in `own_account.blood` |
| "Refresh usage" for the computer's own login and for Claude with a setup token | The button does nothing | Occasional | `real_hub.py`, case `usage_is_read_when_asked`; unit tests in `refresh_reports.blood` and `real_refresh.blood` |

## Needed, and built on other branches

| What was missing at `810cb9b` | Where it is |
| --- | --- |
| A bot's `watchers` | Merged |
| Sizes of session folders, and removing old ones | Merged |
| Crash reports, a full disk, a trial of a new version with a way back | Merged |
| Removing an account from a computer | Merged |
| The company's or computer's key for Codex | Merged. A key that the operator put on the computer itself signs Codex in on `logins` (`real_hub.py`, case `operator_key_signs_codex_in`; unit tests in `computer_key.blood`) |
| The live browser's `download` | Merged |
| A user for each bot, Docker and confined jobs, groups of a checkout | On `isolation` |

## Needed, and on no branch

| What is missing | What a user would notice | How common | Size | Old code, and this one's |
| --- | --- | --- | --- | --- |
| Installing, updating and turning off the AI commands from the app | The buttons do nothing, and Claude Code or Codex grows old until somebody updates it by hand | Common | L | `harness_tools.rs:1367-2595`; `harness_live.blood:79` works on fixtures only |
| `GH_TOKEN` and `GITHUB_TOKEN` in a turn | A script that reads them, and does not call `git` or `gh`, has no access | Common | M | `gitcred.rs:528`; `gitcred.blood`, `git_environment` |
| Models that a provider adds | They are missing from the pickers until a release of the runner | Occasional | S-M | `readiness.rs:118,280`; `readiness.blood:69` |
| `upload` and `copy` in the live browser | Those two actions are refused | Occasional | M | `host.rs:573,608`; `browser_bridge.blood` |
| Tools, mail request and warnings from `bot.yaml` | Declared tools are ignored, and Health does not say that a configuration differs | Occasional | M | `perbot.rs:28`, `readiness.rs:1108`; `real_mcp.blood:93` |
| A person's own Codex tool servers stay out of a bot's turn | A bot gets tools that nobody gave it, and starts more slowly | Computers with a personal Codex | S-M | `hosts/codex.rs:225`; `codex.blood:71` |
| A bot's folder that lost `AGENTS.md` and cannot move forward is cloned again | The bot stays not ready until somebody repairs it | Occasional | M | `fetchrepo.rs:262`; `bot_checkouts.blood:92` |
| Work that the Rust runner put in `refs/tico/session-wip` | After the switch, unsaved work of an old task seems lost. It is still in Git | Once for each computer | M | `sessions.rs:1187`; `bot_folder.blood` |
| An updater beside the Docker image | A computer in Docker is updated by hand | Docker computers | L, needs an image first | `follow/`; `release_desk.blood` |

## Rare

| What is missing | Size |
| --- | --- |
| Voice | L |
| Another computer as the exit for models or the browser | L |
| The computer's screen, and a virtual display for a turn | L |
| Burst machines | L |
| A second Antigravity plan, and Antigravity by a Gemini key or the Agent Platform | M |
| Claude managed by an organisation | M |
| Moving an older computer's secrets into the vault | M |
| Certificates from the macOS keychain, and an embedded root list | M |
| A private Git mirror beside each clone | M |
| Ending a turn's search of the whole disk | S |
| `flight summary`, `screen` commands, and a `doctor` that asks the providers | M |
| The status that `scripts/tico-computer` reads from files | S |
| `repos` in `runner.json`, a Claude session's name, the `Tico-Run` line in a bot's own commits | S |
| Refusing a bot's folder inside Tico's own installation | S |
| An update that failed for want of space is tried again as soon as there is room | S |

Two differences are choices. The Rust runner also removed a task's worktree with unsaved work, after it had put that work in a Git reference. This one keeps the worktree. The Rust runner asked for relay hints each minute, which this one does not need.

## What the comparison did not settle

These old modules were read quickly, and no difference was found in them: `drive`, `continuity`, `capture`, `redact`, `run_diagnostics`, `reap`, `turn_sweep`, `wire`, `manifest`, `cli_contract`, `hosts/pi`, `hub_paths`, `events`, `client`, `lease`, `upload_pace`, `model_subscriptions`, `tool_relay`, and the start and outline of the browser. A difference there would show in the real hub suite only for what that suite does. Whether Claude gives its reset credits to this runner's user agent, `tico-runner`, was not proven either way.

These settings of the Rust runner are ignored: `TICO_RUNNER_COMPOSE`, `TICO_RUNNER_ENTRY`, `TICO_UPDATER_URL`, `TICO_UPDATER_TOKEN_FILE`, `TICO_UPDATER_CHECKOUT_PARSER`, `TICO_UPDATE_RETRY`, `TICO_GIT_OWNED_ROOTS`, `TICO_TURN_PATH`, `TICO_TURN_DISPLAYS`, `TICO_FLIGHT_RECORDER`, `TICO_RUNNER_TIMINGS`, `TICO_REPLAY_RECORD` and `TICO_GITHUB_BOT`. `TICO_WATCHER`, `TICO_WATCHER_STATE`, `TICO_RUNNER_BOT_GID`, `TICO_RUNNER_TURN_DIR`, `TICO_RUNNER_TURN_UIDS` and the Docker ones belong to the branches above.
