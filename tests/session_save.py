"""Fault the disposable session index while preserving the event and result outboxes."""
from contextlib import closing
import json
import sqlite3

from integration import fixture, run


THREAD = "canonical-fixture-session"
REPLY = "Finished exactly once."
PEER = r'''#!/usr/bin/python3
import json
import os
from pathlib import Path
import sys

assert os.environ["TICO_SYNTHETIC"] == "1"
with Path("allocations").open("a") as out:
    print(sys.argv[1], file=out)
assert sys.argv[1] == "claude-code"
for line in sys.stdin:
    frame = json.loads(line)
    assert frame["type"] == "user"
    with Path("delivered").open("a") as out:
        print("received", file=out)
    print(json.dumps(dict(type="system", subtype="init", session_id="canonical-fixture-session")), flush=True)
    print(json.dumps(dict(type="result", subtype="success", result="Finished exactly once.")), flush=True)
    break
'''


def install_fault(path, persistent):
    # RAISE(FAIL) preserves the trigger's preceding observation while
    # refusing the session row. The separate outbox remains writable.
    predicate = "" if persistent else "AND NOT EXISTS (SELECT 1 FROM save_faults)"
    with closing(sqlite3.connect(path)) as db:
        db.executescript(f"""
            CREATE TABLE save_faults (phase TEXT NOT NULL);
            CREATE TRIGGER reject_fixture_session BEFORE INSERT ON sessions
            WHEN NEW.thread = '{THREAD}' {predicate}
            BEGIN
                INSERT INTO save_faults SELECT phase FROM attempts WHERE id='a1';
                SELECT RAISE(FAIL, 'fixture-internal-storage-detail');
            END;
        """)


def exercise(persistent):
    with fixture(["save the result"]) as hub:
        (hub.root / "fake-provider").write_text(PEER)
        storage = hub.root / "runner.sqlite"
        normal = hub.handle
        starts, completed = [], []

        def handle(path, data, key):
            if path == "attempts/a1/started":
                starts.append(key)
                if len(starts) == 1:
                    install_fault(storage, persistent)
            if path == "attempts/a1/complete":
                completed.append((key, data))
            status, answer = normal(path, data, key)
            if path == "jobs/claim" and answer["attempt"]:
                # An eligible different provider would make an accidental
                # replay observable as an extra process, even before a prompt.
                fallback = dict(harness="codex", model="gpt-test")
                answer["attempt"].update(
                    bot="fixture", config=dict(harness="claude-code", runtime="claude", session="bot",
                                                model="demo-primary", fallback=fallback),
                    conversation={"id": "room", "kind": "chat"},
                    message={"id": "m1", "body": "save the result", "refs": {}},
                )
            return status, answer

        hub.handle = handle
        run(hub)
        receipt = hub.completions["a1"]
        assert starts == ["started:a1"] and completed == [("complete:a1", receipt)]
        assert receipt["outcome"] == "completed" and receipt["text"] == REPLY
        assert "fallback" not in receipt and "primary_limited" not in receipt
        events = list(hub.events["a1"].values())
        warnings = [item["payload"]["text"] for item in events if item["kind"] == "diagnostic"
                    and "Completed turn kept" in item["payload"].get("text", "")]
        assert len(warnings) == int(persistent)
        assert "fixture-internal-storage-detail" not in json.dumps([events, receipt])
        with closing(sqlite3.connect(storage)) as db:
            phase, body, ack = db.execute("SELECT phase,completion,ack FROM attempts WHERE id='a1'").fetchone()
            assert phase == "synced" and json.loads(body) == receipt and ack == receipt["last_seq"]
            attempts = db.execute("SELECT phase FROM save_faults").fetchall()
            assert attempts == [("running",)] * (2 if persistent else 1)
            records = db.execute("SELECT thread FROM sessions").fetchall()
            assert records == ([] if persistent else [(THREAD,)])
            cursor = db.execute("SELECT message FROM session_cursors WHERE thread=?", (THREAD,)).fetchone()
            assert cursor == (None if persistent else ("m1",))
        # Starting again with the same failed session index must not
        # synthesize another receipt or launch another provider.
        run(hub)
        assert starts == ["started:a1"] and completed == [("complete:a1", receipt)]
        assert (hub.root / "allocations").read_text().splitlines() == ["claude-code"]
        assert (hub.root / "delivered").read_text().splitlines() == ["received"]


if __name__ == "__main__":
    exercise(True)
    exercise(False)
    print("PASS completed result preserved across persistent and transient session save errors")
