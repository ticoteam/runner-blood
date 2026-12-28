"""Live loopback tests for admission, retries and hand-back on shutdown."""
import json
import signal
import sqlite3
import subprocess
import threading
import time

from bridge import assert_descendant_stopped, with_descendant
from integration import fixture, run, RUNNER


def optional_fields():
    with fixture(["legacy"]) as hub:
        path = hub.root / "runner.json"
        config = json.loads(path.read_text())
        config["synthetic"] = {"device": {"uuid": "12345678-1234-1234-1234-123456789abc"}}
        path.write_text(json.dumps(config))
        original = hub.handle
        beats = []

        def handle(endpoint, data, key):
            if endpoint == "runners/heartbeat":
                beats.append(data)
                assert "compute" in data["readiness"]
                if len(beats) == 1:
                    assert len(data["device_id"]) == 64
                    return 422, {"error": {"code": "validation", "detail": "body.device_id: Extra inputs are not permitted"}}
                assert "device_id" not in data
                if len(beats) == 2:
                    assert "isolated" in data["readiness"]
                    return 422, {"error": {"detail": "body.readiness.StructuredReadiness.isolated: Extra inputs are not permitted; body.readiness.dict[constrained-str,bool].bots: Input should be a valid boolean"}}
                assert "isolated" not in data["readiness"]
                assert data["capabilities"] == beats[0]["capabilities"]
            return original(endpoint, data, key)

        hub.handle = handle
        run(hub)
        assert len(beats) == 3 and hub.completions["a1"]["text"] == "legacy"


def fallback():
    with fixture(["first", "second"]) as hub:
        original = hub.handle
        beats, claims = [], []

        def handle(path, data, key):
            if path == "runners/heartbeat":
                beats.append(data)
                if len(beats) == 1:
                    assert data["capabilities"][0] == "fresh_session_v1"
                    return 422, {"detail": "body.capabilities[0]: unsupported"}
                assert data["capabilities"] == beats[0]["capabilities"][1:]
                hub.heartbeat += 1
                return 200, {"turns_at_once": 2, "start_places": True}
            if path == "jobs/claim":
                claims.append((key, data))
                if len(claims) == 1:
                    assert data["start_places"] and data["busy_lanes"] == []
                    return 422, {"detail": "start_places: unsupported"}
                if len(claims) == 2:
                    assert data == {"busy_bots": [], "next_run": True}
                if len(claims) == 3:
                    assert data["busy_lanes"] == ["bot1|main"] and "start_places" not in data
                    return 422, {"detail": "busy_lanes: unsupported"}
                if len(claims) == 4:
                    assert data == {"busy_bots": ["bot1"], "next_run": True}
                if len(claims) > 4:
                    assert "busy_lanes" not in data
            return original(path, data, key)

        hub.handle = handle
        run(hub)
        assert len(beats) == 2 and len(claims) >= 4 and len(hub.completions) == 2


def pressure():
    for stop in (False, True):
        with fixture(["one"]) as hub:
            original = hub.handle
            waits = []

            def handle(path, data, key):
                if path == "jobs/claim":
                    status, answer = original(path, data, key)
                    if answer["attempt"]:
                        answer["attempt"].update(start_reserved=True, start_reservation_seconds=180,
                            fixture_pressure=[{"memory": 98}, {"memory": 82}, {"memory": 79}])
                    return status, answer
                if path.endswith("/start-place"):
                    assert not (hub.root / "launches").exists()
                    waits.append(data)
                    if len(waits) == 1:
                        return 422, {"error": {"detail": "waiting"}}
                    return 200, {"stop": stop, "reserved": not data}
                return original(path, data, key)

            hub.handle = handle
            run(hub)
            assert waits[:2] == [{"waiting": "computer busy: memory 98%"}, {"waiting": "pre-start requirements"}]
            if stop:
                assert len(waits) == 2 and not hub.starts
                assert hub.completions["a1"]["outcome"] == "interrupted"
            else:
                assert waits[2:] == [{"waiting": "computer busy: memory 82%"}, {}]
                assert hub.completions["a1"]["text"] == "one"


def people_first():
    with fixture(["wait", "routine", "person"]) as hub:
        original = hub.handle

        def handle(path, data, key):
            status, answer = original(path, data, key)
            if path == "runners/heartbeat":
                answer.update(turns_at_once=2, start_places=True)
            if path == "jobs/claim" and answer["attempt"]:
                attempt = answer["attempt"]
                attempt.update(start_reserved=True, start_reservation_seconds=180)
                if attempt["id"] == "a3":
                    attempt["message"]["from_actor"] = "human:test"
            if path == "attempts/a1/inputs" and "a3" in hub.completions:
                answer["stop"] = True
            return status, answer

        hub.handle = handle
        run(hub)
        assert list(hub.starts) == ["a1", "a3", "a2"]
        assert hub.completions["a3"]["outcome"] == "completed"
        assert "Current message from human:test\nperson" in hub.completions["a3"]["text"].split("\n\n")
        assert hub.completions["a1"]["outcome"] == "interrupted"


def wait():
    with fixture(["waited", "fast"]) as hub:
        original = hub.handle
        attempts, grants = [], []

        def handle(path, data, key):
            if path == "jobs/claim":
                status, reply = original(path, data, key)
                if reply["attempt"]:
                    reply["attempt"].update(start_reserved=True, start_reservation_seconds=30)
                return status, reply
            if path.endswith("/start-place"):
                assert path == "attempts/a1/start-place"
                grants.append(path)
                return 200, {"reserved": len(grants) > 1}
            if path == "attempts/a1/started":
                attempts.append((key, data, time.monotonic()))
                if len(attempts) == 1:
                    return 409, {"code": "start_wait"}
                assert list(hub.completions) == ["a2"]
                if len(attempts) == 2:
                    return 503, {}
                hub.starts["a1"] = data["thread_id"]
                return 200, {}
            return original(path, data, key)

        hub.handle = handle
        run(hub)
        assert [a[0] for a in attempts] == ["started:a1", "started:a1:1", "started:a1:1"]
        assert attempts[2][1] == attempts[0][1] == attempts[1][1]
        assert attempts[1][2] - attempts[0][2] >= 1.95 and len(grants) == 2
        assert [c["text"] for c in hub.completions.values()] == ["fast", "waited"]


def enable_drain(hub):
    path = hub.root / "runner.json"
    config = json.loads(path.read_text())
    config.setdefault("synthetic", {})["drain_on_stop"] = True
    path.write_text(json.dumps(config))


def stop_signals():
    for drain, first, second in [
        (False, signal.SIGINT, None),
        (False, signal.SIGTERM, None),
        (True, signal.SIGINT, None),
        (True, signal.SIGTERM, signal.SIGTERM),
        (True, signal.SIGTERM, signal.SIGINT),
    ]:
        with fixture(["wait"]) as hub:
            if drain:
                enable_drain(hub)
            with_descendant(hub.root)
            original = hub.handle
            draining = threading.Event()
            continued = threading.Event()

            def handle(path, data, key):
                if path == "attempts/a1/inputs" and draining.is_set():
                    continued.set()
                return original(path, data, key)

            hub.handle = handle
            with subprocess.Popen([RUNNER, "run"], **hub.options) as child:
                try:
                    # The provider records launch after its descendant holds
                    # the lock, so a clean exit must release the entire group.
                    deadline = time.monotonic() + 6
                    while not (hub.root / "launches").exists():
                        assert child.poll() is None and time.monotonic() < deadline
                        time.sleep(0.01)
                    child.send_signal(first)
                    if second is not None:
                        draining.set()
                        assert continued.wait(4), "a draining turn stopped polling inputs"
                        assert child.poll() is None
                        child.send_signal(second)
                    assert child.wait(timeout=3) == 0
                finally:
                    if child.poll() is None:
                        child.kill()
                        child.wait()
            assert_descendant_stopped(hub.root)
            assert not hub.completions
            with sqlite3.connect(hub.root / "runner.sqlite") as db:
                assert db.execute("SELECT phase FROM attempts").fetchall() == [("running",)]


def replay(draining):
    with fixture(["one"]) as hub:
        if draining:
            enable_drain(hub)
        original = hub.handle
        posts, grants = [], []
        first = threading.Event()

        def handle(path, data, key):
            if path == "jobs/claim":
                posts.append((key, data))
                if len(posts) == 1:
                    first.set()
                    return 503, {}
                if len(posts) == 2:
                    status, reply = original(path, data, key)
                    reply["attempt"].update(start_reserved=True, start_reservation_seconds=30)
                    return status, reply
                if len(posts) == 3:
                    # Duplicate after settlement must not reopen the saved attempt.
                    return 200, {"attempt": {"id": "a1", "bot": "bot1"}}
            if path.endswith("/start-place"):
                grants.append(path)
                return 200, {"reserved": True}
            return original(path, data, key)

        hub.handle = handle
        with subprocess.Popen([RUNNER, "run"], **hub.options) as child:
            assert first.wait(5)
            if draining:
                child.send_signal(signal.SIGTERM)
            assert child.wait(timeout=12) == 0
        assert posts[0] == posts[1]
        if draining:
            assert len(posts) == 2 and not grants and not hub.starts
            assert hub.completions["a1"]["outcome"] == "interrupted"
        else:
            assert len(grants) == 1 and len(hub.completions) == 1
            assert (hub.root / "launches").read_text().splitlines() == ["started"]


def input_recovery():
    with fixture(["wait"], "steer") as hub:
        original = hub.handle

        def handle(path, data, key):
            status, reply = original(path, data, key)
            if path.endswith("/inputs/m1/ack") and len(hub.acks) == 1:
                with sqlite3.connect(hub.root / "runner.sqlite") as db:
                    assert db.execute("SELECT phase FROM inputs").fetchone() == ("accepted",)
                return 503, {}
            if path.endswith("/complete"):
                assert len(hub.acks) == 2
            return status, reply

        hub.handle = handle
        run(hub)
        assert hub.acks == ["input-ack:a1:m1"] * 2 and hub.completions["a1"]["text"] == "continued"


if __name__ == "__main__":
    pressure()
    people_first()
    optional_fields()
    fallback()
    wait()
    replay(False)
    replay(True)
    stop_signals()
    input_recovery()
    print("PASS capability rollback, lane claims, wait, lost replies, drain, stop signals and input retry")
