"""Loopback admission refusals. No payment operations or credential material."""
from contextlib import closing
import fcntl
import json
import sqlite3

from integration import fixture, in_flight, run


def stored(hub, aid):
    with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
        return db.execute("SELECT phase, completion, ack FROM attempts WHERE id=?", (aid,)).fetchone()


def returned_before_spawn():
    with fixture(["returned", "next"]) as hub:
        normal = hub.handle
        traffic = []
        duplicate = []
        launches = hub.root / "launches"

        def handle(path, data, key):
            if path.startswith("attempts/a1/"):
                traffic.append((path, key))
                if path == "attempts/a1/started":
                    assert stored(hub, "a1") == ("claimed", None, 0)
                    assert not launches.exists() and "harness_allocated" not in data
                    return 409, {"error": {"code": "payer_wait", "detail": "fixture unavailable"}}
            if path == "attempts/a2/started":
                assert stored(hub, "a1") == ("historical", None, 0)
            status, answer = normal(path, data, key)
            if path == "runners/heartbeat":
                answer.update(turns_at_once=1, start_places=True)
            if path == "jobs/claim" and answer["attempt"]:
                turn = answer["attempt"]
                turn.update(bot="same", start_reserved=True, start_reservation_seconds=180)
                if turn["id"] == "a1":
                    turn.update(config=dict(runtime="claude", harness="claude-code"),
                                attempt_credential_required=True)
                    duplicate.append(dict(turn))
            return status, answer

        hub.handle = handle
        run(hub)
        assert traffic == [("attempts/a1/started", "started:a1")]
        assert stored(hub, "a1") == ("historical", None, 0)
        assert set(hub.completions) == set(hub.starts) == {"a2"}
        assert hub.completions["a2"]["text"] == "next"
        assert launches.read_text().splitlines() == ["started"]
        assert in_flight(hub.root) == 0

        # A fresh process receives the same delivery ID. Neither startup
        # recovery nor the duplicate should submit another request for it.
        def replay(path, data, key):
            if path == "jobs/claim" and duplicate:
                return 200, {"attempt": duplicate.pop()}
            return handle(path, data, key)

        hub.handle = replay
        run(hub)
        assert not duplicate and traffic == [("attempts/a1/started", "started:a1")]
        assert stored(hub, "a1") == ("historical", None, 0)
        assert launches.read_text().splitlines() == ["started"]
        assert set(hub.completions) == {"a2"} and in_flight(hub.root) == 0


def returned_after_allocation():
    with fixture(["allocated"]) as hub:
        normal = hub.handle
        requests = []
        starts = []
        held = hub.root / "held"
        marker = hub.root / "allocated"
        unexpected = hub.root / "frame"
        (hub.root / "fake-provider").write_text("""#!/usr/bin/python3
import fcntl
import os
import sys
from pathlib import Path

assert os.environ["TICO_SYNTHETIC"] == "1" and sys.argv[1] == "codex"
with open("held", "x") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    Path("allocated").touch()
    if sys.stdin.buffer.read(1):
        Path("frame").touch()
""")

        def handle(path, data, key):
            if path.startswith("attempts/a1/"):
                requests.append(path)
            if path == "attempts/a1/started":
                assert data.get("harness_allocated") is True
                starts.append((key, data))
                if len(starts) == 1:
                    return 503, {"error": {"code": "payer_wait"}}
                assert marker.exists() and not unexpected.exists()
                assert stored(hub, "a1") == ("claimed", None, 0)
                with held.open() as lock:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        pass
                    else:
                        raise AssertionError("fixture provider exited before the refusal")
                return 409, {"error": {"code": "payer_wait"}}
            status, answer = normal(path, data, key)
            if path == "jobs/claim" and answer["attempt"]:
                answer["attempt"].update(config=dict(harness="codex"), start_reserved=True,
                                         start_reservation_seconds=180)
            return status, answer

        hub.handle = handle
        run(hub)
        assert requests == ["attempts/a1/skills", "attempts/a1/started", "attempts/a1/started"]
        assert len(starts) == 2 and starts[0] == starts[1] and starts[0][0] == "started:a1"
        assert not unexpected.exists() and not hub.completions
        with held.open() as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert stored(hub, "a1") == ("historical", None, 0)
        run(hub)
        assert stored(hub, "a1") == ("historical", None, 0)
        assert len(requests) == 3 and not hub.completions


def ordinary_refusal():
    # Only the error code is authoritative. Detail text must not trigger
    # the returned-delivery path.
    with fixture(["refused"]) as hub:
        normal = hub.handle
        traffic = []

        def handle(path, data, key):
            if path == "attempts/a1/started":
                traffic.append(key)
                return 409, {"error": {"code": "refuse_start", "detail": "payer_wait"}}
            if path == "attempts/a1/complete":
                traffic.append(key)
            return normal(path, data, key)

        hub.handle = handle
        run(hub)
        assert traffic == ["started:a1", "complete:a1"]
        phase, body, _ = stored(hub, "a1")
        assert phase == "synced" and json.loads(body) == hub.completions["a1"]
        assert hub.completions["a1"]["outcome"] == "interrupted"
        assert not (hub.root / "launches").exists()


if __name__ == "__main__":
    returned_before_spawn()
    returned_after_allocation()
    ordinary_refusal()
    print("PASS returned start, durable duplicate suppression, preallocated process cleanup and refusal control")
