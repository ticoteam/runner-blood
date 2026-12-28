# Simultaneous provider process memory

[Run 52302553985](https://github.com/ticoteam/runner-blood/actions/runs/52302553985) at 7a2d210 on standard hosted Ubuntu 24.04 x64, AMD EPYC 9V45. All 15 trials passed. The [workflow](../.github/workflows/overlap.yml) uses Blood 0.0.25 with `--release`. The runner binary was 3,636,640 bytes. This short-turn measurement is independent of the [paced 2,000-delta study](loopback.md).

## Barrier readings

Each cell shows the median of five trials and the observed range. Values are KiB. Linux RSS counts shared pages in multiple processes. Proportional set size (PSS) apportions those pages. The runner includes its in-process SQLite, libcurl and process adapters. A single Python process hosts the threaded loopback hub, orchestration and assertions. Each child is an isolated system Python process speaking Pi RPC. No other provider is measured in this experiment.

| Children | Runner RSS | Sum of child RSS | Hub and driver RSS |
|---:|---:|---:|---:|
| 1 | 17516 (17476–17708) | 10996 (10992–11028) | 22880 (22856–22896) |
| 10 | 17796 (17608–17920) | 109912 (109808–109980) | 23076 (22652–23212) |
| 30 | 17980 (17896–18052) | 329944 (329712–330052) | 23856 (22736–24092) |

| Children | Runner PSS | Sum of child PSS | Hub and driver PSS |
|---:|---:|---:|---:|
| 1 | 9572 (9507–9658) | 5271 (5268–5274) | 12700 (12686–12724) |
| 10 | 9758 (9632–9825) | 48192 (48188–48212) | 12433 (12023–12602) |
| 30 | 9949 (9878–10016) | 139322 (139305–139340) | 13040 (11919–13253) |

## Elapsed time and CPU

Time to barrier includes starting the runner and reaching the final prompt. The sampling interval covers sequential reads from `smaps_rollup` while every child remains held. These are observations of one stable process group over that interval, not an atomic kernel snapshot. Wall time includes the configured idle exit. CPU includes the runner and its reaped descendants. The [phase records](evidence/overlap/resources.jsonl) also include the hub and driver for all five trials together at each load. GNU time reports the largest single-process RSS for those phases. The [trial data](evidence/overlap/) retain individual child RSS, user and system CPU, I/O, context switches and event counts.

| Children | Ready ms | Sampling ms | Wall s | Runner tree CPU s | Mean cores |
|---:|---:|---:|---:|---:|---:|
| 1 | 36.020 (35.858–36.081) | 1.201 (1.182–1.258) | 0.502 (0.502–0.503) | 0.031 (0.030–0.033) | 0.062 (0.059–0.065) |
| 10 | 100.339 (99.039–101.807) | 3.494 (3.408–3.516) | 0.619 (0.618–0.771) | 0.233 (0.231–0.241) | 0.376 (0.312–0.385) |
| 30 | 261.303 (251.149–264.812) | 8.523 (8.162–9.075) | 0.840 (0.829–1.176) | 0.704 (0.696–0.705) | 0.828 (0.599–0.850) |

## Reproduction and checks

Run [tests/overlap.py](../tests/overlap.py) on the trusted hosted worker with the optimized executable and each of 1, 10 and 30. Each trial uses a fresh temporary database. Machine capacity and the server limit match the requested load. Separate bot identities and human-origin synthetic prompts use the ordinary managed reservation and start paths. The fake provider acknowledges its prompt and blocks on a common release file. Before and after sampling, the exact set of distinct marker PIDs must equal the runner's direct children and the read-only updater query must return the requested count.

After release, each child produces three identifiable text deltas and one answer. Each attempt must be claimed, started and completed exactly once, with eight events observed per attempt in this series. The test compares every sequence, kind and payload with the durable database, including the final acknowledgement and receipt. It checks the three deltas and the expected reply independently. The five rounds at 30 turns each delivered 240 events. The work is deliberately short. These Python peer sizes and launch costs cannot predict those of a vendor CLI or model workload.
