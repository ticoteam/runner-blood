# Pinned reference inventory

The [runner reference](https://github.com/ticoteam/tico/tree/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs) supplies the behavioral contracts. Its Apache-2.0 terms and notices are in LICENSE and NOTICE. The hosted generator reads committed blobs via `git ls-tree` and `git show` at that exact commit. Nothing from the reference tree runs.

Each revision's `reference.csv` lists every tracked runner-rs file and each explicit Rust test declaration found inside it. It records the source line, name, ignore attribute, closest implementation, related verification step and gaps. `reference-summary.md` groups the same rows by kind and coverage status and links to the workflow.

| Classification | Interpretation |
| --- | --- |
| Verified | An explicitly mapped behavior has a direct assertion in a successful Blood verification step for this revision. A model schedule only verifies the observed fields at the trace boundary. |
| Partial | Related code or evidence exists. Scope, execution or equivalence is incomplete. A matching file name and a passing suite are insufficient to promote the row. |
| Missing | No established counterpart or no reliable test classification. The gap column distinguishes an omission, platform dependency or excluded action when known. |

The step outcome belongs to the related suite. A skipped, failed, cancelled or unknown step contributes zero verified rows. Ignored cases stay visible. The report counts source declarations across platforms, including conditional code. It masks strings and comments and preserves unresolved test attributes as gaps. It does not expand procedural macros, generate parameterized cases, evaluate target conditions or count assertions inside a single test. Nested comments or nonstandard attributes can require manual review. Fixture files and tests are separate inventory units, so their totals cannot be combined into a parity percentage.

## Reproduction

On a trusted GitHub-hosted ubuntu-24.04 x64 worker, check out the public pinned reference to an independent directory without persisting credentials. From this project, run the generator with the checkout root as its first argument and supply only observed step outcomes. For example, omitting all options for step outcomes yields a source-only baseline with no verified assertions.

```sh
python3 tests/storage_inventory.py "$REFERENCE_CHECKOUT" --out "$RUNNER_TEMP/inventory"
```

The optional flags `--unit`, `--storage`, `--models`, `--lifecycle`, `--providers`, `--integration`, `--worktrees`, `--commands`, `--catalog`, `--jobs` and `--benchmark` take the corresponding workflow step outcomes. The workflow should retain the CSV and summary together. These files contain public source paths and test names. The generator never writes recordings, transcript contents, raw process logs or user data.

## Review limits

The inventory is a coverage ledger. It cannot establish complete parity for a module. Provider transcripts still require whole-frame comparison under the reference normalization rules. Synthetic scheduler checks do not prove OS process behavior. Installation, real accounts, real updater effects and live credentials are outside this experiment. Fresh installs skip the obsolete mail data migration. Upgrades requiring that migration and any unverified active cleanup behavior remain explicit gaps.
