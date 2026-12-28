"""A stale busy-lane claim must not consume a start slot indefinitely."""
from contextlib import closing
import json
import signal
import sqlite3
import subprocess
import threading
import time

from admission import enable_drain
from integration import API, RUNNER, fixture, in_flight


class CancelledGrant(API):
    def do_POST(self):
        try:
            super().do_POST()
        except (BrokenPipeError, ConnectionResetError):
            if self.path not in ("/api/v2/attempts/a1/start-place", "/api/v2/attempts/a2/start-place"):
                raise


def exercise(case):
    with fixture(["restart-barrier", "next", "independent"]) as hub:
        original = hub.handle
        hub.RequestHandlerClass = CancelledGrant
        resume = hub.root / "restart-resume"
        starts, posts, claims, replacements = [], [], [], []

        def release_if_ready():
            # Freeing the local place can race delivery of the asynchronous
            # return POST. Keep the first owner until both are observed.
            if replacements and posts and (case != "stop" or settled.is_set()):
                resume.touch()
        asking, settled = threading.Event(), threading.Event()
        if case == "drain":
            enable_drain(hub)

        def handle(path, data, key):
            now = time.monotonic()
            if path.endswith("/started"):
                starts.append(path.split("/")[1])
                if path == "attempts/a3/started" and case != "short":
                    assert "a1" not in hub.completions
                    replacements.append(now)
                    release_if_ready()
                if path == "attempts/a2/started":
                    assert "a1" in hub.completions
                    assert case == "short" or (case == "busy" and len(posts) == 3)
            if path.endswith("/start-place"):
                assert path == "attempts/a2/start-place"
                posts.append((data, now))
                if len(posts) == 1:
                    assert data == {"waiting": "pre-start requirements"}
                    assert not resume.exists() and "a2" not in starts
                    assert in_flight(hub.root) >= 2
                    release_if_ready()
                    return 200, {"reserved": False, "stop": case == "stop"}
                assert data == {} and "a1" in hub.completions
                if case == "drain":
                    asking.set()
                    assert settled.wait(1.8), "grant blocked shutdown"
                elif len(posts) == 2:
                    return 200, {"reserved": False, "waiting": "computer busy"}
                return 200, {"reserved": True}
            status, answer = original(path, data, key)
            if path == "runners/heartbeat":
                answer.update(start_places=True)
            if path == "jobs/claim" and answer["attempt"]:
                claims.append(now)
                answer["attempt"].update(start_reserved=True, start_reservation_seconds=180)
                if hub.claims == 2:
                    assert "bot1|main" in data["busy_lanes"]
                    answer["attempt"]["bot"] = "bot1"
                    if case == "short":
                        resume.touch()
            if path == "attempts/a2/complete":
                settled.set()
                if case == "stop":
                    assert "a1" not in hub.completions
                    release_if_ready()
            return status, answer

        hub.handle = handle
        with subprocess.Popen([RUNNER, "run"], **hub.options) as child:
            try:
                if case == "drain":
                    assert asking.wait(8)
                    child.send_signal(signal.SIGTERM)
                assert child.wait(timeout=12) == 0
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
        assert len(claims) == len(hub.completions) == 3 and settled.is_set()
        assert all(hub.completions[k]["outcome"] == "completed" for k in ("a1", "a3"))
        assert len(posts) == dict(short=0, busy=3, stop=1, drain=2)[case]
        wait_ms = round((posts[0][1] - claims[1]) * 1000, 2) if posts else None
        if posts:
            assert 1498 <= wait_ms < 4000, (case, wait_ms)
            assert len(replacements) == 1 and replacements[0] - claims[1] >= 1.498, case
        result = hub.completions["a2"]
        if case in ("stop", "drain"):
            assert starts == ["a1", "a3"] and result["outcome"] == "interrupted"
            assert bool(result.get("yielded")) == (case == "drain")
            if case == "drain":
                assert any(e["payload"].get("yielded") for e in hub.events["a2"].values())
        else:
            assert sorted(starts) == ["a1", "a2", "a3"] and result["outcome"] == "completed"
            assert hub.starts["a1"] == hub.starts["a2"]
        print("PASS preparation", case, "wait_ms", wait_ms, "posts", len(posts), flush=True)


def stop_grant(renewal):
    with fixture(["never send this prompt"]) as hub:
        hub.RequestHandlerClass = CancelledGrant
        enable_drain(hub)
        path = hub.root / "runner.json"
        config = json.loads(path.read_text())
        config["synthetic"]["observe_bridge"] = True
        path.write_text(json.dumps(config))
        peer = hub.root / "fake-provider"
        peer.write_text("""#!/usr/bin/python3
import sys
with open('allocated', 'a') as log:
    print('started', file=log)
if sys.stdin.readline():
    open('dispatched', 'x').close()
""")
        original = hub.handle
        asked, synced = threading.Event(), threading.Event()
        starts, grants, completions = [], [], []

        def handle(route, data, key):
            if route.endswith("/started"):
                starts.append(data)
                return 409, {"error": {"code": "start_wait"}}
            if route.endswith("/start-place"):
                grants.append(data)
                asked.set()
                assert synced.wait(1.8), "handback waited for the pending grant"
                return 200, {"reserved": True}
            status, answer = original(route, data, key)
            if route == "jobs/claim" and answer["attempt"]:
                answer["attempt"].update(start_reserved=renewal, start_reservation_seconds=180,
                                         config=dict(harness="codex"))
            if route.endswith("/complete"):
                completions.append(data)
                synced.set()
            return status, answer

        hub.handle = handle
        with subprocess.Popen([RUNNER, "run"], **hub.options) as child:
            try:
                assert asked.wait(6)
                child.send_signal(signal.SIGTERM)
                assert child.wait(timeout=5) == 0
            finally:
                if child.poll() is None:
                    child.kill()
                    child.wait()
        assert grants == ([{"harness_allocated": True}] if renewal else [{}])
        assert len(starts) == int(renewal) and all(x["harness_allocated"] for x in starts)
        assert not (hub.root / "dispatched").exists()
        allocated = hub.root / "allocated"
        assert allocated.exists() == renewal
        if renewal:
            assert allocated.read_text().splitlines() == ["started"]
        assert json.loads((hub.root / "drain-progress.json").read_text()) == {"running": 0, "handed_back": 1}
        assert len(completions) == 1
        result = completions[0]
        assert result["yielded"] and result["outcome"] == "interrupted"
        assert any(e["payload"].get("planned_drain") for e in hub.events["a1"].values())
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            phase, ack, body = db.execute("SELECT phase,ack,completion FROM attempts WHERE id='a1'").fetchone()
            assert phase == "synced" and ack == len(hub.events["a1"]) == result["last_seq"]
            assert json.loads(body) == result
        print("PASS handback with unanswered grant, allocated", int(renewal), flush=True)


for scenario in ("short", "busy", "stop", "drain"):
    exercise(scenario)
for renewed in (False, True):
    stop_grant(renewed)
