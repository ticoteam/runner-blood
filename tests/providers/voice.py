"""A synthetic call uses a single CLI across warmup, speech, interruption and closure."""
from pathlib import Path
import hashlib
import json
import sqlite3
import sys
from threading import Event

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import integration  # noqa: E402

integration.FAKE = Path(__file__).with_name("fake-voice")


def call(host, restart=False):
    with integration.fixture(["brief\n\nwarmup"]) as hub:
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
                    if restart:
                        a["config"]["compact_at"] = 20
                    a["message"].update(sender_id="keeper", refs={"live_meeting": {"voice_call": "call"}})
                return status, payload
            if path.startswith("attempts/a1/inputs?voice="):
                phase = path.rsplit("=", 1)[-1]
                polls.append(phase)
                if phase == "restart":
                    assert restart
                    return 200, {"call_voice": {"closed": False, "primer": "recap\n\nwarmup",
                                                "notes_stamp": hashlib.sha256(b"synthetic-notes").hexdigest()}}
                events = list(hub.events["a1"].values())
                finals = sum(e["kind"] == "message" and e["payload"]["final"] for e in events)
                revoked = any(e["kind"] == "delta" and e["payload"]["text"] == "stall" for e in events)
                i = finals + int(revoked)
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
            assert len({pid for pid, _ in rows}) == 3
            assert [stage for _, stage in rows] == [
                "spawn", "primer", "first", "spawn", "primer", "revoke", "interrupt", "spawn", "primer", "last",
            ], rows
        else:
            assert len({pid for pid, _ in rows}) == 1
            assert [stage for _, stage in rows] == ["spawn", "primer", "first", "revoke", "interrupt", "last"], rows
        result = hub.completions["a1"]
        totals = (40, 5) if restart else (12, 3)
        assert result["outcome"] == "completed" and (result["tokens_in"], result["tokens_out"]) == totals, result
        events = list(hub.events["a1"].values())
        answers = [row["payload"] for row in events if row["kind"] == "message"]
        assert [(row["voice_turn"], row["text"]) for row in answers] == [("q0", "first answer"), ("q2", "last answer")]
        for row in answers:
            assert row["final"] and row["timing"]["poll_ms"] >= 0
            assert 0 <= row["timing"]["first_frame_ms"] <= row["timing"]["first_text_ms"]
        deltas = [row["payload"]["text"] for row in events if row["kind"] == "delta"]
        assert deltas == ["first", " ", "stall", "last", " "], deltas
        with sqlite3.connect(hub.root / "runner.sqlite") as db:
            assert not db.execute("SELECT thread FROM sessions").fetchall()
        print("PASS", host, "voice warmup, note reuse, streamed questions, revocation, billing and close", flush=True)


for harness in ("codex", "claude-code"):
    call(harness)
call("claude-code", restart=True)


def meeting(attempt, job, name):
    attempt.update(bot="fixture", config={"harness": "codex"}, job_id=job, run_header="synthetic-header")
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
