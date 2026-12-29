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

## Second cohort with shared renewal transport

[Run 52313172312](https://github.com/ticoteam/runner-blood/actions/runs/52313172312)
at `2ccbb85` used the runner source from [verified 0c21067](https://github.com/ticoteam/runner-blood/actions/runs/52311856027).
Only the sampling script changed between those two revisions. The worker
was an Intel Xeon 6975P-C on Ubuntu 24.04 x64. Blood 0.0.25 produced a
4,136,416-byte optimized binary. Relative to the first cohort, both the
CPU model and several parts of the runner changed, including the shared
HTTP timer, append batching, provider handling and reporting. These numbers
measure that combined revision. They do not isolate the cost of the timer.

All 15 trials passed the same barrier and event checks. Across 205 distinct
starts and completions, 1,640 events matched exactly. The 30-child runner
median RSS rose by 2,912 KiB and median PSS rose by 2,937 KiB. All cells
give median (minimum–maximum), five fresh processes per load.

| Children | Runner RSS KiB | Child RSS sum KiB | Hub and driver RSS KiB |
|---:|---:|---:|---:|
| 1 | 18376 (18328–18436) | 10980 (10960–11012) | 23084 (23056–23100) |
| 10 | 18512 (18436–18668) | 109828 (109732–109888) | 23056 (22576–23196) |
| 30 | 20892 (20732–20964) | 329556 (329476–329688) | 23824 (22640–24108) |

| Children | Runner PSS KiB | Child PSS sum KiB | Hub and driver PSS KiB |
|---:|---:|---:|---:|
| 1 | 10410 (10375–10456) | 5610 (5603–5615) | 13572 (13545–13601) |
| 10 | 10604 (10527–10664) | 48633 (48629–48650) | 12916 (12436–13031) |
| 30 | 12886 (12760–12916) | 139643 (139623–139654) | 13439 (12254–13728) |

| Children | Runner CPU s | Child CPU sum s | Hub and driver CPU s | Runner tree CPU s |
|---:|---:|---:|---:|---:|
| 1 | 0.000 (0.000–0.000) | 0.010 (0.000–0.010) | 0.010 (0.009–0.010) | 0.028 (0.028–0.029) |
| 10 | 0.040 (0.040–0.040) | 0.170 (0.160–0.170) | 0.034 (0.034–0.036) | 0.229 (0.220–0.232) |
| 30 | 0.130 (0.130–0.140) | 0.560 (0.550–0.570) | 0.097 (0.095–0.107) | 0.710 (0.699–0.717) |

The driver used Linux waitid with WNOWAIT to read the exited runner's
user, system and reaped child counters before reaping it. These include
all runner threads. Each of four counters has a 10 ms tick. The zero
runner reading at one child means **below counter resolution**. The
more precise RUSAGE_CHILDREN total includes the runner and descendants.
The trial fails if the difference exceeds four ticks. Hub CPU uses
RUSAGE_SELF from spawn through exit, including polling and sampling,
excluding the later database comparisons. [Whole phases](evidence/overlap2/resources.jsonl)
include that validation. [Raw trials](evidence/overlap2/) retain the
individual tick counts, process memory, exits and timings.

| Children | Ready ms | Sampling ms | Wall s | Runner tree mean cores | Counter difference s |
|---:|---:|---:|---:|---:|---:|
| 1 | 30.839 (30.812–31.127) | 0.538 (0.443–0.566) | 0.449 (0.448–0.453) | 0.063 (0.063–0.065) | 0.018 (0.018–0.029) |
| 10 | 99.232 (95.236–105.073) | 1.257 (1.204–1.385) | 0.547 (0.542–0.555) | 0.421 (0.397–0.424) | 0.020 (0.019–0.024) |
| 30 | 244.043 (238.986–251.068) | 3.616 (3.246–3.694) | 0.757 (0.741–1.741) | 0.924 (0.411–0.958) | 0.017 (0.010–0.021) |

## Managed text gathering checkpoint

[Run 52359205373](https://github.com/ticoteam/runner-blood/actions/runs/52359205373/job/161946485972) at a06bd7d used the same Pi barrier protocol on standard hosted Ubuntu 24.04 x64, AMD EPYC 9V45. The optimized runner was 5,830,520 bytes. All 15 trials reached the requested overlap. The hub accepted exactly 205 starts and 205 completions across the trials. Each child wrote three fragments. Each attempt stored two text rows with identical concatenated bytes at the hub and in SQLite. The first fragment stayed separate in every trial. The driver allows three rows if a delay separates the later fragments. These measurements include all intervening runner changes. They cannot isolate the cost of gathering.

Each table gives five-trial medians and ranges. Memory is in KiB at the barrier. Hub includes the sampling driver. Tree includes the runner, adapters and children. The CPU counters use the same 10 ms ticks and independent tree total as above. See the [trial records](evidence/overlap3/) and [whole phase measurements](evidence/overlap3/resources.jsonl).

| Children | Runner RSS | Child RSS sum | Hub RSS |
|---:|---:|---:|---:|
| 1 | 20064 (19920–20100) | 10992 (10972–10996) | 23252 (23216–23276) |
| 10 | 20508 (20440–22448) | 109968 (109964–110000) | 23172 (22840–23336) |
| 30 | 26416 (24484–28276) | 330004 (329908–330024) | 24036 (22840–24176) |

| Children | Runner PSS | Child PSS sum | Hub PSS |
|---:|---:|---:|---:|
| 1 | 11948 (11870–12011) | 5272 (5269–5275) | 13065 (13022–13071) |
| 10 | 12482 (12345–14372) | 48200 (48193–48206) | 12510 (12175–12661) |
| 30 | 18308 (16317–20223) | 139324 (139319–139335) | 13250 (12091–13391) |

| Children | Runner CPU s | Child CPU sum s | Hub CPU s | Tree CPU s |
|---:|---:|---:|---:|---:|
| 1 | 0.010 (0.010–0.010) | 0.010 (0.010–0.010) | 0.010 (0.010–0.011) | 0.035 (0.035–0.037) |
| 10 | 0.060 (0.050–0.060) | 0.190 (0.170–0.200) | 0.041 (0.037–0.053) | 0.261 (0.255–0.271) |
| 30 | 0.180 (0.170–0.180) | 0.620 (0.610–0.650) | 0.119 (0.117–0.122) | 0.822 (0.812–0.849) |

| Children | Ready ms | Sampling ms | Wall s | Tree mean cores |
|---:|---:|---:|---:|---:|
| 1 | 51.368 (51.258–71.674) | 1.425 (1.405–1.497) | 0.475 (0.472–0.495) | 0.074 (0.073–0.077) |
| 10 | 136.539 (116.119–432.213) | 3.849 (3.620–6.055) | 0.611 (0.594–0.913) | 0.429 (0.292–0.444) |
| 30 | 315.830 (306.015–325.215) | 9.527 (9.335–10.019) | 0.902 (0.884–1.482) | 0.918 (0.569–0.928) |

## Joining the first read

[Run 52360217377](https://github.com/ticoteam/runner-blood/actions/runs/52360217377/job/161949957016) at 97ec916 ran on an AMD EPYC 7763 with a 5,831,640-byte optimized binary. Both CPU model and source changed. The [15 observations](evidence/overlap4/) include 205 concurrent or single-child attempts across the three loads. Each delivered its three original fragments in one text row. The driver also accepts complete fragments in separate rows across read boundaries. Starts, successful completions and durable text matched exactly. Units and sampling are unchanged from the preceding tables.

| Children | Runner RSS | Child RSS sum | Hub RSS |
|---:|---:|---:|---:|
| 1 | 20036 (19984–20132) | 10928 (10916–10932) | 23228 (23192–23260) |
| 10 | 20476 (20364–20508) | 109324 (109252–109384) | 23176 (22760–23304) |
| 30 | 30352 (26448–30568) | 327956 (327904–328112) | 23948 (22880–24124) |

| Children | Runner PSS | Child PSS sum | Hub PSS |
|---:|---:|---:|---:|
| 1 | 12005 (11983–12023) | 5272 (5269–5272) | 13040 (12993–13069) |
| 10 | 12384 (12338–12408) | 48185 (48179–48192) | 12551 (12147–12679) |
| 30 | 22277 (18387–22447) | 139297 (139272–139327) | 13134 (12058–13316) |

| Children | Runner CPU s | Child CPU sum s | Hub CPU s | Tree CPU s |
|---:|---:|---:|---:|---:|
| 1 | 0.010 (0.010–0.020) | 0.010 (0.010–0.010) | 0.011 (0.011–0.012) | 0.043 (0.041–0.048) |
| 10 | 0.070 (0.070–0.080) | 0.260 (0.260–0.270) | 0.050 (0.050–0.051) | 0.354 (0.347–0.363) |
| 30 | 0.220 (0.210–0.230) | 0.860 (0.860–0.870) | 0.159 (0.158–0.161) | 1.104 (1.099–1.114) |

| Children | Ready ms | Sampling ms | Wall s | Tree mean cores |
|---:|---:|---:|---:|---:|
| 1 | 56.583 (56.399–61.448) | 1.437 (1.362–1.491) | 0.483 (0.478–0.490) | 0.089 (0.086–0.097) |
| 10 | 145.752 (144.586–151.017) | 4.124 (4.045–4.226) | 0.633 (0.628–0.638) | 0.563 (0.549–0.569) |
| 30 | 384.280 (373.712–398.804) | 10.944 (10.470–11.242) | 0.971 (0.962–1.007) | 1.139 (1.105–1.145) |

## Managed Pi under upload pressure

[5506568](https://github.com/ticoteam/runner-blood/actions/runs/52375127293) passed 30 actual elapsed trials. Each Ubuntu x64 job built a 5,973,120-byte optimized runner. For a given concurrency level the same worker ran five pairs, alternating which arm ran first. The [driver](../tests/managed_pressure.py) released all fake Pi children at a common monotonic deadline. Each wrote 200 numbered fragments at 10 ms intervals and a tool start and end after fragment 100. The delayed arm held each upload response for 250 ms and returned one 503 per attempt after storing the first text batch. Every turn started and completed exactly once. Retried sequences matched. The SQLite and hub rows, tool boundaries, completion and final acknowledgement agreed.

Values are medians of five trial medians, except the last column which is the maximum across all observations. Uploads include retries. Timings start just before the peer constructs and emits the frame. SQLite times end at first visibility to a read-only observer. They bound commit latency from above. Hub times end on handler entry after JSON decoding and before the response delay.

| Turns | Hub | Uploads per turn | First text at hub ms | Tool visible in SQLite ms | Tool at hub ms | Slowest tool at hub ms |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | Normal | 37 | 2.27 | 5.20 | 3.37 | 412.54 |
| 1 | Delayed | 5 | 33.47 | 11.97 | 541.91 | 677.44 |
| 10 | Normal | 6 | 8.51 | 9.08 | 14.71 | 19.53 |
| 10 | Delayed | 5 | 16.95 | 8.01 | 528.41 | 544.24 |
| 30 | Normal | 4 | 25.96 | 78.07 | 88.04 | 131.32 |
| 30 | Delayed | 5 | 24.26 | 24.44 | 558.00 | 2186.68 |

[Trial data](evidence/managed-pressure.csv) include the observer gap, launch barrier RSS, CPU by role and worst observed frame emission time. The observer waits 4 ms between queries but once went 263 ms between observations. Polling can see an event after the hub sees it. The longest delayed trial lasted 7.98 seconds. These observations do not isolate network delay from scheduling or interpreter cost. Timings have no pass threshold.

This is a separate stress test. The frozen 2,000-delta HTTP workload generates ready rows on the upload loop. It excludes provider admission, child scheduling, parsing, gathering and pipe backpressure. A stalled emitter can append several due rows in one transaction and a scheduled input barrier can force a batch end. Scheduled-to-ingress delay includes stalls that emission-to-ingress latency misses. Use the frozen series for pacing comparisons and this series for managed behavior.

## Managed 2,000-delta schedule

[Five optimized trials per load](https://github.com/ticoteam/runner-blood/actions/runs/52379297334) passed at a03f8fb on separate Ubuntu x64 workers for 1, 10 and 30 turns. The [driver](../tests/managed_schedule.py) checks exact concatenated bytes between tool boundaries, every stored and accepted row, usage, acknowledgement and completion. It starts fake Pi processes through normal claims. Each emits the pinned text at 10 ms intervals with two extra 10 ms steps for each of four tools. The start times are staggered by 7 ms. A common writer sleeps 3 ms plus 15 µs per row for events and 1.5 ms for polls. The 5,984,528-byte runner uses its regular input and upload paths.

| Turns | Uploads per turn | First text p95 ms | Tools and final p95 ms | Deltas/s | Ready ms | Runner high water KiB | CPU seconds runner / children / driver |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 360 | 2.11 | 5.88 | 99.54 | 56.76 | 20,436 | 0.29 / 0.05 / 0.26 |
| 10 | 46.8 | 2.84 | 3.04 | 992.25 | 130.95 | 23,492 | 0.89 / 1.11 / 0.46 |
| 30 | 26.57 | 3.59 | 5.24 | 2,955.92 | 461.33 | 30,960 | 2.65 / 3.16 / 0.90 |

Each entry is a median of five per-trial statistics. [Trial measurements](evidence/managed-schedule.csv) include the nearest-rank percentiles from scheduled and actual peer emission times to parsed hub ingress before the write lock. A one-turn first-text percentile has a single observation. Throughput counts input deltas from the barrier to the last event arrival, including stagger and tool time. Ready time includes process startup. RSS uses Linux VmHWM at settlement, excluding children. CPU includes waited children separately, with the hub and measurement driver sharing one process.

Pi issues its initial status before the barrier and generates its own message, token and settlement events. Eight tool rows and the final message supply the timed control subset per turn. The closing status has no independent peer timestamp. These protocol differences and gathering prevent direct substitution for the isolated pacing series. The [first trial at 771a5a1](https://github.com/ticoteam/runner-blood/actions/runs/52378617363/job/162013038579) had a 340.085 ms p95 at 30 turns. The first tool pair stalled across all streams. The five later values were 4.734–6.772 ms. The reason for the initial stall is unknown.

## Cleanup during streaming

[An optimized run at 44fcdfb](https://github.com/ticoteam/runner-blood/actions/runs/52377800267/job/162010222849) released four Pi streams on a heartbeat that named zero, one or seven parked Codex groups to retire. Each group had a leader and a child holding independent locks. A surviving group had to serve its next turn warm. The [test](../tests/cleanup_overlap.py) checks output, acknowledgements, group membership and shutdown.

| Groups retired | All target locks observed free ms | Next heartbeat ms | Warm claim ms | Maximum first text ms |
| ---: | ---: | ---: | ---: | ---: |
| 0 | n/a | n/a | 0.64 | 2.48 |
| 1 | 2.31 | 4.37 | 1.12 | 4.54 |
| 7 | 4.75 | 7.97 | 4.26 | 8.25 |

One trial per load. The lock and scheduler timings begin at the hub's release of the barrier, before sending the heartbeat reply. Lock sampling gaps reached 2.32 ms. First text uses peer pre-write to hub ingress. The test leaves the real synchronous group stop in place and cannot bound a blocked kernel wait.

These figures predate [asynchronous stops](providers.md#stopping-a-provider-without-holding-the-scheduler). Two latency changes are also unmeasured. A wait now ends on provider pipes, hub transfers and the hub's event stream instead of a fixed 2 ms. Output of one turn is read, stored and sent without a pass over the others, and timers keep the 2 ms pace. An upload receipt no longer forces its own disk flush. Event and completion commits still do.

## When the first tool reply is lost

[The independent reproduction at 6b41762](https://github.com/ticoteam/runner-blood/actions/runs/52379966127) follows the common pilot's [Pi cadence](https://github.com/ticoteam/runner-rust/blob/5f61bc1906bbb46967780ec11ff6326085565d52/common-pi/pi.py). All turns start together and emit 2,000 deltas each, 10 ms apart. Each peer writes four tool pairs, immediately before deltas 400, 800, 1200 and 1600. The synthetic hub stores the first batch containing a tool on each attempt and shuts down its reply direction without an HTTP response. It adds no service delay. [The test](../tests/tool_retry.py) checks byte-identical requests and keys, all intervening text, exact tool positions, local and hub rows, completion and acknowledgement.

| Turns | First pair | Same request | Start p95 ms | End p95 ms | All tools p95 ms | Later pairs p95 ms | Retry p95 ms |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | Immediate | 1/1 | 2.44 | 2.38 | 2.44 | 1.75 | 1004.91 |
| 1 | Gated | 0/1 | 1.92 | 1008.45 | 1008.45 | 2.18 | 1006.04 |
| 10 | Immediate | 10/10 | 16.59 | 16.55 | 15.65 | 11.79 | 1055.23 |
| 10 | Gated | 0/10 | 25.56 | 1025.20 | 1024.43 | 26.35 | 1016.34 |
| 30 | Immediate | 30/30 | 33.37 | 33.34 | 32.00 | 25.14 | 1015.44 |
| 30 | Gated | 0/30 | 28.82 | 1028.96 | 1023.93 | 24.82 | 1014.05 |

One round per row. Start and end measure the first pair. Tool latency starts before each peer write and ends at the first parsed receipt. Retry latency spans the first parsed receipt of a dropped request to its duplicate. With two immediate writes the hub had already stored both rows at disconnect in all 41 cases. These groupings are observations, not a scheduling guarantee or a reconstruction of the original pilot. In the gated case the peer waits for the connection shutdown before emitting the first tool end. That later event waits behind the identical retry of the unacknowledged prefix. The default one-second retry rule and event order remain unchanged.

The lost-reply measurement begins before the write, so pipe blocking is included. The gate observes the hub's socket shutdown. The runner may detect it later. The 995 ms test threshold is a lower bound on the interval between receipts. At one and ten turns, p95 for each first-pair phase and the retry interval equals that phase's maximum. The cleanup probes measure when the locks were free, without proving kernel reap order or uninterrupted ownership between samples. Releasing a common barrier does not guarantee that every peer writes before teardown finishes.
