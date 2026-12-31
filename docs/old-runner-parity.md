# Old Rust runner compatibility

The original inventory compares the Rust runner of Tico v0.6.618 (`975f3542995b`, folder `runner-rs`) with this repository at `810cb9b`. It was made by reading both, module by module, with the server's code for what each answer is used for. Nothing was measured for it. The subsequent implementation notes track work on the combined branch. A test link identifies coverage to run. It does not imply the latest revision passed.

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
* Before removing an idle task's worktree, Blood saves drafts under `refs/tico/session-wip` and verifies the saved copy. A folder that cannot be preserved stays.
* `engine` says `rust`, because the hub accepts no other name than that and `python`.

## Needed, and built after this list

These are on `turn-setup`, each with a test that fails without it.

| What was missing | What a user would notice | Test |
| --- | --- | --- |
| Work that the Rust runner put in `refs/tico/session-wip` | After the switch, unsaved work of an old task seemed lost | `bot_folder.py`, case `earlier_work` |
| Unsaved work of an idle task goes into Git, and its worktree makes room | With 30 such worktrees a new task had to work in the bot's own folder | `bot_folder.py`, cases `make_room` and `spare_trees` |
| A bot's folder that lost `AGENTS.md` and cannot move forward is cloned again | The bot stayed not ready until somebody repaired it | `bot_folder.py`, case `heal`; `repositories.py` |
| `GH_TOKEN` and `GITHUB_TOKEN` in a turn | A script that reads them, and does not call `git` or `gh`, had no access | `full_e2e_real_mode.py`, `real_clis.py` |
| A person's own Codex tool servers stay out of a bot's turn | A bot got tools that nobody gave it | `real_clis.py`, unit tests in `codex_own.blood` |
| Tools, mail request and warnings from `bot.yaml` | Declared tools were ignored, and Health did not say that a configuration differs | `manifest_reader.py`, `real_hub.py`, unit tests in `tool_servers.blood` |
| `upload` and `copy` in the live browser | Those two actions were refused | `full_e2e_real_mode.py`, `real_chrome.py` |

Four things differ from the Rust runner on purpose. A bot is told when its earlier work could not be put back, where the Rust runner only wrote it to its log. The list of all tokens, `TICO_GITHUB_TOKENS`, is not in a turn's environment, because `git` and `gh` ask for theirs. A `GH_TOKEN` that the company granted stays when the hub has no other to give. A copied login is also taken off the clipboard when the runner stops.

These two are on `ai-commands`.

| What was missing | What a user would notice | How common | Test |
| --- | --- | --- | --- |
| Installing, updating and turning off the AI commands from the app | The buttons do nothing, and Claude Code or Codex grows old until somebody updates it by hand | Common | `real_tools.py`; `real_hub.py`, cases `an_ai_turned_off_…`; `real_os_disk.py`, case `installs`; unit tests in `harness_update.blood` and `harness_work.blood` |
| Models that a provider adds | They are missing from the pickers until a release of the runner | Occasional | `real_tools.py`, unit tests in `claude_offers.blood` |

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
| Antigravity plans, Gemini keys and Agent Platform | [Registered ACP tests](../tests/real_antigravity.py) exercise method selection, a switch from legacy to unified sign-in, and a revision change. Keeping the thread ID alone loses the conversation on a new plan. The command needs access to its conversation folder and index, while each plan keeps its login private. |
| Private Git mirrors | [Local Git tests](../tests/repositories.py) cover a renamed default branch, stale hub metadata, an offline task and refusal to use a damaged mirror. [Image checks](../tests/real_image.py) check ownership. The authenticated fetch belongs in the supervisor's state folder. A separate checkout owner receives only a Git bundle, so the runner's folder remains private. A missing, empty refs directory can be recovered for a single user after verifying every packed ref remotely, checking for other users of the objects, and preserving the entire old mirror. Other uncertain cases, including isolated ownership, stay in place for inspection. |
| Burst workers | [Registered Burst checks](../tests/real_burst.py) use a private local Git remote. Preparation and launch each check the checkout. A successful push alone cannot establish handoff to Base. The commit must be on the remote default branch before completion. A restart can verify it but cannot push unreviewed commits. |
| Voice sessions, resume and input hints | Implemented in real mode. [Registered call checks](../tests/real_voice.py) cover subscription requirements, long notes, interruptions and accounting. The shared loop already handled speech in fixtures. The real HTTP path capped a query-bearing input poll at 64 KiB, and settlement dropped the filtered token events. |
| A user for each bot, Docker and confined jobs, groups of a checkout | On `isolation` |

## Needed, and on no branch

| What is missing | What a user would notice | How common | Size | Old code, and this one's |
| --- | --- | --- | --- | --- |
| An image with this runner, for the updater beside it | The runner asks an updater, but no image of it is published | Docker computers | M | `follow.rs`; `docker_updater.blood` |

## Linux functional results, 31 December 2026

One work-enabled binary passed all 72 common cases on Tico Cloud against the hub at `995d5ccb`. [Shards 1, 3 and 4](https://github.com/ticoteam/tico/actions/runs/52978510361) passed 37 cases. [Shards 2, 5 and 7](https://github.com/ticoteam/tico/actions/runs/52978594773) passed 22 cases and four additional handovers with v0.6.618. [Shard 6](https://github.com/ticoteam/tico/actions/runs/52978145382) passed 13 cases and a separate test that restarts the runner after the hub commits the answer but before its reply arrives. That job also passed 891 Blood unit tests.

The [CLI checks](https://github.com/ticoteam/tico/actions/runs/52978723213) used published commands and simulated providers. The [image check](https://github.com/ticoteam/tico/actions/runs/52979596921) used a disposable offline image. All five runs logged the same SHA-256, `64dfec27db1f02a1e71c5e2360f0044355f914e08220c19c9430362ff832547e`. The source at `eb9e12d` differs from `e295a79` only in a Docker updater test. The [comparison build](../ci/claim-build.sh) enables claiming on enrollment. Development builds require explicit opt-in. This result does not establish compatibility with a live vendor, macOS or a production Docker rollout.

## How to repeat the checks

Run [focused regressions](../ci/parity.sh) and the [common hub cases](../ci/parity-hub.sh) on separate disposable VMs. The [hub driver](../tests/parity_hub.py) counts failures on the reference runner too.

The common driver selects 50 cases on the first four shards, one 67.5 MB history case on the seventh, eight AI command cases and 13 background job cases for each runner. The second shard sends six deferred messages through the real hub, then checks that one resumed Codex turn gets the full 4.32 MB in order. The stop and slow-fetch checks retain their functional assertions and repetitions. Their latency comparisons wait for the benchmark. The fifth shard also tests handover with a clean shutdown and a hard kill. The sixth includes the large event previously omitted on Rust. The old runner may fail a case. Record that result separately from a regression in either candidate. Keep the hub fixed while testing a new Rust revision. [Linux host checks](../ci/parity-os.sh) and the [offline container trial](../ci/parity-image.sh) require fresh VMs. The container trial needs a preloaded image for full mode. No version is published by these scripts.

| User-visible behavior | Relevant source or test | Checks and limits |
| --- | --- | --- |
| Long conversations | [History](../tests/full_real_scheduler.py), [reply boundaries](../tests/real_network_faults.py), [pipe](../tests/native/turn_pipe.c) | Verify the complete visible page on resume, Unicode, stop and retry behavior on large replies, and a slow provider. The [transport limits](real-mode.md) remain a difference from Rust. |
| Published provider commands | [Offline CLI driver](../ci/parity-hub.sh), [cases](../tests/real_clis.py) | Run the separate `clis` shard for all three versions. Published commands use a simulated provider in a loopback-only namespace. This does not exercise live accounts. |
| A freshly enrolled computer can take its first assignment | [Work preference](../src/claim_setting.blood), [test build](../ci/claim-build.sh) | A normal development binary stays idle without explicit permission. Compare the separate work-enabled binary with Rust, including an explicit false. |
| Remote browser and model connections | [Browser](../tests/real_browser_exit.py), [models](../tests/real_model_exit.py) | Loopback tests cover authorization, routing and refusal. Real upstream service compatibility remains unverified. |
| Shared screens and per-turn virtual displays | [Settings](../tests/real_screen.py), [Xvfb](../tests/real_screen_host.py) | Validate the operating system, both session roles, cleanup and restart. |
| Organization-managed Claude and session naming | [Policy](../src/providers/claude_policy.blood), [turns](../tests/real_managed_claude.py) | A real managed deployment has not been used. Check prompt jobs separately. |
| Vault migration from pre-grant registrations | [Source planning](../src/commands/migration.blood), [imports](../src/accounts/real_imports.blood) | Run `doctor --check-migration` before switching. If pending, let the approved Rust runner finish first. Explicit imports cover individual bot files only. Shared and process-only entries still need the existing migration or administrator setup. Keep the original files until grants are verified. This remains a difference for older installations. |
| Company proxies and certificate roots | [Trust selection](screen-exit-trust.md) | Validate the OS store on a Mac. There is no embedded fallback here. |
| Disk pressure and updates | [Search policy](../src/disk_searches.blood), [transport](../tests/full_transport_auth.py), [updater](../tests/docker_real_updater.py) | Check two-sample decisions without running a real disk-wide search. Verify recovery and rollback against the pinned companion. |
| Flight history, status files and provider login checks | [Recorder](../tests/flight_live.py), [registration](../tests/full_transport_auth.py) | Verify live writes, startup and concurrent doctor with per-bot users. |
| Custom folders, checkout boundaries and run attribution | [Provider tests](../tests/full_providers_login.py), [Git tests](../tests/bot_folder.py) | Check registered paths, shared sources and aliases. Exercise existing and missing trailers with and without remote progress. |
| Interrupted watcher | [Recovery](../src/watch_run.blood) | Verify a crash before reporting, failed writes during rollback and replacement of the state directory. Recovery covers top-level files up to 1 MiB total and 1,024 entries. A report accepted just before a crash can replay. |
| Commands and gateway limits | [Display paths](../ci/command_paths.py), [scheduler](../tests/full_real_scheduler.py) | Check that command arguments stay private and a leased model stops 90 seconds before the 24-hour limit. The clock test does not wait a full day. |
| AI plan changes and inbox summaries | [Fallback](../src/providers/real_launch.blood), [pool prompts](../tests/real_pool_prompts.py) | Verify a plan offered only on the original claim, activation refusal and a provider switch. Check all three prompt protocols. |
| Large tool declarations | [Reader tests](../tests/manifest_reader.py) | Preserve the first 30 named tools for the hub. Blood still limits the manifest to 1 MiB, the server list to 64 and the encoded tool payload to 50,000 bytes. Check that omissions are visible in Health and during the turn. Rust can pass more servers. |
| Meeting importer changes | [Relay hints](../tests/real_relay_hints.py) | Verify updates during an existing read, reconnect and polling fallback. |

## What the comparison did not settle

The initial source review missed a difference in continuation. A resumed session could silently lose older visible messages to the handover budget. The new test checks the text received by Pi. Drive, capture, diagnostics, subprocess cleanup, lease handling, upload pacing and ordinary event delivery still need runtime confirmation. Timing and capture truncation can still differ. The provider used to receive the hub's short-lived tool grant. Rotation changed the process fingerprint and forced another launch. The [relay](../src/tool_loans.blood) now supplies a conversation-specific loopback address and stand-in. The [two-turn test](../tests/full_e2e_real_mode.py) checks the provider PID, refusal between turns, and rotation of the upstream grant. A shared company Codex home is closed after the turn. Blood also closes providers that need private files or a model gateway lease. Rust can keep some of those processes, including isolated Pi. A cold process can still resume its conversation from disk. The 413 download handling uses the size message only if the hub returns an HTTP status. A transport failure still gives a generic error. Claude reset credits with the runner's user agent remain unverified.

The review found handlers for `TICO_TURN_PATH`, `TICO_GITHUB_BOT`, `TICO_TURN_DISPLAYS`, `TICO_FLIGHT_RECORDER`, `TICO_RUNNER_TIMINGS` and the watcher and per-user settings. Rust emits `TICO_UPDATE_RETRY` without a current reader. `TICO_UPDATER_CHECKOUT_PARSER` and `TICO_REPLAY_RECORD` are test controls. `TICO_GIT_OWNED_ROOTS` is for the Python checkout updater. Blood has its own binary updater. For `TICO_RUNNER_ENTRY`, verify the current `runner_support` value against the hub. Legacy Python entrypoints remain specific to the original deployment.
