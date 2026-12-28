"""Observe start-place traffic while the hosted test build is blocked before Git add."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

sys.dont_write_bytecode = True
assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
from integration import API, RUNNER, fixture, in_flight, run  # noqa: E402

assert RUNNER == Path(os.environ["RUNNER_TEMP"]).resolve(strict=True) / "edited"
REPO = "fixture/project"
WAIT = {"waiting": "pre-start requirements"}


def exercise(case):
    with fixture(["checkout"]) as hub:
        root = hub.root
        (root / ".checkout-grace").touch(exist_ok=False)
        gate = root / "before-add"
        release = root / "allow-add"
        leaving = root / "leaving-add-gate"
        proof = root / "tasks/.checkout-state/a1/fixture__project.json"
        checkout = root / "tasks/a1/fixture__project"
        launches = checkout / "launches"
        if case == "immediate":
            release.touch(exist_ok=False)

        normal = hub.handle
        claimed, posts, starts, completions = [], [], [], []

        class GateAPI(API):
            def do_POST(self):
                super().do_POST()
                if self.path == "/api/v2/attempts/a1/start-place" and not release.exists():
                    # Send the return response before unblocking the child process.
                    self.wfile.flush()
                    release.touch(exist_ok=False)

        hub.RequestHandlerClass = GateAPI

        def state():
            return json.loads(proof.read_text())

        def checked_out():
            assert (checkout / ".git").is_file() and (checkout / "fixture.txt").is_file()
            assert state()["checkout_state"] == "ready"

        def handle(path, data, key):
            now = time.monotonic_ns()
            if path == "attempts/a1/start-place":
                posts.append((data, now))
                assert not starts and not launches.exists() and not (root / "launches").exists()
                if len(posts) == 1:
                    assert case != "immediate" and data == WAIT
                    assert gate.is_file() and not release.exists() and not leaving.exists()
                    assert not checkout.exists() and state()["checkout_state"] == "initializing"
                    assert not state().get("granted") and in_flight(root) == 1
                    if case == "refused":
                        return 409, {"error": {"code": "start_refused"}}
                    return 200, {"reserved": False}
                assert case == "slow" and len(posts) == 2 and data == {}
                assert leaving.is_file()
                checked_out()
                assert state()["granted"] and state()["turn_grant"]
                return 200, {"reserved": True}
            if path == "attempts/a1/started":
                starts.append(now)
                assert case != "refused" and len(starts) == 1
                assert len(posts) == (2 if case == "slow" else 0)
                assert leaving.is_file() and not launches.exists()
                checked_out()
                assert state()["granted"] and state()["turn_grant"]
            if path == "attempts/a1/complete":
                checked_out()
                completions.append(now)
            status, answer = normal(path, data, key)
            if path == "runners/assignments":
                answer.append(dict(bot="bot1", runner_id="test", fixture_repository=REPO,
                                   generation=7, config=dict(harness="pi")))
            if path == "runners/heartbeat":
                answer["start_places"] = True
            if path == "jobs/claim" and answer["attempt"]:
                claimed.append(now)
                answer["attempt"].update(fixture_repository=REPO, start_reserved=True,
                                         start_reservation_seconds=180)
            return status, answer

        hub.handle = handle
        run(hub)
        assert len(claimed) == len(completions) == len(hub.completions) == 1
        assert len(posts) == dict(immediate=0, slow=2, refused=1)[case]
        before = int(gate.read_text())
        after = int(leaving.read_text())
        assert claimed[0] < before <= after < completions[0]
        wait_ms = None
        stall_ms = None
        if posts:
            wait_ms = (posts[0][1] - claimed[0]) / 1e6
            stall_ms = (posts[0][1] - before) / 1e6
            # The grace clock starts before checkout validation and the
            # synchronous marker subprocess. Budget up to 0.5s for those.
            assert 1498 <= wait_ms < 4000, (case, wait_ms)
            assert 1000 <= stall_ms < 4000 and before < posts[0][1] < after, (case, stall_ms)
        checked_out()
        assert not state()["granted"] and not state()["turn_grant"]
        assert not (root / "launches").exists()
        result = hub.completions["a1"]
        if case == "refused":
            assert not starts and not hub.starts and not launches.exists()
            assert result["outcome"] == "interrupted"
        else:
            assert len(starts) == 1 and starts[0] > after and list(hub.starts) == ["a1"]
            if posts:
                assert after < posts[1][1] < starts[0]
            assert launches.read_text().splitlines() == ["started"]
            assert result["outcome"] == "completed"
        with closing(sqlite3.connect(root / "runner.sqlite")) as db:
            phase, body = db.execute("SELECT phase,completion FROM attempts WHERE id='a1'").fetchone()
        assert phase == "synced" and json.loads(body) == result
        print("PASS checkout grace", case, "claim_to_wait_ms", wait_ms, "gate_to_wait_ms", stall_ms,
              "posts", len(posts), "starts", len(starts), "completions", len(completions), flush=True)


for scenario in ("immediate", "slow", "refused"):
    exercise(scenario)
