"""Exercise settlement boundaries over a real loopback hub and SQLite."""
from contextlib import closing
import json
import sqlite3
import threading

from integration import fixture, run


def refusal():
    with fixture(["one", "two", "three"]) as hub:
        normal = hub.handle
        originals, explanations = {}, {}
        codes = {"a1": "escape", "a2": "privacy", "a3": "stale_lease"}

        def handle(path, data, key):
            if path.endswith("/complete"):
                aid = path.split("/")[1]
                if key == f"complete:{aid}:refused":
                    assert explanations.setdefault(aid, data) == data
                    return 200, {}
                assert key == f"complete:{aid}" and aid not in originals
                originals[aid] = data
                return 409, {"error": {"code": codes[aid], "detail": "synthetic refusal"}}
            status, body = normal(path, data, key)
            if path == "jobs/claim" and body["attempt"]:
                a = body["attempt"]
                a["message"]["id"] = "msg-" + a["id"]
                a["fixture_background"] = {"late": True, "text": "ok", "asked": ["synthetic-private"]}
            return status, body

        hub.handle = handle
        run(hub)
        run(hub)
        assert set(originals) == set(codes) and set(explanations) == {"a1", "a2"}
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            for aid, phase, saved in db.execute("SELECT id,phase,completion FROM attempts"):
                assert phase == "historical" and json.loads(saved) == originals[aid]
                assert originals[aid]["outcome"] == "completed"
                if aid in explanations:
                    assert explanations[aid] == dict(originals[aid], outcome="failed",
                        text="The hub refused this turn's reply: synthetic refusal")
            assert not db.execute("SELECT 1 FROM session_cursors WHERE message LIKE 'msg-%'").fetchall()


def recovery():
    with fixture() as hub:
        run(hub)
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            db.executemany("INSERT INTO attempts(id,payload,phase) VALUES (?, '{}', 'running')",
                           [("pending",), ("other",)])
            db.commit()
        hub.pending.append("fresh")
        normal = hub.handle
        attempts = []

        def handle(path, data, key):
            if path == "attempts/pending/complete":
                attempts.append(data)
                if "a1" not in hub.completions:
                    return 503, {}
            return normal(path, data, key)

        hub.handle = handle
        run(hub)
        assert len(attempts) >= 2 and all(row == attempts[0] for row in attempts)
        assert list(hub.completions) == ["other", "a1", "pending"]
        assert hub.completions["a1"]["text"] == "fresh"
        assert hub.completions["pending"]["outcome"] == "interrupted"


def final_lease():
    with fixture(["first", "second"]) as hub:
        normal = hub.handle
        renewed = set()

        def handle(path, data, key):
            if path.endswith("/renew"):
                aid = path.split("/")[1]
                with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
                    assert db.execute("SELECT phase FROM attempts WHERE id=?", (aid,)).fetchone() == ("uploading",)
                renewed.add(aid)
                if aid == "a2":
                    return 409, {"code": "stale_lease"}
            if path.endswith("/events") and path.split("/")[1] not in renewed:
                return 503, {}
            return normal(path, data, key)

        hub.handle = handle
        run(hub)
        assert renewed == {"a1", "a2"} and list(hub.completions) == ["a1"]
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            assert dict(db.execute("SELECT id,phase FROM attempts")) == {"a1": "synced", "a2": "historical"}


def concurrent_inputs():
    with fixture(["wait", "wait"]) as hub:
        normal = hub.handle
        observed = {aid: threading.Event() for aid in ("a1", "a2")}

        def handle(path, data, key):
            if path.endswith("/inputs"):
                aid = path.split("/")[1]
                observed[aid].set()
                other = "a2" if aid == "a1" else "a1"
                assert observed[other].wait(1.8), "input requests serialized"
                return 200, {"stop": True}
            return normal(path, data, key)

        hub.handle = handle
        run(hub)
        assert set(hub.completions) == set(observed)
        assert all(row["outcome"] == "interrupted" for row in hub.completions.values())


def settlement():
    for scenario in refusal, recovery, concurrent_inputs, final_lease:
        scenario()
        print("PASS", scenario.__name__, flush=True)
