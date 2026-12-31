# Configurable event upload retries

Set `"upload_retry_ms": 125` at the top level of the synthetic workspace's
`runner.json` before starting `run`. The value is an integer from 1 through
60,000 milliseconds. Missing, zero, out-of-range and noninteger values,
including strings, keep the **1,000 ms** default. The upper bound limits
accidental stalls and validation precedes conversion to microseconds.

The scheduler reads this once per run and sets the delay on each new turn's
queue. A failed submission, retryable response or invalid acknowledgement
starts a fresh wait for that turn. Even urgent events must wait. The retry
starts at the same event and also carries what was written since, up to the
usual 100 events. A valid
acknowledgement clears the deadline. Actual intervals can include additional
transport and scheduler time.

The setting applies to active event queues. The adaptive batching window,
active-stream expiry, immediate batch repairs, completion retries and startup
recovery loop retain their own timing. Restart still replays durable rows
without restoring an in-memory retry deadline.

## Change exercise

Frozen baseline [726408a](https://github.com/ticoteam/runner-blood/commit/726408a623965097a4884fe37eba0183d83b85df).
One fresh agent made the change with no additional agents or human
interventions. The main design question was which one-second intervals
belonged to event retries. Both live failure paths already called
`Queue.failed`. Reusing its saturating deadline calculation kept the change
out of the transport, persistence and unrelated clocks.

| Measurement | Result |
|---|---|
| UTC start | 2026-12-28 12:32:13 |
| Implementation ready for CI (UTC) | 2026-12-28 12:34:09 |
| Active agent wall time before CI | 116 s, including source reading, edits and documentation |
| Through the full second 12:34:09 | 31,028 non-cache input, 4,455 output, 509,103 cache reads, 0 writes. Total 544,586, or 35,483 excluding reads |
| Whole worker thread through 12:34:20.112 | 31,477 non-cache input, 4,736 output, 596,772 cache reads, 0 writes. Total 632,985, or 36,213 excluding reads |
| Cost | Unknown |
| First build and regression | [ba58562, run 52296157937](https://github.com/ticoteam/runner-blood/actions/runs/52296157937). Compilation and retry checks passed. A TLS negative fixture failed separately. |
| Default interval | 1,006.296 ms |
| Configured 125 ms | 192.525 ms after 503, 130.441 ms after invalid acknowledgement |

The comparison coordinator reconstructed the usage totals. Use the whole
thread for comparisons. The 116 seconds measure implementation through
handoff, excluding review, waiting for CI and later integration work.
The parent of the retry change is `f873723`, which has the same runner
source as the frozen revision plus test harness corrections. The first
hosted run had no other source changes. Each elapsed check observed every
delta and identical keys for retries. These three observations do not
estimate a latency distribution.

## Reproduce

Use the existing [Blood verification workflow](../.github/workflows/verify.yml)
on a trusted branch push to GitHub-hosted Ubuntu 24.04 x64. No installation,
live account or public endpoint is needed for the tests.

* `blood test` covers the configuration bounds and fallback, the exact default
  deadline, repeated custom waits, urgent arrivals, partial acknowledgement,
  normal pacing, idle expiry and saturation near the clock limit.
* The loopback step runs `python3 tests/integration.py "$RUNNER_TEMP/runner"`.
  The fake hub records a prefix and returns 503. In the 125 ms case it also
  returns an invalid acknowledgement on the first retry. The test prints
  monotonic intervals between HTTP arrivals in milliseconds. It accepts
  [1000, 4000) for the default and [125, 950) for each custom wait, allowing
  scheduling overhead while distinguishing an ignored override. It checks
  that retries start at the first event, unchanged rows, all 1,200 ordered deltas and completion.
  Heavy worker contention can breach the elapsed-time upper limits.
