# Pinned reference inventory

The [runner reference](https://github.com/ticoteam/tico/tree/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs) supplies the behavioral contracts. Its Apache-2.0 terms and notices are in LICENSE and NOTICE. The hosted generator reads committed blobs via `git ls-tree` and `git show` at that exact commit. Nothing from the reference tree runs.

Each revision's `reference.csv` lists every tracked runner-rs file and each explicit Rust test declaration found inside it. It records the source line, name, ignore attribute, closest implementation, related verification step and gaps. `reference-summary.md` groups the same rows by kind and coverage status and links to the workflow.

| Classification | Interpretation |
| --- | --- |
| Verified | An explicitly mapped behavior has a direct assertion in a successful Blood verification step for this revision. A model schedule only verifies the observed fields at the trace boundary. |
| Partial | Related code or evidence exists. Scope, execution or equivalence is incomplete. A matching file name and a passing suite are insufficient to promote the row. |
| Missing | No established counterpart or no reliable test classification. The gap column distinguishes an omission, platform dependency or excluded action when known. |

The step outcome belongs to the related suite. A skipped, failed, cancelled or unknown step contributes zero verified rows. Ignored cases stay visible. The report counts source declarations across platforms, including conditional code. It masks strings and comments and preserves unresolved test attributes as gaps. It does not expand procedural macros, generate parameterized cases, evaluate target conditions or count assertions inside a single test. Nested comments or nonstandard attributes can require manual review. Fixture files and tests are separate inventory units, so their totals cannot be combined into a parity percentage.

The checked-in ledger describes `f4ff3fc`, an older revision than this tree, and a reference pin that newer runner releases have passed. Its mapped tests ran in the synthetic fixture. The mapping is by hand and by path pattern, so any file that a pattern names counts at least as partial. That is why Missing reads zero. What a real computer does is covered only by the [real mode](real-mode.md) drivers, and its gaps are listed there.

## Reproduction

On a trusted GitHub-hosted ubuntu-24.04 x64 worker, check out the public pinned reference to an independent directory without persisting credentials. From this project, run the generator with the checkout root as its first argument and supply only observed step outcomes. For example, omitting all options for step outcomes yields a source-only baseline with no verified assertions.

```sh
python3 tests/storage_inventory.py "$REFERENCE_CHECKOUT" --out "$RUNNER_TEMP/inventory"
```

The optional flags `--unit`, `--storage`, `--models`, `--lifecycle`, `--providers`, `--integration`, `--worktrees`, `--commands`, `--catalog`, `--jobs` and `--benchmark` take the corresponding workflow step outcomes. The workflow should retain the CSV and summary together. These files contain public source paths and test names. The generator never writes recordings, transcript contents, raw process logs or user data.

## Review limits

The inventory is a coverage ledger. It cannot establish complete parity for a module. The ten pinned recordings are checked offline in both directions with [replay normalization](providers.md). [Synthetic contract checks](wire.md) separately exercise actual HTTP and stream traffic. These tests leave unobserved variants open. Synthetic scheduler checks do not prove OS process behavior. Installation, real accounts, real updater effects and live credentials are outside this experiment. Fresh installs skip the obsolete mail data migration. Upgrades requiring that migration and any unverified active cleanup behavior remain explicit gaps.

## Deliberate exclusions

* At the pin, `src/upload_pace.rs:152–155` marks FIXED as test-only and `src/upload_pace/streamed.rs:435` uses it as a comparison. The 50 ms constant policy is available in the benchmark only. The scheduler uses adaptive delivery.
* `src/main.rs:614` still calls `mail_retire::once`. The scope comments in `src/mail_retire.rs:1–6` describe first-start retirement of data held by the former mail job. No old mail data is imported or used in this fresh development runner. Existing installations needing migration are unsupported. [Fixture cleanup](../src/maintenance/mail.blood) retains operator exclusions and idempotence. [Maintenance checks](../tests/maintenance.py) cover the two-pass and symlink behaviors at lines 226 and 264.
* The installation script and two certificates in the reference ledger remain outside the executable comparison. No installer runs. The TLS suite uses independent temporary certificate material. The upstream ignore file is repository metadata.

The [heartbeat action ledger](offers.md) separates the pinned order, actual HTTP offers and managed behavior behind each name.
