"""A stale busy-lane claim must not consume a start slot indefinitely."""
import signal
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
            if self.path != "/api/v2/attempts/a2/start-place":
                raise


def exercise(case):
    with fixture(["restart-barrier", "next", "independent"]) as hub:
        original = hub.handle
        hub.RequestHandlerClass = CancelledGrant
        resume = hub.root / "restart-resume"
        starts, posts, claims = [], [], []
        asking, settled = threading.Event(), threading.Event()
        if case == "drain":
            enable_drain(hub)

        def handle(path, data, key):
            now = time.monotonic()
            if path.endswith("/started"):
                starts.append(path.split("/")[1])
                if path == "attempts/a3/started" and case != "short":
                    assert posts and "a1" not in hub.completions
                    if case != "stop":
                        resume.touch()
                if path == "attempts/a2/started":
                    assert "a1" in hub.completions
                    assert case == "short" or (case == "busy" and len(posts) == 3)
            if path.endswith("/start-place"):
                assert path == "attempts/a2/start-place"
                posts.append((data, now))
                if len(posts) == 1:
                    assert data == {"waiting": "pre-start requirements"}
                    assert not resume.exists() and starts == ["a1"]
                    assert in_flight(hub.root) == 3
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
                    resume.touch()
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


for scenario in ("short", "busy", "stop", "drain"):
    exercise(scenario)
