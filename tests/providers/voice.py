"""A synthetic call uses a single CLI across warmup, speech, interruption and closure."""
from pathlib import Path
import hashlib
import json
import sqlite3
import sys
from threading import Event
import time

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import integration  # noqa: E402

integration.FAKE = Path(__file__).with_name("fake-voice")


# Variations of the shared synthetic peer. Each applies to one fixture's own
# copy, and is skipped if the shared peer already behaves this way.
RECAP = (r'text == "recap\n\nsynthetic-header\n\nwarmup"',
         r'text in ("recap\n\nwarmup", "recap: Answer in one or two short spoken sentences.\n\nwarmup")')
LONG_CONTEXT = ('count = 24 if text', 'count = 24000 if text')
EXIT_ON_CLAUDE_INTERRUPT = ("""            if restart:
                continue
""", """            if restart:
                raise SystemExit(0)
""")
ACKNOWLEDGE = ("""            send(type="result", subtype="success", result="", stop_reason="interrupted")
""", """            send(type="control_response", response={"subtype": "success", "request_id": m["request_id"]})
            send(type="result", subtype="success", result="", stop_reason="interrupted")
""")
SLOW_CLAUDE = ("""        send(type="stream_event", event=""", """        __import__("time").sleep(0.06)
        send(type="stream_event", event=""")
EXIT_ON_CODEX_INTERRUPT = ("""            log("interrupt")
            send(jsonrpc="2.0", id=m["id"], result={})
""", """            log("interrupt")
            send(jsonrpc="2.0", id=m["id"], result={})
            if os.path.isfile("exit-on-interrupt"):
                os.unlink("exit-on-interrupt")
                raise SystemExit(1)
""")
EXIT_IDLE = ("""log("spawn")
""", """log("spawn")
if os.path.isfile("exit-idle"):
    while not os.path.isfile("leave"):
        __import__("time").sleep(0.01)
    raise SystemExit(1)
""")
IGNORE_CODEX_INTERRUPT = ("""            pending = False
            log("interrupt")
            send(jsonrpc=""", """            log("interrupt")
            continue
            send(jsonrpc=""")
MISSING_THREAD = ("""            log("resume")
""", """            log("resume")
            if os.path.isfile("missing-thread"):
                send(jsonrpc="2.0", id=m["id"], error={"code": -32600, "message": "no rollout found"})
                continue
""")
COMMENTARY = ("""        n += 1
""", """        n += 1
        if text == "first":
            send(method="item/completed", params={**route, "item": {
                "type": "agentMessage", "id": "intro", "phase": "commentary", "text": "first"}})
            send(method="item/agentMessage/delta", params={**route, "delta": " later"})
""")
TWO_MESSAGES = ('"phase": "final_answer", "text": text + " answer",',
                '"phase": "final_answer", "text": "later" if text == "first" else text + " answer",')
STOPS_ITSELF = ('"turn": {"id": turn, "status": "completed"}',
                '"turn": {"id": turn, "status": "interrupted" if text == "last" else "completed"}')
# Claude names its model on the primer and first answer only. A subagent's
# message arrives last and must not replace the speaker's model.
NAMES_MODEL = ('message={"id": text, "usage"',
               'message={"id": text, **({"model": "observed-" + text} if text in ("ready", "first") else {}), "usage"')
CHILD_MODEL = ("""        send(type="result", subtype="success", result=text + " answer", stop_reason="end_turn",
""", """        if text == "first":
            send(type="assistant", parent_tool_use_id="task", message={"id": "child", "model": "child-model", "content": []})
        send(type="result", subtype="success", result=text + " answer", stop_reason="end_turn",
""")
# A silent primer, and a question that starts and speaks. Neither request is
# ever answered.
UNANSWERED_START = ("""        send(jsonrpc="2.0", id=m["id"], result={"turn": {"id": turn}})
""", """        if text == "ready" and "mute" in raw:
            continue
        if text == "first":
            pending = True
            send(method="turn/started", params={"threadId": session, "turn": {"id": turn}})
            send(method="item/agentMessage/delta", params={"threadId": session, "turnId": turn, "delta": text})
            continue
        send(jsonrpc="2.0", id=m["id"], result={"turn": {"id": turn}})
""")


def vary(hub, *changes):
    path = hub.root / "fake-provider"
    source = path.read_text()
    for old, new in changes:
        if new not in source:
            assert source.count(old) == 1, old
            source = source.replace(old, new)
    path.write_text(source)


def payloads(hub, aid, kind):
    return [row["payload"] for row in list(hub.events[aid].values()) if row["kind"] == kind]


def steps(hub):
    return [line.split()[1] for line in (hub.root / "call-steps").read_text().splitlines()]


def saved_calls(hub):
    with sqlite3.connect(hub.root / "runner.sqlite") as db:
        return db.execute("SELECT conversation,thread FROM sessions").fetchall()


# Speech, revocation, an interrupt reply and a terminal notification may
# all precede the response to turn/start. Delay just the revoked start.
DELAY_START = (UNANSWERED_START[0], """        if text == "stall":
            waiting = m["id"]
        else:
            send(jsonrpc="2.0", id=m["id"], result={"turn": {"id": turn}})
""")
DELAY_REPLY = ("""            send(method="turn/completed", params={"threadId": session, "turn": {"id": turn, "status": "interrupted"}})
""", """            send(method="turn/completed", params={"threadId": session, "turn": {"id": turn, "status": "interrupted"}})
            __import__("time").sleep(1)
            log("late")
            send(jsonrpc="2.0", id=waiting, result={"turn": {"id": turn}})
""")


def call(host, restart=False, exits=False, delayed=False):
    with integration.fixture(["brief\n\nwarmup"]) as hub:
        if restart:
            vary(hub, RECAP, LONG_CONTEXT, *([EXIT_ON_CLAUDE_INTERRUPT] if exits else []))
        elif host == "claude-code":
            vary(hub, ACKNOWLEDGE, SLOW_CLAUDE)
        if host == "claude-code":
            vary(hub, NAMES_MODEL, CHILD_MODEL)
        if delayed:
            vary(hub, DELAY_START, DELAY_REPLY)
        revoked = []
        restarts = []
        original = hub.handle
        polls = []
        claimed = -1
        if restart:
            (hub.root / "exercise-restart").touch()

        def handle(path, data, key):
            nonlocal claimed
            if path == "runners/assignments":
                return 200, [{"bot": "fixture", "runner_id": "test", "config": {"harness": host}}]
            if path == "jobs/claim":
                status, payload = original(path, data, key)
                if payload["attempt"]:
                    a = payload["attempt"]
                    a.update(bot="fixture", config={"harness": host}, job_id="meeting", run_header="synthetic-header")
                    if host == "claude-code" and not restart:
                        # A call has its own fixed limit. This one would
                        # otherwise replace the process after each answer.
                        a["config"]["compact_at"] = 2
                    a["message"].update(sender_id="keeper", refs={"live_meeting": {"voice_call": "call"}})
                return status, payload
            if path.startswith("attempts/a1/inputs?voice="):
                phase = path.rsplit("=", 1)[-1]
                polls.append(phase)
                if delayed and revoked and "late" not in steps(hub):
                    assert phase == "busy", "new question allowed before the start response"
                if phase == "restart":
                    assert restart
                    restarts.append(time.monotonic())
                    return 200, {"call_voice": {"closed": False, "primer": "recap\n\nwarmup",
                                                "notes_stamp": hashlib.sha256(b"synthetic-notes").hexdigest()}}
                events = list(hub.events["a1"].values())
                finals = sum(e["kind"] == "message" and e["payload"]["final"] for e in events)
                stalled = any(e["kind"] == "delta" and e["payload"]["text"] == "stall" for e in events)
                if stalled and not revoked:
                    revoked.append(time.monotonic())
                i = finals + int(stalled)
                state = {"closed": i == 3}
                if i < 3 and (phase == "ready" or claimed == i):
                    claimed = i
                    state["turn"] = {"id": f"q{i}", "notes": "synthetic-notes", "text": ("first", "revoke", "last")[i]}
                return 200, {"messages": [], "call_voice": state}
            return original(path, data, key)

        hub.handle = handle
        integration.run(hub)
        assert polls[0] == "busy" and "ready" in polls
        rows = [line.split() for line in (hub.root / "call-steps").read_text().splitlines()]
        if restart:
            assert polls.count("restart") == 2
            waited = restarts[1] - revoked[0]
            assert waited < 1.5 if exits else 1.9 <= waited < 2.9, waited
            assert len({pid for pid, _ in rows}) == 3
            assert [stage for _, stage in rows] == [
                "spawn", "primer", "first", "spawn", "primer", "revoke", "interrupt", "spawn", "primer", "last",
            ], rows
        else:
            assert len({pid for pid, _ in rows}) == 1
            order = ["spawn", "primer", "first", "revoke", "interrupt"]
            if delayed:
                order.append("late")
                assert polls.count("busy") >= 2
                print("PASS turn/started allowed an interrupt while turn/start stayed pending", flush=True)
            assert [stage for _, stage in rows] == order + ["last"], rows
        result = hub.completions["a1"]
        totals = (24016, 5) if restart else (12, 3)
        assert result["outcome"] == "completed" and (result["tokens_in"], result["tokens_out"]) == totals, result
        events = list(hub.events["a1"].values())
        answers = [row["payload"] for row in events if row["kind"] == "message"]
        assert [(row["voice_turn"], row["text"]) for row in answers] == [("q0", "first answer"), ("q2", "last answer")]
        # The second final must not inherit the first one's model. Codex has none.
        models = [row.get("model") for row in answers]
        assert models == (["observed-first", ""] if host == "claude-code" else [None, None]), models
        for row in answers:
            assert row["final"] and row["timing"]["poll_ms"] >= 0
            assert 0 <= row["timing"]["first_frame_ms"] <= row["timing"]["first_text_ms"]
        if host == "claude-code" and not restart:
            # The peer waits before its first frame. Starting a turn locally
            # must not count as that frame.
            assert all(row["timing"]["first_frame_ms"] >= 50 for row in answers), answers
        deltas = [row["payload"]["text"] for row in events if row["kind"] == "delta"]
        assert deltas == ["first", " ", "stall", "last", " "], deltas
        with sqlite3.connect(hub.root / "runner.sqlite") as db:
            assert not db.execute("SELECT thread FROM sessions").fetchall()
        print("PASS", host, "voice warmup, note reuse, streamed questions, revocation, billing and close", flush=True)


for harness in ("codex", "claude-code"):
    call(harness)
call("codex", delayed=True)
call("claude-code", restart=True)
call("claude-code", restart=True, exits=True)


def meeting(attempt, job, name):
    attempt.update(bot="fixture", config={"harness": "codex"}, job_id=job, run_header="synthetic-header")
    # This conversation keeps no chat, but Codex must retain its call primer.
    attempt["config"]["stateless"] = True
    attempt["message"].update(sender_id="keeper", refs={"live_meeting": {
        "voice_call": name, "notes_stamp": hashlib.sha256(b"synthetic-notes").hexdigest(),
    }})


def rejoin():
    # A transport refusal ends this attempt after its completed primer.
    # A different job must start cold. The original job resumes exactly once.
    with integration.fixture(["brief\n\nwarmup"], mode="resume") as hub:
        original = hub.handle
        answered = False

        def handle(path, data, key):
            nonlocal answered
            if path == "jobs/claim":
                status, payload = original(path, data, key)
                a = payload["attempt"]
                if a:
                    meeting(a, "other" if a["id"] == "a2" else "meeting", "call")
                return status, payload
            if "/inputs?voice=" in path:
                aid = path.split("/")[1]
                ready = path.endswith("=ready")
                if aid == "a1" and ready:
                    return 403, {"code": "refused"}
                if aid == "a2" or answered:
                    return 200, {"call_voice": {"closed": True}}
                state = {"closed": False}
                if aid == "a3" and (ready or hub.starts.get("a3")):
                    state["turn"] = {"id": "joined", "notes": "synthetic-notes", "text": "first"}
                return 200, {"call_voice": state}
            status, payload = original(path, data, key)
            if path == "attempts/a3/events":
                answered |= any(r["kind"] == "message" and r["payload"]["final"] for r in data["events"])
            return status, payload

        hub.handle = handle
        for i in range(1, 4):
            if i > 1:
                hub.pending.append("brief\n\nwarmup")
            integration.run(hub)
            with sqlite3.connect(hub.root / "runner.sqlite") as db:
                rows = list(db.execute("SELECT conversation,thread FROM sessions"))
            assert rows == ([("call-voice:call:meeting:bot", "synthetic-call")] if i < 3 else [])
        assert hub.starts == {"a1": "local-a1", "a2": "local-a2", "a3": "synthetic-call"}
        assert hub.completions["a1"]["outcome"] == "failed"
        assert hub.completions["a3"]["outcome"] == "completed" and answered
        answers = [r["payload"] for r in hub.events["a3"].values() if r["kind"] == "message"]
        assert [(m["voice_turn"], m["text"]) for m in answers] == [("joined", "first answer")]
        log = [line.split()[1] for line in (hub.root / "call-steps").read_text().splitlines()]
        assert [word for word in log if word != "spawn"] == ["primer", "resume", "first"]
        print("PASS Codex completed primer scoped by call and job survives restart", flush=True)


def parallel_polls():
    with integration.fixture(["brief\n\nwarmup"]) as hub:
        original = hub.handle
        completed = Event()
        delayed = Event()

        def handle(path, data, key):
            if path == "jobs/claim":
                status, payload = original(path, data, key)
                a = payload["attempt"]
                if a:
                    meeting(a, a["id"], "parallel-" + a["id"])
                    a["bot"] = "caller-" + a["id"]
                return status, payload
            if path == "attempts/a1/inputs?voice=busy":
                assert not delayed.is_set()
                delayed.set()
                hub.pending.append("brief\n\nwarmup")
                assert completed.wait(5), "a blocked voice read stopped a different attempt"
                return 200, {"call_voice": {"closed": True}}
            if path == "attempts/a2/inputs?voice=busy":
                return 200, {"call_voice": {"closed": True}}
            status, reply = original(path, data, key)
            if path == "attempts/a2/complete":
                completed.set()
            return status, reply

        hub.handle = handle
        integration.run(hub)
        assert delayed.is_set() and list(hub.completions) == ["a2", "a1"]
        assert all(c["outcome"] == "completed" for c in hub.completions.values())
        print("PASS delayed voice input leaves the other caller free to finish", flush=True)


rejoin()
parallel_polls()


def pushed_call():
    """Keep an utterance open while unrelated and matching SSE hints arrive."""
    with integration.fixture(["brief\n\nwarmup"], mode="stream-events") as hub:
        original = hub.handle
        stalled, sent, observed, close, closed, early = (Event() for _ in range(6))
        claimed = False
        frames = []

        def stream(path, out):
            def send(seq, attempt, call, name):
                frame = {"seq": seq, "kind": "voice_inputs", name: attempt, "call_id": call, "bots": []}
                event = f"event: runner\nid: {seq}\ndata: {json.dumps(frame)}\n\n".encode()
                out.write(event)
                out.flush()
                frames.append(seq)

            out.write(b'event: ready\ndata: {"seq":1,"release":"voice-fixture"}\n\n')
            out.flush()
            assert stalled.wait(6)
            sent.set()
            send(2, "a1", "call", "attempt_id")
            assert observed.wait(2), "the active call did not read its first hint"
            send(3, "other", "call", "attempt_id")
            send(4, "a1", "another", "run_id")
            # Longer than the ordinary 400 ms poll, shorter than the 3 s
            # pushed backstop. Matching the second hint must end that wait.
            early.wait(0.8)
            close.set()
            send(5, "a1", "call", "run_id")
            assert closed.wait(1.7), "the call waited for the backstop after its matching hint"
            hub.release.wait(8)

        def handle(path, data, key):
            nonlocal claimed
            if path.startswith("attempts/a1/inputs?voice="):
                if close.is_set():
                    closed.set()
                    return 200, {"call_voice": {"closed": True}}
                if observed.is_set():
                    early.set()
                if sent.is_set():
                    observed.set()
                if path.endswith("=ready"):
                    claimed = True
                state = {"closed": False}
                if claimed:
                    state["turn"] = {"id": "listen", "notes": "synthetic-notes", "text": "revoke"}
                return 200, {"call_voice": state}
            status, payload = original(path, data, key)
            if path == "jobs/claim" and payload["attempt"]:
                meeting(payload["attempt"], "meeting", "call")
            elif path == "runners/heartbeat":
                assert "voice_inputs_v1" in data["capabilities"]
            elif path == "attempts/a1/events":
                for row in data["events"]:
                    if row["kind"] == "delta" and row["payload"]["text"] == "stall":
                        assert row["payload"]["voice_turn"] == "listen"
                        stalled.set()
            return status, payload

        hub.stream = stream
        hub.handle = handle
        integration.run(hub)
        assert frames == [2, 3, 4, 5] and closed.is_set() and not early.is_set()
        assert hub.completions["a1"]["outcome"] == "completed"
        assert not any(row["kind"] == "message" for row in hub.events["a1"].values())
        assert [row.split()[1] for row in (hub.root / "call-steps").read_text().splitlines()] == [
            "spawn", "primer", "revoke", "interrupt"]
    print("PASS pushed voice reads both ID forms, ignores foreign hints and interrupts the active speaker", flush=True)


pushed_call()


def yielded_call():
    """Each lost app server returns the attempt. The saved thread then resumes."""
    with integration.fixture(["brief\n\nwarmup"], mode="resume") as hub:
        vary(hub, EXIT_ON_CODEX_INTERRUPT, EXIT_IDLE)
        original = hub.handle
        claimed = {}

        def handle(path, data, key):
            if "/inputs?voice=" in path:
                aid, phase = path.split("/")[1], path.rsplit("=", 1)[-1]
                assert phase != "restart"
                ready = phase == "ready"
                if aid == "a2":
                    if ready:
                        (hub.root / "leave").touch()
                    return 200, {"call_voice": {"closed": False}}
                done = len(payloads(hub, aid, "message"))
                done += any(row["text"] == "stall" for row in payloads(hub, aid, "delta"))
                texts = ("first", "revoke") if aid == "a1" else ("first",)
                state = {"closed": aid == "a3" and done == 1}
                if done < len(texts) and (ready or claimed.get(aid) == done):
                    claimed[aid] = done
                    state["turn"] = {"id": f"{aid}-q{done}", "notes": "synthetic-notes", "text": texts[done]}
                return 200, {"call_voice": state}
            status, payload = original(path, data, key)
            if path == "jobs/claim" and payload["attempt"]:
                meeting(payload["attempt"], "meeting", "call")
                payload["attempt"]["message"]["refs"]["live_meeting"]["notes_stamp"] = ""
            return status, payload

        hub.handle = handle
        for i, marker in enumerate(("exit-on-interrupt", "exit-idle", ""), 1):
            if marker:
                (hub.root / marker).touch()
            if i > 1:
                hub.pending.append("brief\n\nwarmup")
            integration.run(hub)
            (hub.root / "exit-idle").unlink(missing_ok=True)
            aid = f"a{i}"
            result = hub.completions[aid]
            errors = payloads(hub, aid, "error")
            if marker:
                assert (result["outcome"], result.get("yielded"), result["text"]) == ("interrupted", True, ""), result
                assert len(errors) == 1 and errors[0]["process_exit"] and errors[0]["error"], errors
                # This is not a drain. Its notice would misstate the cause.
                assert not any(row.get("yielded") for row in payloads(hub, aid, "status"))
                assert saved_calls(hub) == [("call-voice:call:meeting:bot", "synthetic-call")]
            else:
                assert result["outcome"] == "completed" and not result.get("yielded") and not errors, result
                assert not saved_calls(hub)
        assert hub.starts == {"a1": "local-a1", "a2": "synthetic-call", "a3": "synthetic-call"}
        assert [(hub.completions[a]["tokens_in"], hub.completions[a]["tokens_out"]) for a in ("a1", "a2", "a3")] == [
            (8, 2), (0, 0), (4, 1)]
        for aid, answers in (("a1", ["first answer"]), ("a2", []), ("a3", ["first answer"])):
            assert [row["text"] for row in payloads(hub, aid, "message")] == answers
        assert steps(hub) == ["spawn", "primer", "first", "revoke", "interrupt", "spawn", "spawn", "resume", "first"]
    print("PASS Codex returns a call whose process exits, active or idle, and resumes its thread", flush=True)


def stalled_codex():
    """An ignored interrupt keeps the thread and never primes a second one."""
    with integration.fixture(["brief\n\nwarmup"]) as hub:
        vary(hub, IGNORE_CODEX_INTERRUPT)
        original = hub.handle
        revoked, finished, phases = [], [], []

        def handle(path, data, key):
            if "/inputs?voice=" in path:
                phases.append(path.rsplit("=", 1)[-1])
                state = {"closed": False}
                if any(row["text"] == "stall" for row in payloads(hub, "a1", "delta")):
                    revoked.append(time.monotonic())
                elif phases[-1] == "ready" or "ready" in phases:
                    state["turn"] = {"id": "q", "notes": "synthetic-notes", "text": "revoke"}
                return 200, {"call_voice": state}
            if path == "attempts/a1/complete":
                finished.append(time.monotonic())
            status, payload = original(path, data, key)
            if path == "jobs/claim" and payload["attempt"]:
                meeting(payload["attempt"], "meeting", "call")
            return status, payload

        hub.handle = handle
        integration.run(hub)
        result = hub.completions["a1"]
        assert result["outcome"] == "interrupted" and result["yielded"], result
        waited = finished[0] - revoked[0]
        assert 1.9 <= waited < 2.9, waited
        assert "restart" not in phases and not payloads(hub, "a1", "message")
        assert steps(hub) == ["spawn", "primer", "revoke", "interrupt"]
        assert saved_calls(hub) == [("call-voice:call:meeting:bot", "synthetic-call")]
    print("PASS Codex returns a call after two seconds without an interrupt result", flush=True)


def missing_thread():
    """A saved thread the app server lost gives way to a fresh recap."""
    with integration.fixture(["brief\n\nwarmup"], mode="resume") as hub:
        vary(hub, RECAP, MISSING_THREAD)
        (hub.root / "exercise-restart").touch()
        original = hub.handle
        phases = []

        def handle(path, data, key):
            if "/inputs?voice=" in path:
                aid, phase = path.split("/")[1], path.rsplit("=", 1)[-1]
                if aid == "a1":
                    return (403, {"code": "refused"}) if phase == "ready" else (200, {"call_voice": {"closed": False}})
                phases.append(phase)
                if phase == "restart":
                    return 200, {"call_voice": {
                        "closed": False, "notes_stamp": hashlib.sha256(b"synthetic-notes").hexdigest(),
                        "primer": "recap: Answer in one or two short spoken sentences.\n\nwarmup"}}
                state = {"closed": bool(payloads(hub, "a2", "message"))}
                if "ready" in phases and not state["closed"]:
                    state["turn"] = {"id": "again", "notes": "synthetic-notes", "text": "last"}
                return 200, {"call_voice": state}
            status, payload = original(path, data, key)
            if path == "jobs/claim" and payload["attempt"]:
                meeting(payload["attempt"], "meeting", "call")
            return status, payload

        hub.handle = handle
        integration.run(hub)
        assert saved_calls(hub) == [("call-voice:call:meeting:bot", "synthetic-call")]
        (hub.root / "missing-thread").touch()
        hub.pending.append("brief\n\nwarmup")
        integration.run(hub)
        result = hub.completions["a2"]
        assert (result["outcome"], result["tokens_in"], result["tokens_out"]) == ("completed", 8, 2), result
        assert [(row["voice_turn"], row["text"]) for row in payloads(hub, "a2", "message")] == [("again", "last answer")]
        assert phases.count("restart") == 1
        assert steps(hub) == ["spawn", "primer", "spawn", "resume", "spawn", "primer", "last"]
        assert not saved_calls(hub)
    print("PASS a missing Codex call thread restarts once and answers the claimed question", flush=True)


def spoken_messages():
    """Separate messages stay separate. A turn that stops itself says nothing."""
    with integration.fixture(["brief\n\nwarmup"]) as hub:
        vary(hub, COMMENTARY, TWO_MESSAGES, STOPS_ITSELF)
        original = hub.handle
        claimed = -1

        def handle(path, data, key):
            nonlocal claimed
            if "/inputs?voice=" in path:
                i = len(payloads(hub, "a1", "message"))
                state = {"closed": i == 2}
                if i < 2 and (path.endswith("=ready") or claimed == i):
                    claimed = i
                    state["turn"] = {"id": f"q{i}", "notes": "synthetic-notes", "text": ("first", "last")[i]}
                return 200, {"call_voice": state}
            status, payload = original(path, data, key)
            if path == "jobs/claim" and payload["attempt"]:
                meeting(payload["attempt"], "meeting", "call")
                payload["attempt"]["message"]["refs"]["live_meeting"]["notes_stamp"] = ""
            return status, payload

        hub.handle = handle
        integration.run(hub)
        assert hub.completions["a1"]["outcome"] == "completed", hub.completions
        assert [(row["voice_turn"], row["text"], row["final"]) for row in payloads(hub, "a1", "message")] == [
            ("q0", "first\n\nlater", True), ("q1", "", True)]
        first = [row["text"] for row in payloads(hub, "a1", "delta") if row["voice_turn"] == "q0"]
        assert first == ["first", " ", "\n\nlater", " "], first
        assert steps(hub) == ["spawn", "primer", "first", "last"]
    print("PASS Codex paragraphs its messages and settles a self-stopped answer with no text", flush=True)


def drained_call():
    """An update deadline during speech must leave the thread resumable."""
    with integration.fixture(["brief\n\nwarmup"], mode="stream-events") as hub:
        config = hub.root / "runner.json"
        config.write_text(json.dumps(dict(json.loads(config.read_text()), idle_exit_ms=5000,
                                          synthetic=dict(observe_bridge=True, drain_on_stop=True))))
        original = hub.handle
        stalled = Event()
        claimed = False

        def stream(path, out):
            out.write(b'event: ready\ndata: {"seq":1}\n\n')
            out.flush()
            if stalled.wait(6):
                out.write(b'event: runner\nid: 2\ndata: {"kind":"capacity"}\n\n')
                out.flush()
            hub.release.wait(10)

        def handle(path, data, key):
            nonlocal claimed
            if "/inputs?voice=" in path:
                claimed |= path.endswith("=ready")
                state = {"closed": False}
                if claimed:
                    state["turn"] = {"id": "speaking", "notes": "synthetic-notes", "text": "revoke"}
                return 200, {"call_voice": state}
            status, payload = original(path, data, key)
            if path == "jobs/claim" and payload["attempt"]:
                meeting(payload["attempt"], "meeting", "call")
            if any(row["text"] == "stall" for row in payloads(hub, "a1", "delta")):
                stalled.set()
            if path == "runners/heartbeat" and stalled.is_set():
                update = dict(desired="0.6.0", drain_timeout_ms=125)
                if json.loads((hub.root / "bridge.json").read_text())["launches"]:
                    assert hub.completions
                    update.update(status="healthy", target="0.6.0")
                payload["fixture_update"] = update
            return status, payload

        hub.stream, hub.handle = stream, handle
        integration.run(hub)
        result = hub.completions["a1"]
        assert (result["outcome"], result.get("yielded"), result["text"]) == ("interrupted", True, ""), result
        assert any("drain time limit" in row.get("yielded", "") for row in payloads(hub, "a1", "status"))
        assert not payloads(hub, "a1", "message")
        assert steps(hub) == ["spawn", "primer", "revoke", "interrupt"]
        assert saved_calls(hub) == [("call-voice:call:meeting:bot", "synthetic-call")]
    print("PASS a drained Codex call keeps its thread for the next attempt", flush=True)


def unanswered_start():
    """Ten seconds without a turn/start response fails a primer and yields a warm call."""
    with integration.fixture(["mute brief\n\nwarmup", "brief\n\nwarmup"]) as hub:
        vary(hub, UNANSWERED_START)
        original = hub.handle
        began, finished, phases = {}, {}, {"a1": [], "a2": []}

        def handle(path, data, key):
            if "/inputs?voice=" in path:
                aid, phase = path.split("/")[1], path.rsplit("=", 1)[-1]
                phases[aid].append(phase)
                state = {"closed": False}
                if "ready" in phases[aid]:
                    began.setdefault(aid, time.monotonic())
                    state["turn"] = {"id": "q", "notes": "synthetic-notes", "text": "first"}
                return 200, {"call_voice": state}
            if path == "attempts/a1/started":
                began.setdefault("a1", time.monotonic())
            if path.endswith("/complete"):
                finished.setdefault(path.split("/")[1], time.monotonic())
            status, payload = original(path, data, key)
            if path == "jobs/claim" and payload["attempt"]:
                a = payload["attempt"]
                meeting(a, a["id"], "call")
                a["bot"] = "caller-" + a["id"]
                a["message"]["refs"]["live_meeting"]["notes_stamp"] = ""
            return status, payload

        hub.handle = handle
        integration.run(hub)
        primer, question = hub.completions["a1"], hub.completions["a2"]
        assert primer["outcome"] == "failed" and not primer.get("yielded"), primer
        assert primer["text"] == "Codex did not acknowledge the voice primer", primer
        assert (question["outcome"], question.get("yielded"), question["text"]) == ("interrupted", True, ""), question
        for aid in ("a1", "a2"):
            waited = finished[aid] - began[aid]
            assert 9.9 <= waited < 15, (aid, waited)
            assert "restart" not in phases[aid]
            assert not payloads(hub, aid, "message") and not payloads(hub, aid, "error")
        assert "ready" not in phases["a1"]
        assert [row["text"] for row in payloads(hub, "a2", "delta")] == ["first"]
        # Only the completed primer leaves a thread for the next attempt.
        assert saved_calls(hub) == [("call-voice:call:a2:bot", "synthetic-call")]
        assert sorted(steps(hub)) == ["first", "primer", "primer", "spawn", "spawn"]
    print("PASS Codex has ten seconds to acknowledge a call's primer or question", flush=True)


yielded_call()
stalled_codex()
unanswered_start()
missing_thread()
spoken_messages()
drained_call()
