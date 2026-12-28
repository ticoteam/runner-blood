# C4 development checkpoint on December 28, 2026

**Five of five pairs passed.** [Run 52326356302](https://github.com/ticoteam/runner-blood/actions/runs/52326356302)
measured the runner and tests at [c0b7630](https://github.com/ticoteam/runner-blood/commit/c0b76300d2fae10f223e3b88831762f2908ddd67),
which passed [full Ubuntu verification](https://github.com/ticoteam/runner-blood/actions/runs/52323746720).
The [measurement revision](https://github.com/ticoteam/runner-blood/commit/052a27ce0f7b6c15e0f411dce7ee7c01ffbefc0d)
is 052a27c. This series stands apart from [A and B3](paired.md).
Later feature work has separate checks. This is an iteration measurement.

The optimized build took **24.776 s cold and 1.299 s restored** at the
median. After the single edit it took **1.852 and 1.825 s** respectively.
The unchanged build benefits substantially from cache reuse. For this
particular edit the two distributions overlap. In a restored leg the 32
external test drivers took a median 441.169 s out of 465.045 measured
seconds. Integration and provider process checks together took about
199 seconds, much of it waiting on real clocks and peer processes.

All ten samples passed **201 native tests** without skips or refusals,
the 32 drivers and the pinned EveryState model checks including broken
controls. There were **no failed rounds** or nonzero measured exits.
The public fixture tests read the bare reference as data. The study omitted
the stream job, live services, platform matrix, inventory, startup and
idle benchmarks. The version observations check binary behavior.
CI time here includes neither the centrally managed original runner nor
results from any other implementation.

## Reproduction and interpretation

[The trusted push workflow](https://github.com/ticoteam/runner-blood/blob/052a27c/.github/workflows/study.yml)
ran five independent standard GitHub-hosted Ubuntu 24.04 x64 jobs.
Each had four available CPUs, Blood 0.0.25 e480e909 and Clang 18.1.3.
[The harness](https://github.com/ticoteam/runner-blood/blob/052a27c/ci/measure.py)
used fresh trees and homes on one worker per pair. A cold leg starts with
no Blood cache. The compiler check, debug build and release build run
sequentially and can reuse earlier work in that leg. The harness packed
the populated compiler cache after tests and proofs **before the first
edit**. Each local archive measured 362,086,400 bytes. The cold edited
cache, tree and home moved aside before the restore. Compiler installation,
system dependencies, pinned model inputs, the offline npm cache and
machine filesystem caches persist across legs. Remote cache transfer
was outside the study.

The debug executable (`--dev`) measured 9,259,048 bytes and the optimized
one (`--release`) 4,594,960 bytes on every leg, excluding dynamic libraries.
Both binaries had to print the original development version and then the
changed timing version. The edit replaces one string in main.blood,
regenerates the source digest and checks and rebuilds both variants.

The [raw records](evidence/C4/) give per-worker phase times and GNU time
resources. The phase rows identify both the measurement SHA and the
frozen source. The resources record the measurement SHA. Wall time uses
the monotonic wrapper interval. CPU is user plus system seconds including
waited-for children. Max RSS is the largest single process in KiB.
It cannot estimate simultaneous process memory. Raw data include user and
system time, average cores, block I/O, context switches, faults and exits.
GNU time rounds to hundredths, so a displayed zero can include brief work.

Tables give medians and observed minima and maxima, with identical values
shown once. The two wall-only setup components share one CPU and RSS
measurement in the setup row. Proof dependency fetch includes an initial
model execution. Driver sums exclude native tests and proofs. Leg sums
include the checks, builds, all tests, proofs, version checks and edit work.
Both sums use each worker's own totals and highest RSS before aggregation.
They exclude shared phases and untimed setup and copying.

## Job timing

The commit time was 15:29:40 UTC. Workflow creation was 15:29:43 and
completion was 15:47:07, 1,044 seconds from creation and 1,047 from
commit. The exact push time is unavailable. GitHub reported zero billable
Ubuntu milliseconds. Actual infrastructure and monetary cost are unknown.

| Worker | CPU | RAM KiB | Queue s | Job s | From commit s | Result |
|---|---|---:|---:|---:|---:|---|
| [1](https://github.com/ticoteam/runner-blood/actions/runs/52326356302/job/161833806597) | AMD EPYC 9V74 80-Core Processor | 16367500 | 3 | 1039 | 1046 | success |
| [2](https://github.com/ticoteam/runner-blood/actions/runs/52326356302/job/161833806506) | AMD EPYC 9V74 80-Core Processor | 16367500 | 3 | 988 | 995 | success |
| [3](https://github.com/ticoteam/runner-blood/actions/runs/52326356302/job/161833806088) | AMD EPYC 7763 64-Core Processor | 16367500 | 3 | 1016 | 1023 | success |
| [4](https://github.com/ticoteam/runner-blood/actions/runs/52326356302/job/161833806686) | Intel(R) Xeon(R) 6975P-C | 16078384 | 3 | 996 | 1003 | success |
| [5](https://github.com/ticoteam/runner-blood/actions/runs/52326356302/job/161833806627) | Intel(R) Xeon(R) Platinum 8370C CPU @ 2.80GHz | 16366488 | 3 | 996 | 1003 | success |
| Median (range) | | | 3 | 996 (988–1039) | 1003 (995–1046) | |

### Shared setup and cache

| Phase | Passed / measured | Wall s | CPU s | Max RSS KiB |
|---|---:|---:|---:|---:|
| bootstrap | 5 / 5 | 3.107 (2.715–6.963) | — | — |
| native_dependencies | 5 / 5 | 12.821 (10.039–40.476) | — | — |
| setup | 5 / 5 | 15.953 (12.800–44.433) | 13.66 (11.18–14.65) | 198880 (198860–199188) |
| model_fetch | 5 / 5 | 0.244 (0.137–1.421) | 0.08 (0.06–0.09) | 23268 (23140–23508) |
| reference_init | 5 / 5 | 0.004 (0.003–0.005) | 0.00 | 4592 (4412–4800) |
| reference_fetch | 5 / 5 | 4.499 (0.701–5.444) | 0.92 (0.67–1.00) | 17348 (16972–17588) |
| proof_dependency | 5 / 5 | 5.199 (3.254–6.587) | 1.69 (1.28–1.81) | 153672 (146868–157876) |
| cache_pack | 5 / 5 | 0.271 (0.153–0.345) | 0.26 (0.14–0.34) | 3148 (2896–3260) |
| cache_restore | 5 / 5 | 0.313 (0.169–0.414) | 0.30 (0.16–0.40) | 2892 (2764–2992) |

### Cold

| Phase | Passed / measured | Wall s | CPU s | Max RSS KiB |
|---|---:|---:|---:|---:|
| check | 5 / 5 | 1.970 (1.711–2.095) | 5.69 (4.39–5.79) | 540540 (537676–544468) |
| debug | 5 / 5 | 9.685 (7.657–12.642) | 25.24 (18.30–25.91) | 666260 (660544–685568) |
| release | 5 / 5 | 24.776 (17.766–27.354) | 95.05 (68.18–104.31) | 583400 (581864–611764) |
| original_debug | 5 / 5 | 0.006 (0.005–0.007) | 0.00 | 11144 (10896–11272) |
| original_release | 5 / 5 | 0.005 (0.004–0.006) | 0.00 | 10136 (9800–10272) |
| noop (`blood check`) | 5 / 5 | 0.010 (0.007–0.013) | 0.00 | 26568 (26384–27092) |
| unit | 5 / 5 | 5.657 (3.935–6.252) | 11.60 (8.28–12.42) | 356548 (352056–358512) |
| storage | 5 / 5 | 2.676 (2.613–3.023) | 0.19 (0.15–0.24) | 26024 (25988–26072) |
| lifecycle | 5 / 5 | 11.018 (10.943–11.217) | 0.94 (0.79–1.09) | 28180 (28096–28328) |
| worktrees | 5 / 5 | 9.033 (7.542–10.139) | 4.59 (3.44–6.03) | 33040 (32920–33184) |
| providers/replay | 5 / 5 | 0.307 (0.237–0.391) | 0.29 (0.22–0.38) | 16180 (15864–16248) |
| providers/process | 5 / 5 | 94.502 (90.687–96.236) | 9.98 (8.37–11.51) | 27864 (27656–27932) |
| integration | 5 / 5 | 105.490 (104.719–105.880) | 2.31 (1.96–2.49) | 27696 (27536–27804) |
| catalog | 5 / 5 | 0.479 (0.387–0.620) | 0.46 (0.34–0.59) | 16728 (16584–16780) |
| commands | 5 / 5 | 0.860 (0.682–1.080) | 0.80 (0.61–1.02) | 26960 (26928–27316) |
| jobs | 5 / 5 | 25.433 (25.297–25.616) | 1.40 (1.22–1.65) | 26768 (26648–26924) |
| maintenance | 5 / 5 | 6.185 (5.887–6.388) | 0.86 (0.66–1.13) | 30188 (30104–30380) |
| services | 5 / 5 | 0.162 (0.125–0.200) | 0.15 (0.11–0.19) | 15724 (15428–15800) |
| providers/fallback | 5 / 5 | 4.101 (4.003–4.199) | 0.43 (0.37–0.50) | 22528 (22416–22768) |
| isolation | 5 / 5 | 0.217 (0.167–0.279) | 0.21 (0.16–0.27) | 15472 (15376–15548) |
| accounts | 5 / 5 | 0.274 (0.208–0.357) | 0.25 (0.20–0.33) | 15668 (15496–15728) |
| admission | 5 / 5 | 41.185 (40.762–41.439) | 2.51 (2.18–2.83) | 29596 (29400–29704) |
| bridge | 5 / 5 | 16.920 (16.696–17.092) | 1.32 (1.16–1.62) | 25684 (25512–25808) |
| providers/voice | 5 / 5 | 11.970 (11.904–11.982) | 0.52 (0.45–0.59) | 24272 (24128–24444) |
| providers/skills | 5 / 5 | 1.218 (1.131–1.266) | 0.23 (0.19–0.27) | 22404 (22252–22508) |
| providers/context | 5 / 5 | 0.402 (0.330–0.531) | 0.38 (0.29–0.50) | 15180 (14924–15260) |
| closed_wal | 5 / 5 | 0.605 (0.564–0.627) | 0.11 (0.08–0.13) | 22064 (21980–22172) |
| trust | 5 / 5 | 1.238 (1.195–1.270) | 0.22 (0.18–0.24) | 23532 (23388–23940) |
| channel | 5 / 5 | 9.243 (9.125–9.538) | 0.52 (0.46–0.59) | 22516 (22340–22560) |
| providers/pinned | 5 / 5 | 0.201 (0.156–0.249) | 0.18 (0.15–0.23) | 15604 (15420–15628) |
| wire_contract | 5 / 5 | 35.264 (34.498–35.423) | 0.92 (0.81–1.03) | 31036 (30908–31180) |
| capability_offers | 5 / 5 | 0.664 (0.614–0.719) | 0.26 (0.21–0.32) | 24452 (24248–24624) |
| browser | 5 / 5 | 8.498 (8.465–8.530) | 0.26 (0.24–0.30) | 23160 (23032–23344) |
| jobs_reminders | 5 / 5 | 16.624 (16.486–16.650) | 0.62 (0.55–0.75) | 24152 (24112–24360) |
| account_offers | 5 / 5 | 12.801 (12.718–12.858) | 0.40 (0.36–0.46) | 22472 (22444–22596) |
| providers/acp_connect | 5 / 5 | 10.718 (10.664–10.948) | 0.55 (0.48–0.61) | 21932 (21896–22016) |
| account_fence | 5 / 5 | 4.685 (4.578–5.042) | 0.50 (0.42–0.58) | 21888 (21840–22092) |
| screen_poll | 5 / 5 | 4.570 (4.534–4.626) | 0.15 (0.13–0.16) | 21920 (21760–22156) |
| mcp_launch | 5 / 5 | 2.820 (2.661–2.863) | 0.44 (0.35–0.50) | 22212 (22168–22344) |
| proof | 5 / 5 | 14.487 (9.959–16.284) | 20.87 (14.99–23.44) | 131704 (129236–132284) |
| edit_stamp | 5 / 5 | 0.034 (0.028–0.041) | 0.02 (0.02–0.03) | 15916 (15832–15980) |
| edit_check | 5 / 5 | 0.134 (0.110–0.175) | 0.12 (0.09–0.16) | 116708 (116296–117068) |
| edit_debug | 5 / 5 | 1.452 (1.190–1.658) | 2.15 (1.75–2.41) | 430748 (427964–431600) |
| edit_release | 5 / 5 | 1.852 (1.446–2.010) | 2.84 (2.22–3.11) | 492036 (489800–492772) |
| edit_observed_debug | 5 / 5 | 0.006 (0.005–0.007) | 0.00 | 11148 (10840–11404) |
| edit_observed_release | 5 / 5 | 0.005 (0.004–0.006) | 0.00 | 10016 (9876–10032) |
| driver sum | 5 / 5 | 441.385 (431.443–443.870) | 32.39 (27.92–39.13) | 33040 (32920–33184) |
| leg sum | 5 / 5 | 497.494 (481.991–511.102) | 198.90 (146.14–213.56) | 666260 (660544–685568) |

### Restored

| Phase | Passed / measured | Wall s | CPU s | Max RSS KiB |
|---|---:|---:|---:|---:|
| check | 5 / 5 | 1.975 (1.538–2.092) | 5.71 (4.37–5.78) | 542348 (529712–543644) |
| debug | 5 / 5 | 4.278 (3.359–4.539) | 11.59 (8.91–11.85) | 667584 (658520–702488) |
| release | 5 / 5 | 1.299 (1.027–1.475) | 3.07 (2.36–3.38) | 430216 (429700–430636) |
| original_debug | 5 / 5 | 0.006 (0.005–0.007) | 0.00 | 11232 (11044–11364) |
| original_release | 5 / 5 | 0.005 (0.004–0.006) | 0.00 | 9996 (9796–10336) |
| noop (`blood check`) | 5 / 5 | 0.010 (0.007–0.013) | 0.00 | 26772 (26600–26840) |
| unit | 5 / 5 | 1.842 (1.501–2.121) | 4.03 (3.15–4.51) | 356804 (353456–361860) |
| storage | 5 / 5 | 2.639 (2.608–2.670) | 0.19 (0.14–0.24) | 26084 (25940–26132) |
| lifecycle | 5 / 5 | 11.005 (10.935–11.102) | 0.93 (0.78–1.09) | 28196 (28140–28212) |
| worktrees | 5 / 5 | 9.939 (7.542–10.704) | 4.58 (3.46–6.06) | 33052 (32980–33140) |
| providers/replay | 5 / 5 | 0.296 (0.233–0.392) | 0.29 (0.22–0.38) | 16144 (16100–16256) |
| providers/process | 5 / 5 | 93.848 (91.065–94.752) | 10.03 (8.21–11.51) | 27772 (27756–27916) |
| integration | 5 / 5 | 105.270 (104.555–105.970) | 2.21 (1.96–2.50) | 27592 (27444–27764) |
| catalog | 5 / 5 | 0.467 (0.355–0.596) | 0.45 (0.34–0.58) | 16704 (16544–16720) |
| commands | 5 / 5 | 0.857 (0.656–1.095) | 0.77 (0.59–1.03) | 26984 (26796–27084) |
| jobs | 5 / 5 | 25.427 (25.247–25.611) | 1.40 (1.13–1.65) | 26872 (26672–27052) |
| maintenance | 5 / 5 | 6.294 (5.865–6.434) | 0.86 (0.64–1.13) | 30192 (30128–30380) |
| services | 5 / 5 | 0.154 (0.122–0.197) | 0.14 (0.11–0.18) | 15664 (15568–15804) |
| providers/fallback | 5 / 5 | 4.145 (3.994–4.197) | 0.42 (0.35–0.50) | 22660 (22516–23024) |
| isolation | 5 / 5 | 0.219 (0.164–0.279) | 0.20 (0.15–0.27) | 15460 (15444–15520) |
| accounts | 5 / 5 | 0.281 (0.204–0.354) | 0.26 (0.19–0.33) | 15628 (15416–15736) |
| admission | 5 / 5 | 41.222 (40.693–41.292) | 2.47 (2.06–2.83) | 29708 (29456–29796) |
| bridge | 5 / 5 | 17.040 (16.625–17.111) | 1.33 (1.09–1.63) | 25544 (25504–25760) |
| providers/voice | 5 / 5 | 11.951 (11.950–11.964) | 0.53 (0.46–0.59) | 24192 (24120–24280) |
| providers/skills | 5 / 5 | 1.209 (1.123–1.233) | 0.24 (0.18–0.27) | 22352 (22276–22440) |
| providers/context | 5 / 5 | 0.406 (0.308–0.527) | 0.39 (0.28–0.50) | 15088 (14892–15220) |
| closed_wal | 5 / 5 | 0.593 (0.562–0.621) | 0.11 (0.08–0.12) | 22016 (21968–22192) |
| trust | 5 / 5 | 1.231 (1.178–1.314) | 0.21 (0.17–0.24) | 23620 (23436–23980) |
| channel | 5 / 5 | 9.231 (9.140–9.485) | 0.51 (0.45–0.59) | 22444 (22364–22508) |
| providers/pinned | 5 / 5 | 0.202 (0.156–0.246) | 0.18 (0.14–0.23) | 15592 (15504–15628) |
| wire_contract | 5 / 5 | 35.225 (34.562–35.465) | 0.89 (0.81–1.02) | 31044 (30932–31208) |
| capability_offers | 5 / 5 | 0.666 (0.610–0.715) | 0.25 (0.20–0.31) | 24656 (24316–24736) |
| browser | 5 / 5 | 8.497 (8.456–8.556) | 0.26 (0.22–0.30) | 23108 (23024–23172) |
| jobs_reminders | 5 / 5 | 16.599 (16.484–16.678) | 0.62 (0.55–0.75) | 24252 (24092–24492) |
| account_offers | 5 / 5 | 12.805 (12.735–12.867) | 0.41 (0.37–0.46) | 22472 (22428–22660) |
| providers/acp_connect | 5 / 5 | 10.743 (10.663–10.941) | 0.56 (0.47–0.60) | 21940 (21460–22008) |
| account_fence | 5 / 5 | 4.685 (4.586–5.044) | 0.51 (0.42–0.59) | 21864 (21828–21948) |
| screen_poll | 5 / 5 | 4.574 (4.546–4.577) | 0.15 (0.13–0.17) | 22000 (21860–22136) |
| mcp_launch | 5 / 5 | 2.762 (2.670–2.859) | 0.43 (0.35–0.50) | 22232 (22100–22340) |
| proof | 5 / 5 | 14.173 (10.000–16.271) | 20.53 (15.04–23.38) | 131620 (129360–133388) |
| edit_stamp | 5 / 5 | 0.034 (0.028–0.040) | 0.02 (0.02–0.03) | 15900 (15748–15976) |
| edit_check | 5 / 5 | 0.137 (0.111–0.174) | 0.13 (0.10–0.16) | 116304 (116044–117000) |
| edit_debug | 5 / 5 | 1.444 (1.210–1.694) | 2.13 (1.78–2.45) | 430904 (427156–431948) |
| edit_release | 5 / 5 | 1.825 (1.448–1.998) | 2.79 (2.22–3.10) | 490356 (489580–492228) |
| edit_observed_debug | 5 / 5 | 0.006 (0.005–0.007) | 0.00 | 10948 (10856–11376) |
| edit_observed_release | 5 / 5 | 0.005 (0.004–0.006) | 0.00 | 10000 (9748–10088) |
| driver sum | 5 / 5 | 441.169 (430.637–444.668) | 32.31 (27.02–39.15) | 33052 (32980–33140) |
| leg sum | 5 / 5 | 465.045 (450.883–474.059) | 82.33 (64.97–93.14) | 667584 (658520–702488) |

The separate [serial and grouped trial](grouped.md) uses this frozen source and suite. Its results are excluded from the five-pair figures above.
