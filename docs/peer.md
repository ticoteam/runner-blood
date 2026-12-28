# Interactive provider replay

The hosted `pinned` step in [verify.yml](../.github/workflows/verify.yml) runs [the comparator](../tests/providers/pinned.py) against the ten public replay triples at [Tico c4cf6bd113](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/tests/fixtures/REPLAY.md). Each scenario must pass two checks.

* `provider-replay` takes the complete input and transcript. Python checks the resulting frames, events, input positions, process assignments and Claude echo mode. The extra scheduling comparisons are described in [providers.md](providers.md).
* `provider-pipe` runs a persistent Blood child with ordinary stdin and stdout pipes. Python acts as the fake CLI. It retains the recorded writes and expected events. Blood receives the requested turns and only the provider responses released so far. Both paths use the same Blood host implementations and action dispatch.

## Pipe protocol

Each request and response is one line of JSON. The peer waits for the reply to each step before releasing the next input. The first `start` carries a `spec` object with harness, turns and optional session settings. A successful response sets `ready` to true.

| Direction sent to Blood | Effect |
| --- | --- |
| `spawn` | Begin a turn in a new logical provider process. Increment the process number and reset its close state. |
| `warm` | Begin the next turn on a confirmed, reusable Codex, Pi or resident Claude process. |
| `in` | Deliver a provider JSON frame or a raw line. |
| `tick` | Advance an active turn's monotonic clock to `now_ms` for a synthetic deadline. |
| `stop` | Request host shutdown after the last turn. Continue draining late provider events. |
| `exit` | Deliver a process exit code and optional stderr. |
| `end` | Verify that all turns and actions finished. Return turn event arrays, late events and the echo matching mode, then exit. |

Step responses include the process number, current turn activity, controls and generated provider writes as JSON strings. The peer queues those writes in order. A recorded `out` consumes one queued write. A read with an empty queue fails unless it starts another requested warm turn. Generated writes can arrive early. They cannot cross a process boundary or remain queued at close, exit or the end of a run. Blood also rejects writes generated after its own close.

Python compares whole JSON frames under [the reference replay rules](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/hosts/replay.rs). Only the designated runtime-generated fields are variable. For a Claude user write, the peer remembers the actual UUID and substitutes it on subsequent matching replay echoes for that process. At the end it normalizes event IDs, then compares every event and action in turn order, every post-turn event, and whether Claude used ordered echo fallback.

## Session and control checks

The peer requests `stop` once the final turn completes with the process still open. It does so independently of the recorded close and signal markers. The host emits its shutdown controls in provider order. Codex closes the input and signals the app-server. Pi signals the child. A retained Claude process closes its input and receives a termination request. A process whose input was already closed by Claude's result has no duplicate close. A fresh spawn resets process-specific echo aliases. A warm turn requires confirmed ownership, a successful previous turn and an open process. Claude additionally needs an exact prompt echo and explicit `resident: true` in the synthetic input.

The peer compares every generated control against the recorded process number, control kind and count of inputs preceding that control. The hosted result reports `pipe_control_diff` for the exact comparison, `pipe_control_order_diff` for process and kind, and separate late, missing and extra counts. The original whole-log `control_diff`, `offset_diff` and `strict_failures` remain independent diagnostics. The pinned assertions still require ordered writes, causal availability, matching processes, events and echo mode. A passing reference assertion does not imply identical timing or control counts.

The separate [synthetic control step](../tests/replay_controls.py) requires exact control comparisons. It covers two turns on a resumed Codex thread, a resident Claude handoff, interrupt escalation at a supplied clock deadline and Pi changing effort before its next prompt. Negative cases change the position, order or count of controls. A managed loopback case also starts a disposable Pi executable, reuses it, sends a stale reply while clearing the queue and checks the delay before abort and the next session's restart.

## Scope and evidence

The verification worker reads the pinned objects from its existing bare reference. The peer has a 45-second watchdog per scenario and Blood caps incoming data at 64 million bytes. The child runs in an empty temporary home. No transcript is written to that directory. The comparator disables core dumps, discards child stderr, and reports fixed scenario names and numeric counts. Check the hosted `pinned` result for the tested revision.

The pipes carry the replay protocol. A recorded spawn marks a logical provider process inside that scenario. Replay does not execute a vendor CLI or deliver operating-system signals. Recorded close and signal markers stay on the Python side. The synthetic Pi executable uses an independent loopback fixture and never reads a recording. Passing replay does not establish live transport, credential behavior, timing or scheduler fairness.

[The aac2f36 replay step](https://github.com/ticoteam/runner-blood/actions/runs/52344454626/job/161895840885) matched normalized events and outgoing frames for all ten pinned scenarios. The stricter interactive control comparison matched six. The two Codex cases differed in control order. Claude interrupt-mid-tool produced one fewer control and one later control. Claude steer-during-background produced one later control. No case blocked waiting for a missing outgoing frame. The managed Pi test failed separately on the interrupted prompt in that job and [passed at f5e2458](https://github.com/ticoteam/runner-blood/actions/runs/52346880464/job/161904167852).

## Elapsed deadlines and late output

[1ffe684](https://github.com/ticoteam/runner-blood/actions/runs/52351465286/job/161919943026) passed the normalized comparison on all ten public cases. Original interactive controls matched seven. A second comparison allows a blocked fake peer to send a `wait` message. The message supplies neither a control nor a timestamp. Blood advances only to a deadline it already owns. The clocked comparison matched eight, including every Claude case. Both Codex cases reversed two controls at that revision.

The [pinned stopper](https://github.com/ticoteam/tico/blob/c4cf6bd11319fd042c6d2156ad8bdc991ba35327/runner-rs/src/hosts/mod.rs#L1071-L1091) queues termination asynchronously. [ec1ff62](https://github.com/ticoteam/runner-blood/actions/runs/52352890823) matched the control order by closing input first. It failed exact positions in the immediate-stop comparison because both Codex controls preceded additional output. A separate `quiet` schedule drains a contiguous burst of CLI messages before requesting stop. This models ordering under the recorder's quiet period, without simulating three seconds of elapsed time. It requires exact control positions. Immediate clocked results remain visible and must have no reversed, extra, missing or late controls. Reversed controls and an input between close and TERM must fail the synthetic check. The managed Codex shutdown test separately requires EOF, TERM and a blank lease before draining a final 128 KiB from a parked child. All parked Codex processes share a 500 ms deadline on runner exit.

The previous clocked run matched Claude's interrupt controls but lost one event. The host now drains after sending TERM. In the managed synthetic case the fake process waited for both TERM and stdin EOF before writing one last delta. Its measured grace was 10.000 s and the hub received that delta exactly once in an interrupted turn. The separate update drain keeps its shorter cap. An answered background turn closes input when its last task leaves while retaining output until result or exit. Negative controls change timing, count or order.

[be71244](https://github.com/ticoteam/runner-blood/actions/runs/52353565553/job/161927133196) matched 10/10 normalized bidirectional cases. Exact clocked control positions matched 8/10 at immediate stop and 10/10 after draining queued output. The two earlier Codex stops remain visible. [2a1c9c9](https://github.com/ticoteam/runner-blood/actions/runs/52354797019/job/161931360581) also passed 323 native tests and all three managed Pi stop schedules. An acknowledged clear followed by abort and settlement kept one child for the next prompt. A settlement before the clear response did too. The peer answered the old clear only after the next prompt and saw no abort. A timed-out clear forced a new process. A lost lease, outstanding tools, steered input or a drain cap cannot use this clean-stop exception.
