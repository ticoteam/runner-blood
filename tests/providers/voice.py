"""A synthetic call uses a single CLI across warmup, speech, interruption and closure."""
from pathlib import Path
import hashlib
import sqlite3
import sys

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
