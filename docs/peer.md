# Interactive provider replay

The hosted `pinned` step in [verify.yml](../.github/workflows/verify.yml) runs [the comparator](../tests/providers/pinned.py) against the ten public replay triples at [Tico c4cf6bd113](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/tests/fixtures/REPLAY.md). Each scenario must pass two checks.

* `provider-replay` takes the complete input and transcript. Python checks the resulting frames, events, input positions, process assignments and Claude echo mode. The extra scheduling comparisons are described in [providers.md](providers.md).
* `provider-pipe` runs a persistent Blood child with ordinary stdin and stdout pipes. Python acts as the fake CLI. It retains the recorded writes and expected events. Blood receives the requested turns and only the provider responses released so far. Both paths use the same Blood host implementations and action dispatch.

## Pipe protocol

Each request and response is one line of JSON. The peer waits for the reply to each step before releasing the next input. The first `start` carries a `spec` object with harness, turns and optional session settings. A successful response sets `ready` to true.

| Direction sent to Blood | Effect |
| --- | --- |
| `spawn` | Begin a turn in a new logical provider process. Increment the process number and reset its close state. |
| `warm` | Begin the next requested Codex turn on the current open pipe. |
| `in` | Deliver a provider JSON frame or a raw line. |
| `exit` | Deliver a process exit code and optional stderr. |
| `end` | Verify that all turns and actions finished. Return turn event arrays, late events and the echo matching mode, then exit. |

Step responses include the process number, current turn activity, controls and generated provider writes as JSON strings. The peer queues those writes in order. A recorded `out` consumes one queued write. A read with an empty queue fails unless it starts another requested warm turn. Generated writes can arrive early. They cannot cross a process boundary or remain queued at close, exit or the end of a run. Blood also rejects writes generated after its own close.

Python compares whole JSON frames under [the reference replay rules](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/hosts/replay.rs). Only the designated runtime-generated fields are variable. For a Claude user write, the peer remembers the actual UUID and substitutes it on subsequent matching replay echoes for that process. At the end it normalizes event IDs, then compares every event and action in turn order, every post-turn event, and whether Claude used ordered echo fallback.

## Scope and evidence

The verification worker reads the pinned objects from its existing bare reference. The peer has a 45-second watchdog per scenario and Blood caps incoming data at 64 million bytes. The child runs in an empty temporary home. No transcript is written to that directory. The comparator disables core dumps, discards child stderr, and reports fixed scenario names and numeric counts. Check the hosted `pinned` result for the tested revision.

The pipes carry the replay protocol. A recorded spawn marks a logical provider process inside that scenario. The harness does not execute a real CLI or recreate operating-system signals. Recorded close and signal markers stay on the Python side. Control timing remains a separate diagnostic in the original comparison. Passing replay does not establish live transport, credential behavior, timing or scheduler fairness.
