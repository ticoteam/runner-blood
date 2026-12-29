"""The runner must finish an update drain before an unanswered input times out."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
from threading import Event
import time

import integration

integration.FAKE = Path(__file__).with_name("fake-drain")
CAP_MS = 125
HTTP_MS = 2000
HELD = ("Stopped at the computer's drain time limit; this turn cannot be resumed "
        "(its harness cannot resume an interrupted turn, it ran on a fallback whose thread is not kept, "
        "or its chat keeps no session), so the run is held for review instead of queued to continue")


def exercise(case):
    with integration.fixture(["Begin."], "stream-events") as hub:
        cfg = hub.root / "runner.json"
        cfg.write_text(json.dumps(dict(json.loads(cfg.read_text()), idle_exit_ms=5000,
                                      synthetic=dict(observe_bridge=True, drain_on_stop=True))))
        db = hub.root / "runner.sqlite"
        original = hub.handle
        partial, ack, blocked, release, returned = [Event() for _ in range(5)]
        polls, replies, acks, updates = [], [], [], []

        def stream(path, out):
            out.write(b'event: ready\ndata: {"seq":1}\n\n')
            out.flush()
            if partial.wait(5) and ack.wait(5):
                out.write(b'event: runner\nid: 2\ndata: {"kind":"work","bots":["bot1"]}\n\n')
                out.flush()
            if blocked.wait(5):
                out.write(b'event: runner\nid: 3\ndata: {"kind":"capacity"}\n\n')
                out.flush()
            hub.release.wait(10)

        def handle(route, data, key):
            if route == "attempts/a1/inputs":
                polls.append(time.monotonic())
                if len(polls) == 1:
                    return 200, {"messages": [dict(id="m1", from_actor="human:reader", body="Keep July.")]}
                assert partial.is_set() and ack.is_set()
                blocked.set()
                release.wait(5)
                returned.set()
                return 200, {"messages": []}
            if route == "attempts/a1/inputs/m1/ack":
                acks.append(key)
                ack.set()
                return 200, {}
            if route == "attempts/a1/complete":
                replies.append((time.monotonic(), not returned.is_set(), data))
            status, answer = original(route, data, key)
            if route == "jobs/claim" and answer["attempt"]:
                runtime = "pi" if case in ("normal", "fallback") else "claude"
                config = dict(runtime=runtime, harness=runtime, session="bot", model="synthetic")
                if case == "fallback":
                    config.update(primary_held="2099-01-01T00:00:00Z",
                                  fallback=dict(harness="claude", model="synthetic-fallback"))
                if case == "stateless":
                    config["stateless"] = True
                if case == "fresh":
                    with closing(sqlite3.connect(db)) as conn:
                        conn.execute("INSERT INTO sessions VALUES('bot1','bot','claude-code','older-session')")
                        conn.commit()
                answer["attempt"].update(config=config, conversation=dict(id="room", kind="chat"),
                                         fresh_session=case == "fresh", lease_seconds=120)
            if route == "attempts/a1/events":
                if any(e["payload"].get("text") == "partial-work" for e in data["events"]):
                    partial.set()
            if route == "runners/heartbeat" and blocked.is_set():
                if not updates:
                    # Time upstream of an update notification must not
                    # consume the active turn's drain budget.
                    time.sleep(.080)
                updates.append(time.monotonic())
                update = dict(desired="0.6.0", drain_timeout_ms=CAP_MS)
                if json.loads((hub.root / "bridge.json").read_text())["launches"]:
                    assert replies
                    update.update(status="healthy", target="0.6.0")
                answer["fixture_update"] = update
            return status, answer

        hub.stream, hub.handle = stream, handle
        try:
            integration.run(hub)
            assert blocked.is_set() and updates and len(polls) == 2, case
            assert hub.claims == len(hub.starts) == len(replies) == 1
            completed, still_blocked, result = replies[0]
            history = [line.split() for line in (hub.root / "drain-history").read_text().splitlines()]
            assert [row[0] for row in history] == ["process", "partial", "read", "interrupt"], case
            interrupt = float(history[-1][1])
            duration = (completed - polls[1]) * 1000
            assert still_blocked and polls[1] <= updates[0] <= interrupt <= completed
            elapsed = round((interrupt - updates[0]) * 1000, 2)
            assert elapsed >= CAP_MS - 2, (case, "early interrupt ms", elapsed)
            assert duration < HTTP_MS * .8, (case, "poll until receipt ms", round(duration, 2))
            assert result["outcome"] == "interrupted" and not result.get("undelivered")
            assert acks == ["input-ack:a1:m1"]
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
                phase, body = conn.execute("SELECT phase,completion FROM attempts WHERE id='a1'").fetchone()
                assert phase == "synced" and json.loads(body) == result
                assert conn.execute("SELECT phase FROM inputs WHERE message_id='m1'").fetchall() == [("acked",)]
                sessions = conn.execute("SELECT thread FROM sessions WHERE bot='bot1' AND conversation='bot'").fetchall()
            payloads = [event["payload"] for event in hub.events["a1"].values()]
            if case == "normal":
                assert result["yielded"] and result["text"] == "" and sessions == [("local-a1",)]
                assert any("drain time limit" in p.get("yielded", "") for p in payloads)
                assert not any(p.get("status") == "stopped" for p in payloads)
            else:
                assert not result.get("yielded") and not any(p.get("yielded") for p in payloads)
                assert [p.get("text") for p in payloads].count(HELD) == 1
                assert sessions == ([("older-session",)] if case == "fresh" else [])
                if case == "fallback":
                    assert any(p.get("fallback") == "claude" for p in payloads)
            print(json.dumps(dict(case=case, cap_ms=CAP_MS, client_timeout_ms=HTTP_MS,
                  interrupt_ms=round(1000 * (interrupt - updates[0]), 2),
                  completion_ms=round(1000 * (completed - updates[0]), 2),
                  poll_to_completion_ms=round(duration, 2), input_acks=len(acks), held=case != "normal",
                  processes=1, interrupts=1, completions=1)), flush=True)
        finally:
            release.set()
            if blocked.is_set():
                assert returned.wait(2)


for scenario in ("normal", "fallback", "stateless", "fresh"):
    exercise(scenario)
