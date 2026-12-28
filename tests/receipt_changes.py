#!/usr/bin/python3
"""Change the hub's accepted receipt fields while a limited Codex turn is open.

Run with the runner binary as the only argument. The runner also launches a
copy of this file as its synthetic Codex peer.
"""
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import time

THREAD = "th-receipt-changes"
TURN = "turn-receipt-changes"


def peer():
    root = Path(__file__).resolve().parent
    assert os.environ["TICO_SYNTHETIC"] == "1" and (root / ".synthetic").is_file()

    def send(**frame):
        print(json.dumps(frame), flush=True)

    for line in sys.stdin:
        frame = json.loads(line)
        method = frame["method"]
        if method == "initialized":
            continue
        if method == "initialize":
            send(id=frame["id"], result={})
        elif method == "thread/start":
            send(id=frame["id"], result=dict(thread=dict(id=THREAD)))
        else:
            assert method == "turn/start" and frame["params"]["threadId"] == THREAD
            with (root / "prompts").open("a") as out:
                print("prompt", file=out)
            send(id=frame["id"], result=dict(turn=dict(id=TURN)))
            send(method="turn/started", params=dict(threadId=THREAD, turn=dict(id=TURN)))
            window = dict(usedPercent=100, windowDurationMins=300, resetsAt=int((root / "reset").read_text()))
            send(method="account/rateLimits/updated", params=dict(rateLimits=dict(
                limitId="codex", planType="pro", primary=window)))
            (root / "opened").touch()
            deadline = time.monotonic() + 20
            while not (root / "finish").exists():
                assert time.monotonic() < deadline, "turn was never released"
                time.sleep(0.01)
            send(method="turn/completed", params=dict(threadId=THREAD, turn=dict(
                id=TURN, status="failed", error=dict(message="synthetic plan exhausted",
                                                     codexErrorInfo="usageLimitExceeded"))))


if __name__ == "__main__" and sys.argv[1:3] == ["codex", "app-server"]:
    peer()
    sys.exit()

from contextlib import closing  # noqa: E402
import sqlite3  # noqa: E402
import subprocess  # noqa: E402
import threading  # noqa: E402

sys.dont_write_bytecode = True
import integration  # noqa: E402

integration.FAKE = Path(__file__).resolve()


def takes(**features):
    return 200, dict(version="0.5.4", features=features)


ON = takes(limit_resets_at=True, run_failure=True)
OFF = takes(limit_resets_at=False, run_failure=False)
RESET = takes(limit_resets_at=True)
FAILURE = takes(run_failure=True)
INEXACT = takes(limit_resets_at=1, run_failure="true")
BARE = 200, dict(version="0.5.4")
MISSING, REFUSED, BUSY = (404, {}), (405, {}), (503, {})


class Discovery:
    """Serve one reply at a time and tell when the runner has applied it."""

    def __init__(self, reply):
        self.changed = threading.Condition()
        self.reply, self.asked, self.total = reply, 0, 0

    def answer(self):
        with self.changed:
            self.asked += 1
            self.total += 1
            self.changed.notify_all()
            return self.reply

    def serve(self, reply):
        with self.changed:
            self.reply, self.asked = reply, 0

    def applied(self):
        # Only one discovery can be in flight. A second request proves
        # the first has settled.
        return self.asked >= 2

    def settle(self, reply):
        self.serve(reply)
        with self.changed:
            assert self.changed.wait_for(self.applied, 10), "the runner stopped asking"


def until(child, ready, what):
    deadline = time.monotonic() + 15
    while not ready():
        assert child.poll() is None, f"runner exited before {what}"
        assert time.monotonic() < deadline, f"timed out before {what}"
        time.sleep(0.01)


def check(name, first, during, later, *, reset, failure, restart=False, default_interval=False, stall=False):
    with integration.fixture(["exhausted"], "resume") as hub:
        config = dict(harness="codex", runtime="codex", model="synthetic-primary",
                      billing="subscription", fallback=dict(off=True))
        synthetic = dict(follow=True) if default_interval else dict(follow=True, follow_ms=50)
        path = hub.root / "runner.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), synthetic=synthetic)))
        at = int(time.time()) + 3600
        (hub.root / "reset").write_text(str(at))
        hub.completion_bytes = []
        discovery = Discovery(first)
        accept = threading.Event()
        blocked, release = threading.Event(), threading.Event()
        original = hub.handle

        def handle(route, data, key):
            if route == f"runners/desired?kind={integration.KIND}":
                if stall and (hub.root / "opened").exists() and not release.is_set():
                    assert not blocked.is_set(), "overlapping discovery requests"
                    blocked.set()
                    assert release.wait(5), "discovery gate was never released"
                return discovery.answer()
            if route == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=config)]
            if route == "jobs/claim":
                assert discovery.total, "claimed before asking for the accepted fields"
            if route == "attempts/a1/complete":
                if len(hub.completion_bytes) == 1:
                    discovery.serve(later)
                if not accept.is_set():
                    return 503, {}
            status, answer = original(route, data, key)
            if route == "jobs/claim" and answer["attempt"]:
                answer["attempt"].update(config=config, conversation=dict(id="room", kind="chat"))
            return status, answer

        hub.handle = handle
        quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        copies = hub.completion_bytes
        with subprocess.Popen([integration.RUNNER, "run"], **hub.options, **quiet) as child:
            try:
                until(child, (hub.root / "opened").exists, "the limited turn opened")
                assert not copies
                if default_interval:
                    for reply in during:
                        discovery.serve(reply)
                    time.sleep(1.5)
                else:
                    for reply in during:
                        discovery.settle(reply)
                assert not copies, "completed before the provider ended"
                if stall:
                    until(child, blocked.is_set, "a pending discovery while the turn was open")
                    started = time.monotonic()
                (hub.root / "finish").touch()
                if stall:
                    until(child, lambda: bool(copies), "a completion during the unanswered discovery")
                    elapsed = time.monotonic() - started
                    release.set()
                    assert elapsed < 1.75, "completion waited for the two-second HTTP timeout"
                    print(f"First completion arrived during discovery after {elapsed:.3f}s", flush=True)
                # The first copy changes the discovery reply again.
                until(child, lambda: len(copies) >= 2, "the result was sent again")
                if default_interval:
                    assert discovery.total == 1, "default discovery interval changed"
                else:
                    until(child, discovery.applied, "the later fields were taken")
                if restart:
                    assert not hub.errors, hub.errors
                    child.kill()
                    child.wait()
                    # The kill can cut off a poll that was being answered.
                    time.sleep(0.2)
                    hub.errors.clear()
                    seen, sent = discovery.total, len(copies)
                    accept.set()
                    integration.run(hub)
                    assert discovery.total > seen and len(copies) > sent
                else:
                    # The next copy leaves after the later fields were taken.
                    sent = len(copies)
                    accept.set()
                    until_sent = time.monotonic() + 15
                    while len(copies) == sent:
                        assert time.monotonic() < until_sent, "the settled result never arrived"
                        time.sleep(0.01)
                    assert child.wait(timeout=15) == 0
            finally:
                release.set()
                if child.poll() is None:
                    child.kill()
        assert not hub.errors, hub.errors
        assert (hub.root / "prompts").read_text().splitlines() == ["prompt"]
        assert len(copies) >= 3 and set(copies) == {copies[0]}, f"{name}: replay changed"
        key, payload = copies[0]
        receipt = json.loads(payload)
        assert key == "complete:a1" and list(hub.completions) == ["a1"]
        assert hub.completions["a1"] == receipt
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            phase, saved = db.execute("SELECT phase,completion FROM attempts WHERE id='a1'").fetchone()
        assert phase == "synced" and json.loads(saved) == receipt
        assert receipt["outcome"] == "failed" and receipt["limited"] is True
        assert "retryable" not in receipt and "fallback" not in receipt
        assert ("limit_resets_at" in receipt) == reset, f"{name}: limit_resets_at"
        if reset:
            stamp = datetime.fromisoformat(receipt["limit_resets_at"].replace("Z", "+00:00"))
            assert stamp.tzinfo and stamp.timestamp() == at, f"{name}: wrong reset"
        assert ("failure" in receipt) == failure, f"{name}: failure"
        if failure:
            assert receipt["failure"] == dict(kind="usage_limit", code="api_error_429")
        print("PASS", name, flush=True)


def main():
    both, neither = dict(reset=True, failure=True), dict(reset=False, failure=False)
    check("finish during unanswered discovery", ON, [], OFF, stall=True, **both)
    check("large accepted reply", OFF, [(200, dict(ON[1], padding="x" * 80000))], OFF, **both)
    check("enabled then disabled", ON, [OFF], ON, **neither)
    check("disabled then enabled", OFF, [ON], OFF, **both)
    check("enabled, disabled, enabled", ON, [OFF, ON], OFF, **both)
    check("fields change independently, reset to failure", RESET, [FAILURE], ON, reset=False, failure=True)
    check("fields change independently, failure to reset", FAILURE, [RESET], ON, reset=True, failure=False)
    check("a reply without features withdraws them", ON, [BARE], ON, **neither)
    check("only an exact true enables a field", ON, [INEXACT], ON, **neither)
    # A blip keeps the last answer, whichever way it went.
    check("503 after enabled", ON, [BUSY], OFF, **both)
    check("503 after disabled", OFF, [BUSY], ON, **neither)
    check("503 then disabled", ON, [BUSY, OFF], ON, **neither)
    check("503 then enabled", OFF, [BUSY, ON], OFF, **both)
    check("503 before any answer", BUSY, [BUSY], ON, **neither)
    # A route that was never there offers nothing. One that disappears after
    # an answer withdraws only the desired release.
    for status, gone in ((404, MISSING), (405, REFUSED)):
        check(f"{status} from a server without discovery", gone, [gone], gone, **neither)
        check(f"{status} after enabled", ON, [gone], OFF, **both)
        check(f"{status} after disabled", OFF, [gone], ON, **neither)
        check(f"{status} then disabled", ON, [gone, OFF], ON, **neither)
    check("restart after enabled", OFF, [ON], OFF, restart=True, **both)
    check("restart after disabled", ON, [OFF], ON, restart=True, **neither)
    check("default interval", ON, [OFF], OFF, default_interval=True, **both)


if __name__ == "__main__":
    main()
