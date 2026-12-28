# Development record

UTC on 2026-12-28. The goal clock started at 11:13:52. Reference
`ticoteam/tico@c4cf6bd11319fd042c6d2156ad8bdc991ba35327` is read-only.
Three GPT-6.3 Astra High agents joined for provider protocols, durability
and lifecycle respectively. Verification and integration are centralized.

The user changed the worker policy during setup. The [original capacity
request](https://github.com/ticoteam/runner-blood/actions/runs/52283043371)
was queued with no worker when superseded. [GitHub-hosted capacity
check](https://github.com/ticoteam/runner-blood/actions/runs/52283681575)
succeeded on ubuntu-24.04 x64, 4 CPUs, 16,367,496 kB, 85 GB free, AVX2.
All subsequent work uses standard GitHub-hosted runners. No local builds.

The runner uses Blood 0.0.25 and system SQLite via a narrow C binding.
The reference partial index on a constant expression must survive writes
and reopen. Do not infer compatibility from database creation alone.
The schema contract and workload are adapted from Apache-2.0 Tico.
LICENSE and NOTICE preserve the upstream terms and attribution, including
the MIT notice for the T3-derived reference rules. No upstream runner
code is linked into this binary.

All unreported outcomes and usage breakdowns remain unknown. Full parity,
timing and resource measurements are pending. The baseline is not frozen.
