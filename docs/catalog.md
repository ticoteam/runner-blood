# Harness catalog and prompt assembly

The Blood implementation uses the [four pinned harness descriptions](https://github.com/ticoteam/tico/tree/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/harnesses) as data contracts. The `catalog` command accepts synthetic JSON on stdin. The only inputs are fields in that document. It never searches the operator's machine or runs a login, install or update command.

| Operation | Input fields | Coverage |
| --- | --- | --- |
| `manifest` | `harness` | Resolves Claude Code, Codex, Antigravity and Pi to the executable name, runtime, provider labels, supported login and capability metadata. A provider with no dedicated CLI resolves to Pi in assignment configs. |
| `update` | `harness`, `version`, `latest`, `broken` | Compares the first version triplet against the minimum and exact or ranged exclusions. Reports whether an update would run. Installation is disabled. |
| `readiness` | `assignments` | Formats the schema version, runtime summaries and bot preflight rows. An assigned synthetic peer defaults to ready. A missing peer defaults to unavailable. Optional per-assignment `probe` data supplies version, installation state, sign-in result, models, goals and commands. Each bot uses its own observation. The runtime reports the most severe state. |
| `fallback` | `config`, `used` | Chooses a configured replacement or a company candidate, respecting opt-out, rejected or blocked providers, expiry of login holds, unavailable keys, previously tried runtimes and the separate Gateway slot. The replacement preserves the requested effort and compaction boundary. |
| `prompt` | `attempt` | Produces a turn prompt from current message, task, checkpoint, goal, routine, notes, metadata, strategy, relevant history and a final run header. A bare synthetic message passes through unchanged. Cross-provider history excludes restricted messages and the personal Assistant room. Earlier context is bounded to 64,000 UTF-8 bytes. |

## Checks

The hosted workflow runs `python3 tests/catalog.py "$RUNNER_TEMP/runner"`. The cases exercise all four manifest selections, unknown input, five version boundaries, divergent profile states, Pi per-bot keys, missing repositories, mismatched declarations, legacy Antigravity migration, blocked and held providers, personalized fallbacks, history order, task checkpoints and private-message exclusions. Results for the initial catalog revision are pending.

## Limits

Manifest data is compiled into the catalog. Dynamic TOML loading, YAML parsing and command discovery from repository files are unverified. Readiness consumes normalized synthetic observations. It does not inspect operator credentials, a local keychain, installed executables, private account data or real checkout paths. Provider status probes, disk measurements, login side effects and periodic refresh scheduling require separate synthetic tests. Upgrade metadata is exercised in memory, without fetching a binary. Prompt instructions use independent wording. Standing-context digest reuse, all onboarding and voice rules, complete proxy instructions, full page context and exact upstream prompt bytes remain unverified. The bounded replay uses bytes, so multibyte text can fit fewer characters than the upstream character budget.
