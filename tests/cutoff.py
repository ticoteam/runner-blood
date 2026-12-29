"""Cross a real runner stop and the update drain limit with both Codex input outcomes."""
from contextlib import closing
import json
from pathlib import Path
import signal
import sqlite3
import subprocess
from threading import Event
import time

import integration


def exercise(cut, late):
    with integration.fixture(["List the months."], "stream-events") as hub:
        original = hub.handle
        cfg = hub.root / "runner.json"
        cfg.write_text(json.dumps(dict(json.loads(cfg.read_text()), idle_exit_ms=15000,
                                       synthetic={"observe_bridge": True, "drain_on_stop": True})))
        history = hub.root / "cut-history"
        if late:
            (hub.root / "cut-read").touch()
        steered, draining = Event(), Event()
        replies, acks = [], []
        db = hub.root / "runner.sqlite"

        def state():
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
                return conn.execute("SELECT phase FROM inputs WHERE attempt_id='a1' AND message_id='m-late'").fetchone()

        def stream(path, out):
            if cut == "drain" and steered.wait(12):
                out.write(b'event: runner\nid: 1\ndata: {"kind":"capacity"}\n\n')
                out.flush()
            hub.release.wait(15)

        def handle(route, data, key):
            if route == "attempts/a1/inputs":
                # Every poll returns the same message. The child must see it once.
                return 200, {"messages": [dict(id="m-late", body="Include July.", from_actor="human:fixture")]}
            if route == "attempts/a1/inputs/m-late/ack":
                assert steered.is_set() and late and history.read_text().splitlines()[-1] == "read"
                assert state() == ("accepted",) and not replies
                acks.append(key)
                return 200, {}
            if route == "attempts/a1/complete":
                replies.append(data)
            code, answer = original(route, data, key)
            if route == "jobs/claim" and answer["attempt"]:
                answer["attempt"].update(lease_seconds=120, config={"runtime": "codex", "harness": "codex"})
            if route == "runners/heartbeat" and cut == "drain" and steered.is_set():
                snap = json.loads((hub.root / "bridge.json").read_text())
                update = dict(desired="0.6.0", drain_timeout_ms=50)
                if snap["launches"]:
                    assert replies
                    update.update(status="healthy", target="0.6.0")
                answer["fixture_update"] = update
                draining.set()
            return code, answer

        hub.stream, hub.handle = stream, handle
        child = subprocess.Popen([integration.RUNNER, "run"], **hub.options)
        try:
            deadline = time.monotonic() + 12
            while not history.exists() or state() != ("steered",):
                assert child.poll() is None and time.monotonic() < deadline, "missing durable steer"
                time.sleep(.01)
            assert not acks and not replies
            assert history.read_text().splitlines() == ["process", "turn", "steer"]
            steered.set()
            if cut == "stop":
                child.send_signal(signal.SIGINT)
            assert child.wait(timeout=18) == 0
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
        assert draining.is_set() == (cut == "drain")
        expected = ["process", "turn", "steer", "interrupt"] + (["read"] if late else [])
        assert history.read_text().splitlines() == expected
        assert hub.claims == len(hub.starts) == len(replies) == 1
        assert acks == (["input-ack:a1:m-late"] if late else [])
        assert state() == ("acked" if late else "carried",)
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
            phase, body = conn.execute("SELECT phase,completion FROM attempts WHERE id='a1'").fetchone()
            assert phase == "synced" and json.loads(body) == replies[0] == hub.completions["a1"]
        result = replies[0]
        assert result["outcome"] == "interrupted"
        if late:
            assert "undelivered" not in result
        else:
            assert result["undelivered"] == ["m-late"]
        print("PASS cutoff", cut, "late_read", late, "processes 1 steers 1 interrupts 1",
              "acks", len(acks), "undelivered", len(result.get("undelivered", [])), flush=True)


def other_end(mode):
    with integration.fixture(["one turn"]) as hub:
        original = hub.handle
        history = hub.root / "cut-history"
        db = hub.root / "runner.sqlite"
        (hub.root / f"cut-{mode}").touch()
        acks, replies = [], []

        def phase():
            with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
                return conn.execute("SELECT phase FROM inputs WHERE message_id='m-late'").fetchone()

        def handle(route, data, key):
            if route == "attempts/a1/inputs":
                if mode == "early" and acks:
                    return 200, {"stop": True}
                return 200, {"messages": [dict(id="m-late", body="Include July.", from_actor="human:fixture")]}
            if route == "attempts/a1/inputs/m-late/ack":
                assert not replies and phase() == ("accepted",)
                assert history.read_text().splitlines()[-1] == ("read" if mode == "early" else "carry")
                acks.append(key)
                return 200, {}
            if route == "attempts/a1/complete":
                replies.append(data)
            status, reply = original(route, data, key)
            if route == "jobs/claim" and reply["attempt"]:
                reply["attempt"]["config"] = dict(runtime="codex", harness="codex")
            return status, reply

        hub.handle = handle
        if mode == "crash":
            with subprocess.Popen([integration.RUNNER, "run"], **hub.options) as child:
                try:
                    deadline = time.monotonic() + 8
                    while not history.exists() or phase() != ("steered",):
                        assert child.poll() is None and time.monotonic() < deadline
                        time.sleep(.01)
                finally:
                    child.kill()
                    child.wait()
            assert not replies and not acks
        integration.run(hub)
        expected = {"early": ["read", "interrupt"], "normal": ["carry"], "crash": []}[mode]
        assert history.read_text().splitlines() == ["process", "turn", "steer"] + expected
        assert len(replies) == hub.claims == len(hub.starts) == 1
        assert replies[0]["outcome"] == ("completed" if mode == "normal" else "interrupted")
        if mode == "normal":
            assert replies[0]["text"] == "June is ready.\n\nJuly is included.", replies[0]["text"]
        if mode == "crash":
            assert phase() == ("carried",) and not acks and replies[0]["undelivered"] == ["m-late"]
        else:
            assert acks == ["input-ack:a1:m-late"] and phase() == ("acked",)
            assert "undelivered" not in replies[0]
        print("PASS steer", mode, "processes 1 steers 1 acks", len(acks), flush=True)


if __name__ == "__main__":
    integration.FAKE = Path(__file__).with_name("fake-cutoff")
    for mode in ("stop", "drain"):
        for read in (False, True):
            exercise(mode, read)
    for mode in ("normal", "early", "crash"):
        other_end(mode)
