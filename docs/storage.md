# Durable delivery and pacing

The [state schema](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/state.rs) and [synthetic workload](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/upload_pace/streamed.rs) are adapted under Apache-2.0. LICENSE and NOTICE retain the attribution.

The reference uses a partial expression index on a constant to enumerate unfinished attempts. [Blood's SQLite package](https://github.com/anomalyco/blood/blob/v0.0.25/pkg/bsqlite/README.md) lists expression indexes among unsupported write schemas. The runner links system SQLite through a small POSIX C binding. It opens regular files owned by this user, applies mode 0600, binds copied text with explicit lengths and copies columns out before advancing a statement. Blood owns the two connections as one linear resource. The writer uses WAL and synchronous FULL. A separate read-only connection reads committed outbox rows. Both use a ten-second busy timeout.

Each connection keeps up to 32 compiled statements, matched on their full text, and replaces the least recently used idle one. Only SELECT, INSERT, UPDATE, DELETE and transaction statements stay. SQLite can apply a PRAGMA while compiling it, so a kept one would do nothing the second time. Closing a statement resets it and clears its bindings. In Blood a statement is a linear value, so it cannot stay open by accident. src/storage/statement_tests.blood covers reuse, failure, PRAGMA, eviction and snapshot release. No timing for this change has been recorded yet.

### Evidence map

| Function or contract | Evidence | Remaining limit |
| --- | --- | --- |
| Existing partial expression index, all 14 tables, legacy size rows, Python interoperability, duplicate claim, credential omission | tests/storage.py | System SQLite version depends on the worker. The reference pins a bundled version. |
| Upgrade without the partial index, native query plan and ordered recovery | tests/storage.py and src/storage/fixture.blood | The fixture checks the plan of the pinned SELECT and separately exercises the Blood listing with explicit row order. |
| Contiguous append, all-or-nothing batch, 100-row prefix, monotone acknowledgements, snapshot and planned drain compatibility | src/storage/storage_tests.blood | Invalid JSON rejects the write. A corrupt stored JSON payload reads as null. |
| Interrupted recovery after lost response, stable sequence range and deduplicated replay, no work after sync | tests/storage.py | This test exits between requests. It does not simulate power loss during fsync. |
| HTTP refusal before storage followed by a lost successful response under adaptive load | tests/storage_retry.py, called by tests/storage.py | One live turn with nine additional streams represented in the load count, as in the pinned regression. |
| Late result survives recovery, historical attempts protected | src/storage/storage_tests.blood | Separate handles exercise a deterministic interleaving. |
| Delete up to three old synced runs outside the 200-row window and reclaim pages on restart | tests/storage.py | Startup vacuum runs above half free pages. Contention under simultaneous writers remains unproved. |
| Primary and side session invalidation, identity-checked forget, machine fence, cursor and digest | src/storage/storage_tests.blood | Provider-specific resume decisions also depend on the host. |
| Input phases, stderr revisions, 20 retained failures per attempt, seven-day cleanup, returning file stamps | tests/storage.py and src/storage/storage_tests.blood | Diagnostic delivery to the hub needs further evidence. |
| Import cursor, per-source phases with optional meeting IDs, pending calls ordered by last check | tests/storage.py and src/storage/imports.blood | The fixture interleaves Python SQL writes with three Blood processes. Live importer APIs and transcript downloads remain outside the experiment. |
| Retry, first visible text, urgent rows, byte and count thresholds, maximum wait, idle expiry, load smoothing | src/pace/queue_tests.blood | Fairness under blocked HTTP or slow disk remains unproved. |
| Workload shape and ordered equality | src/pace/queue_tests.blood and tests/storage_benchmark.py | Timing uses a synthetic shared writer in one process. |

[Hosted verification of 4b0d897](https://github.com/ticoteam/runner-blood/actions/runs/52285681699) passed the SQLite interchange test and the native suite. The loopback hub exercise included SIGKILL after acceptance and restart delivery. These results apply to that revision. See [development record](progress.md) and [inventory](reference.md) for later execution outcomes and unverified extensions.

### Delivery contract

Only committed rows enter a turn's in-memory queue. Sequence numbers start at one and the durable acknowledgement never regresses. An upload takes the oldest rows through the captured upper bound, up to 100 events and a 1,800,000-byte JSON body budget. One oversized event travels alone. Replies that reduce the maximum batch size retry a shorter ordered prefix. The key uses the attempt and inclusive sequence range. If other rows arrive before a restart, the next range can be larger. Deduplication then relies on the hub's per-attempt sequence and content comparison. The queue retains failed rows and retries after [one second by default](retry.md), including when an urgent control follows. Restart recovery bypasses the in-memory pacing clock.

The window is the larger of 50 milliseconds per active turn and four times the smoothed upload latency, bounded to 50–1,000 milliseconds. A turn earns one upload of plain text per window and one more every 1.1 seconds, and saves up at most one, so text after a pause leaves at once. An upload that could not wait starts the window anew without spending what was saved. Text that is still being gathered goes along with an upload that the pace held back. Each sample after the first contributes one quarter of the latency average. First text and controls bypass the window, as do 64 KiB, 100 waiting rows or an oldest row that has waited one second. The fixed 50 millisecond policy exists only inside the benchmark.

### Reproducing the workload

Use an optimized executable on a trusted GitHub-hosted ubuntu-24.04 x64 worker. The driver creates a fresh private directory and database for each sample. It alternates fixed and adaptive order by size and round.

```sh
python3 tests/storage.py "$BINARY"
python3 tests/storage_benchmark.py "$BINARY" --rounds 5 --modes live simulated accelerated
```

Each turn starts seven milliseconds after the preceding one. The schedule emits opening status, 2,000 deltas ten milliseconds apart, a pair of tool events before each of deltas 400, 800, 1,200 and 1,600, then final message, usage and closing status. The synthetic writer holds requests for three milliseconds plus 15 microseconds per event. Input polls cost 1.5 milliseconds. The driver compares all 2,012 sequence numbers, kinds and JSON payloads per turn with the original schedule. It excludes opening status, text deltas and usage from control latency. Samples include first text and ten controls per turn, both since scheduled emission and since the durable append returned.

* Live mode uses the monotonic clock and waits for deadlines. Disk, serialization, binding and acknowledgement overhead affect the measured stream. The single event loop interleaves turns and models input polls and a shared FIFO writer. It does not use independent network handler threads or measure HTTP transfer.
* Simulated mode advances a virtual service clock while performing real SQLite operations. Disk time only contributes to elapsed wall time. Use simulated microseconds for scheduling comparisons.
* Accelerated mode delivers 100-row bursts without deliberate delay. Only throughput, resources and ordering are meaningful in this mode. The emission instant used for latency equals commit time in this mode.

The driver emits one JSON line per round and size, then medians and ranges. Percentiles use nearest rank within each round. The child reports elapsed workload microseconds and wall-clock events per second. The parent records full process duration, CPU time, peak RSS in bytes, executable size and a separate launch-through-exit timing for `--version`. Process CPU and RSS include the SQLite adapter. Dynamic library file sizes, the Python driver, provider launch and a separate HTTP hub are excluded. Startup timing includes process creation and teardown. Driver and runner times must be kept distinct.

### Separate delivery regression

The storage step also runs the pinned AC6 and AC7 scenario in two fresh temporary directories. Only that fixture sets `synthetic.retry_fixture` for `bench-http 1`. It sends 150 deltas at 3 ms intervals, with tool pairs before deltas 50 and 100. The fixed control runs without faults. Under adaptive load the loopback hub refuses the first upload with 503 before storing it, stores the second and closes the connection without replying, then checks the third for an unchanged key and content. Successful acknowledgements must be monotone and end at 158. Both SQLite logs and both hub records must match every expected sequence, kind and payload. This correctness check contributes no samples to the performance study.

### Loopback HTTP study

Run `python3 tests/http_benchmark.py "$BINARY" --turns 30 --policy adaptive --rounds 5` on the hosted Linux worker and repeat with 1 and 10 turns and with `--policy fixed`. Each round has its own interpreter, local threaded HTTP listener, fixture and database. This measurement exercises the real upload and acknowledgement transport. The synthetic source timestamps actual emission and the return from SQLite commit with the OS monotonic clock. The hub timestamps arrivals after decoding and before the common lock. End-of-round checks compare every decoded row to an independent synthetic schedule and verify final acknowledgements.

The loopback study uses Python threads and a shared mutex. Their scheduling can differ from the original asynchronous FIFO lock. The runner replaces real providers and admission with scheduled input. GNU time measures the runner. Driver counters use the separate Python interpreter's own resource use, including setup, HTTP, verification and cleanup. Do not sum the two peak RSS observations as if they were simultaneous. No warmup is discarded.

### Clean-close updater compatibility

[Hosted macOS 15 job 161746128555](https://github.com/ticoteam/runner-blood/actions/runs/52300564250/job/161746128555) observed both WAL sidecars with system SQLite after closing the Blood writer. The pinned read-only updater query with Python SQLite 3.43.2 and 3.55.0 saw one active attempt after a clean close and zero after recovery and successful completion. On a separate checkpoint-only control copy missing both sidecars, 3.43.2 raised OperationalError and 3.55.0 succeeded. No sidecars were removed from any runner database.

The original observation depended on system defaults. Starting at e761000 the macOS binding explicitly requests SQLITE_FCNTL_PERSIST_WAL on the writer and the platform test checks for both sidecars before the first read. Do not treat an isolated copy of the database file as a supported backup or transfer mechanism. [The platform fixture](../tests/closed_wal.py) keeps the external reader limitation visible.

### Renewals during output and settlement

The pinned [lease module](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/lease.rs)
describes a loss of finished results after renewal stalled. Three separate
[settlement tests](../tests/settlement.py) distinguish the paths.

* `final_lease` delays event uploads after output ends. One attempt renews successfully and one loses its lease. From 0f8df7c the hub also explicitly refuses further uploads for the lost attempt. This refusal makes the durable result historical.
* `pending_completion_lease` holds the completion unaccepted after receiving all events. It requires a renewal while a request is open, compares every raw request body and key, accepts once and observes another eleven seconds. Earlier requests time out before acceptance. The stored-response-loss cases remain separate.
* `contended_append_lease` waits for an actual fake CLI child, locks its SQLite database seven seconds after claim, then has that child flush a new delta. At renewal the hub probes the lock with a second writer, checks the running phase and checks that no delta has committed. The test then releases the lock and compares wire, hub and disk rows plus the exact completion.

The [paired control](https://github.com/ticoteam/runner-blood/actions/runs/52308645967)
built the clean `e56ab38` source and changed only its scheduler to the
`d330d8a` version. Both binaries ran the same test on one hosted x64 worker.

| Scheduler | POSTs | Renewal after preceding POST, seconds | Accepted | Result |
| --- | ---: | ---: | ---: | --- |
| Before | 5 | 1.9996 | 1 | Renewal after client timeout required an additional POST |
| After | 4 | 0.9752 | 1 | Renewal during the open request, no additional POST or renewal |

The client clock starts before server ingress. The hub declines requests
older than 1.8 s to avoid accepting a response near the client's 2 s timeout.
The first [control run](https://github.com/ticoteam/runner-blood/actions/runs/52308298544)
used 2 s on both clocks and failed a count assertion on the original scheduler.
Only the second run reached the intended negative assertion. This control
measures correctness separately from paced upload performance.

From `9769b55`, Blood arms one request per live lease in advance and
interprets its response before scheduling the next. A shared native worker
uses monotonic deadlines and the same loopback-only libcurl transport.
Cancellation removes the transfer under the worker lock. The native worker
does not own a database connection or parse protocol payloads. The timer
covers one due renewal while Blood is blocked. Stalls spanning multiple
intervals can still postpone subsequent renewals or processing a stop.
If thread creation fails the scheduler uses its ordinary HTTP polling path.
The frozen process memory measurements precede this worker.

The [single-interval verification](https://github.com/ticoteam/runner-blood/actions/runs/52310531776)
at `72b9d19` observed 3.253 s under lock, renewal at 10.002 s from claim,
delivery 90 ms after unlock, one delta in each of the POST, hub and
SQLite, five equal event rows and one accepted result.

The next revision `0c21067` addresses the multiple-interval gap. It allows
the transport to continue through the previous lease deadline. Only Blood
can extend that deadline after interpreting replies. Each scheduled POST
gets a fresh key. The worker retains replies in order and cancels further
sends on permanent HTTP refusal. A stalled scheduler can still postpone
processing stop messages, and a stall beyond the previously established
deadline cannot rely on indefinite background renewal. The extended test
uses a 20 s SQLite writer timeout on a disposable fixture only. It holds
one transaction across the 10 and 20 second marks and checks both renewals
before releasing the writer. The ordinary 10 s timeout remains covered.

At `0c21067` the [debug job](https://github.com/ticoteam/runner-blood/actions/runs/52311856027)
and [three optimized workers](https://github.com/ticoteam/runner-blood/actions/runs/52311855871)
passed. On optimized Linux x64 the lock lasted 13.252 s. Renewals arrived
10.002 and 20.002 s after claim. The queued delta arrived 4 ms after
unlock, once each in the POST, the hub and the database. Five durable
events matched and one result was accepted. The debug worker observed
99 ms from unlock to delivery. The [process study](overlap.md) includes
a second cohort with this shared worker.

### Input receipts and output after lease loss

In the [managed interruption checks](https://github.com/ticoteam/runner-blood/actions/runs/52324352533/job/161826859962),
the runner persists a Codex follow-up as steered before the fixture sends
SIGINT or lets the drain expire. The child receives one interrupt. An input
reported as read in response to that interrupt becomes accepted and gets
one acknowledgement. A steer that remains unread is saved as carried with
its ID in the completion's undelivered list. The database updates the
remaining steered entries in the same transaction as the completion.
[The expanded suite](https://github.com/ticoteam/runner-blood/actions/runs/52325018478)
also checks death after steering, an early read and a normal turn ending
before a second turn takes the input on the same child.

In [the lease check step](https://github.com/ticoteam/runner-blood/actions/runs/52327719344/job/161838451365)
the hub accepted exact output from two existing synthetic Pi children after
a stale input response and a refused renewal respectively. A third child
received a quarantine stop, with its reason in the event stream. The
unfinished case reached the ten-second read limit before submitting a
failed receipt. That job failed later on an independent Claude replay.
The case controls output availability with fixture files and a short delay.
It does not suspend the operating system or model actual sleep recovery.

A lost lease prevents new inputs, provider writes, automatic overload
retries and host reuse. Event uploads and completion can still be accepted.
The refusal tests distinguish a rejected event batch from a rejected
completion. Earlier revisions stopped at loss and skipped those requests.
Pre-admission loss still ends locally. Provider-specific recovery while
streaming voice, compaction or concurrent interruption needs further checks.

### Session write failure after a successful turn

[Hosted Ubuntu verification at c050091](https://github.com/ticoteam/runner-blood/actions/runs/52336715895/job/161869291228)
passed [both injection cases](../tests/session_save.py). A temporary SQLite
trigger on the sessions table rejects the fake Claude child's confirmed
thread while the attempt is running. In the one-shot case, the final save
restored the thread and the delivered message cursor. In the persistent case
both writes failed. The hub still received the answer, with one diagnostic
and no internal database message. No cursor was advanced for the missing
thread. The hub and SQLite agreed on the result and final sequence. Across
a second runner launch, each case had one process allocation, one prompt,
one start and one completion.

This isolates failure of a session write. The durable event and completion
tables remain writable. A full disk, a lost database connection or corruption
affecting all tables is outside the evidence.

## Managed provider text before upload pacing

The [gather driver](../tests/gather.py) runs a real synthetic Pi process. It writes into the provider pipe and polls the temporary SQLite database through an independent read-only connection. The observation includes polling and host scheduling. It measures visibility after commit. The tool arrival reading ends at the loopback server. The [2,000-delta benchmark](loopback.md) starts with preformed rows and stays separate.

| Revision | First text ms | Lone later text ms | Four writes ms | Text flushed by tool ms | Tool to hub ms |
|---|---:|---:|---:|---:|---:|
| [8cd97b9](https://github.com/ticoteam/runner-blood/actions/runs/52358807964/job/161945113821) | 2.44 (2.37–493.66) | 53.15 (52.72–53.81) | 53.40 (52.77–53.96) | 5.42 (2.39–5.58) | 6.10 (4.61–6.57) |
| [a06bd7d](https://github.com/ticoteam/runner-blood/actions/runs/52359205288/job/161946485171) | 1.26 (1.25–1.95) | 53.09 (50.83–54.72) | 53.00 (52.62–53.37) | 4.61 (2.35–5.19) | 3.38 (1.76–5.46) |

Each cell gives the median and range over six rounds on hosted Ubuntu x64. The runner source was unchanged. The second driver prints individual rounds. The first trial's 493.66 ms maximum remains unexplained. The first output bypasses the timer. Neither the 50 ms wait nor the 2 ms scheduler sleep bounds overall elapsed time. The whole gather step took 8.62 and 5.93 s with 0.55 and 0.52 CPU seconds and maximum single-process RSS of 24,688 and 24,808 KiB respectively, including the driver and peers.

In each run all six sets of four distinct reads yielded one text row. Three UTF-8 boundary trials each yielded lengths 9, 16,384, 16,384, 2, 20,000 and 1 bytes. One oversized source fragment stays intact. The cap applies to joining. The nine Claude voice fragments stayed separate. A tool, settlement and exit each flushed pending text. After SIGKILL with two rows acknowledged and one committed joined row awaiting an acknowledgement, reopening the same database replayed that row under the original key without launching another child. A crash before commit can lose buffered text. These trials cover recovery from committed data only.

[97ec916](https://github.com/ticoteam/runner-blood/actions/runs/52360216954/job/161949955068) also joins adjacent fragments already in the first pipe read. It commits them before returning to the scheduler. All three single-write tests with four frames produced one row in 1.50–1.81 ms, median 1.79 ms. Across six separate first writes the median until an empty pipe was observed was 1.16 ms, and the median until the row was visible was 1.80 ms. All six later groups of four separate writes joined at a median of 53.08 ms. Pipe occupancy is sampled on Linux, so the empty reading includes polling delay. The first batch is bounded by one 65,536-byte read. The implementation can split already queued data spanning multiple reads. The pin drains a channel of parsed events, which can group those differently.
