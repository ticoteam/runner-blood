# Elapsed HTTP workload

[Hosted run 52291254185](https://github.com/ticoteam/runner-blood/actions/runs/52291254185)
on Ubuntu 24.04 x64, Blood v0.0.25 release build at `60377c8`, 2,835,792 bytes
excluding shared libraries. All 30 independent rounds passed exact schedule,
SQLite and hub equality. Each row uses five rounds and shows the median and
the full range. Percentiles are nearest-rank within a round. [Raw results](evidence/http/)
include per-turn counts, batch histograms and first and control samples.

| Turns | Policy | Uploads/turn | First p95 ms emitted | First p95 ms committed | Control p95 ms emitted | Control p95 ms committed | Events/s |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | adaptive | 380.00 (333.00–381.00) | 1.250 (1.090–1.269) | 0.864 (0.814–0.952) | 6.135 (1.685–13.239) | 1.527 (1.007–4.932) | 100.1 (100.1–100.1) |
| 1 | fixed | 380.00 (380.00–380.00) | 45.769 (45.540–46.152) | 45.596 (45.316–45.920) | 39.776 (39.150–42.448) | 39.712 (39.067–42.377) | 99.9 (99.9–99.9) |
| 10 | adaptive | 50.60 (45.70–51.90) | 1.462 (1.244–6.898) | 1.163 (1.002–6.627) | 5.855 (3.846–1411.290) | 5.735 (3.593–1354.280) | 998.1 (998.1–998.1) |
| 10 | fixed | 378.10 (377.20–378.20) | 48.883 (47.954–49.175) | 48.644 (47.789–48.970) | 52.136 (48.716–54.273) | 52.050 (48.620–54.163) | 995.7 (995.6–997.1) |
| 30 | adaptive | 43.97 (43.93–44.00) | 7.453 (6.801–34.498) | 7.059 (6.515–34.213) | 29.173 (28.176–30.689) | 29.076 (28.076–30.598) | 2973.5 (2973.5–2973.6) |
| 30 | fixed | 195.33 (178.67–195.57) | 103.394 (80.368–121.440) | 102.926 (80.038–120.774) | 107.555 (99.199–120.634) | 107.392 (99.002–117.733) | 2966.8 (2962.6–2967.5) |

| Turns | Policy | Runner wall s | Runner CPU s | Runner mean cores | Runner peak KiB | Hub CPU s | Hub mean cores | Hub peak KiB |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 1 | adaptive | 20.11 (20.10–21.05) | 0.44 (0.41–0.51) | 0.022 (0.019–0.025) | 14832 (14732–15144) | 0.270 (0.254–0.306) | 0.013 (0.012–0.015) | 27624 (27512–27752) |
| 1 | fixed | 20.14 (20.14–20.14) | 0.33 (0.32–0.34) | 0.016 (0.016–0.017) | 14728 (14540–14852) | 0.242 (0.240–0.246) | 0.012 (0.012–0.012) | 27564 (27428–27648) |
| 10 | adaptive | 20.17 (20.17–20.19) | 0.94 (0.85–0.95) | 0.047 (0.042–0.047) | 17324 (17056–17664) | 0.292 (0.269–0.295) | 0.014 (0.013–0.015) | 40988 (40852–41476) |
| 10 | fixed | 20.22 (20.19–20.22) | 1.85 (1.82–1.87) | 0.091 (0.090–0.092) | 17004 (16804–17144) | 1.598 (1.572–1.612) | 0.079 (0.077–0.079) | 42044 (41968–42236) |
| 30 | adaptive | 20.33 (20.33–20.33) | 3.85 (3.77–3.87) | 0.189 (0.185–0.190) | 18436 (18236–18576) | 1.386 (1.357–1.417) | 0.067 (0.066–0.069) | 63800 (63336–64240) |
| 30 | fixed | 20.38 (20.38–20.42) | 4.49 (4.15–4.65) | 0.220 (0.203–0.228) | 19192 (18752–19532) | 3.643 (3.424–3.645) | 0.176 (0.165–0.176) | 65396 (64728–65852) |

The runner process includes native SQLite, libcurl and the C adapter. GNU time
records user and system CPU, I/O blocks, faults, context switches and peak
RSS of a single process. Each fresh Python hub process also drives the test
and checks the database. Its CPU and I/O use the difference between two
RUSAGE_SELF samples, including setup, threads and validation. Its peak includes
interpreter startup. The separate peaks can occur at different times. The
orchestrating parent and GNU time wrapper are outside these process figures.

## Reproduction and boundaries

Use the trusted hosted HTTP workflow on the project branch. It runs
`tests/http_benchmark.py` with one policy and load per worker. The Blood source
in `src/http_benchmark.blood` replaces the provider and claim loop. It calls
the same durable append, upload, acknowledgement and queue implementation as
the development runner. A single loop batches currently due rows for each turn.
Its monotonic sample before forming that batch defines emission, so scheduling
lag before this sample is excluded. Commit is sampled on return from SQLite.
The receiver records arrival after decoding the request and before taking the
shared lock. Python uses HTTP/1.0 and a thread per connection. Timing and HTTP
overheads differ from the upstream runtime.

Turns start 7 ms apart, with 2,000 deltas at 10 ms intervals, tool pairs before
400, 800, 1200 and 1600 and 2,012 events total. Sequence 1, deltas and tokens
are excluded from controls. Each turn contributes one first text and ten
control samples. The lock costs 3 ms plus 15 µs per event for uploads and
1.5 ms for input polls. Polls wait for a durable outbox barrier and recur one
second after the preceding reply. The fixed 50 ms policy is benchmark-only.
[Modeled transport results](measurements.md) use different arrival semantics.
The original Rust baseline is measured separately by the comparison lead.
