#!/usr/bin/python3
"""Change the hub's accepted receipt fields while a limited Codex turn is open,
then report the resets a Claude login's earlier turns left behind and the ones
Codex names only in its refusal.

Run with the runner binary as the only argument. The runner also launches a
copy of this file as its synthetic Codex or Claude peer.
"""
from datetime import datetime, timedelta, timezone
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
            if (root / "reset").exists():
                window = dict(usedPercent=100, windowDurationMins=300, resetsAt=int((root / "reset").read_text()))
                send(method="account/rateLimits/updated", params=dict(rateLimits=dict(
                    limitId="codex", planType="pro", primary=window)))
            said = root / "refusal"
            refusal = said.read_text() if said.exists() else "synthetic plan exhausted"
            (root / "opened").touch()
            deadline = time.monotonic() + 20
            while not (root / "finish").exists():
                assert time.monotonic() < deadline, "turn was never released"
                time.sleep(0.01)
            send(method="turn/completed", params=dict(threadId=THREAD, turn=dict(
                id=TURN, status="failed", error=dict(message=refusal,
                                                     codexErrorInfo="usageLimitExceeded"))))


def claude_peer():
    """Play one scripted turn per prompt. Limits and windows are fixture data."""
    root = Path(__file__).resolve().parent
    assert os.environ["TICO_SYNTHETIC"] == "1" and (root / ".synthetic").is_file()
    flags = sys.argv[2:]
    session = flags[flags.index("--resume" if "--resume" in flags else "--session-id") + 1]
    for line in sys.stdin:
        frame = json.loads(line)
        assert frame["type"] == "user"
        with (root / "prompts").open("a") as out:
            print("prompt", file=out)
        played = len((root / "prompts").read_text().splitlines())
        turn = json.loads((root / "turns").read_text())[played - 1]
        rows = [dict(type="system", subtype="init", session_id=session),
                dict(type="user", uuid=frame["uuid"], message=frame["message"], isReplay=True, session_id=session)]
        rows += [dict(type="rate_limit_event", rate_limit_info=info) for info in turn["windows"]]
        if turn["error"]:
            rows.append(dict(type="result", subtype="success", is_error=True, terminal_reason="api_error",
                             api_error_status=429, result=turn["error"]))
        else:
            rows.append(dict(type="result", subtype="success", result="done", stop_reason="end_turn"))
        # One write, so a reading and the refusal after it can share a read.
        sys.stdout.write("".join(json.dumps(row) + "\n" for row in rows))
        sys.stdout.flush()


if __name__ == "__main__" and sys.argv[1:3] == ["codex", "app-server"]:
    peer()
    sys.exit()
if __name__ == "__main__" and sys.argv[1:2] == ["claude-code"]:
    claude_peer()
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


CLAUDE = dict(harness="claude-code", runtime="claude", model="synthetic-primary",
              billing="subscription", fallback=dict(off=True))
SPENT = "Claude usage limit reached"
HOUR = 3600


def window(name, used, ahead, status="allowed"):
    """A Claude reading. `ahead` is made absolute when its case starts."""
    return dict(rateLimitType=name, utilization=used, resetsAt=ahead, status=status)


def remembered(name, before, now=(), *, expect=None, error=SPENT, first=CLAUDE, second=CLAUDE,
               features=ON, prompts=2, resend=False):
    """A completed turn leaves readings behind. The next one hits its limit."""
    with integration.fixture(["earlier", "limited"], "resume") as hub:
        path = hub.root / "runner.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), synthetic=dict(follow=True))))
        started = int(time.time())
        turns = [dict(windows=[dict(row, resetsAt=started + row["resetsAt"]) for row in rows], error=text)
                 for rows, text in ((before, ""), (now, error))]
        (hub.root / "turns").write_text(json.dumps(turns))
        hub.completion_bytes = []
        original, refusals = hub.handle, []

        def handle(route, data, key):
            if route == f"runners/desired?kind={integration.KIND}":
                return features
            if route == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=first)]
            if route == "attempts/a2/complete" and resend and not refusals:
                refusals.append(key)
                return 503, {}
            status, answer = original(route, data, key)
            if route == "jobs/claim" and answer["attempt"]:
                answer["attempt"].update(config=first if hub.claims == 1 else second,
                                         conversation=dict(id="room", kind="chat"))
            return status, answer

        hub.handle = handle
        integration.run(hub)
        finished = time.time()
        assert list(hub.completions) == ["a1", "a2"], f"{name}: completions"
        assert (hub.root / "prompts").read_text().splitlines() == ["prompt"] * prompts, f"{name}: prompts"
        earlier, receipt = hub.completions["a1"], hub.completions["a2"]
        # Spent windows alone say nothing about a turn that completed.
        assert earlier["outcome"] == "completed", f"{name}: earlier turn"
        assert not {"limited", "limit_resets_at", "failure"} & set(earlier), f"{name}: earlier fields"
        assert receipt["outcome"] == "failed" and receipt["limited"] is True, f"{name}: limit"
        assert "retryable" not in receipt, f"{name}: retryable"
        assert bool(receipt.get("primary_held")) == ("primary_held" in second), f"{name}: hold"
        assert receipt.get("fallback") == ("claude" if second["harness"] == "codex" else None), f"{name}: fallback"
        if prompts == 2 and features is ON:
            assert receipt["failure"] == dict(kind="usage_limit", code="api_error_429", retryable=True), name
        else:
            assert "failure" not in receipt, f"{name}: failure"
        assert ("limit_resets_at" in receipt) == (expect is not None), f"{name}: limit_resets_at"
        if expect is not None:
            stamp = datetime.fromisoformat(receipt["limit_resets_at"].replace("Z", "+00:00"))
            assert stamp.tzinfo, f"{name}: no zone"
            if error == SPENT:
                assert stamp.timestamp() == started + expect, f"{name}: wrong reset"
            else:
                # The provider's own wait counts from when the runner read it.
                assert started + expect - 1 <= stamp.timestamp() <= finished + expect, f"{name}: wrong wait"
        copies = [body for key, body in hub.completion_bytes if key == "complete:a2"]
        assert len(copies) >= (2 if resend else 1) and set(copies) == {copies[0]}, f"{name}: replay changed"
        assert json.loads(copies[0]) == receipt
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            phase, saved = db.execute("SELECT phase,completion FROM attempts WHERE id='a2'").fetchone()
        assert phase == "synced" and json.loads(saved) == receipt, f"{name}: saved result"
        print("PASS remembered:", name, flush=True)


def remembered_resets():
    week = window("seven_day", 1.0, 5 * HOUR)
    remembered("an earlier turn's spent week", [week], expect=5 * HOUR, resend=True)
    remembered("this turn's refusal", [], [window("five_hour", None, HOUR, "rejected")], expect=HOUR)
    remembered("the later of two spent windows", [week], [window("five_hour", None, HOUR, "rejected")],
               expect=5 * HOUR)
    remembered("the provider's own wait comes first", [week], error="Cooling down (reset after 45m)", expect=2700)
    # Readings that must not become a reset.
    remembered("a newer reading clears a spent window", [window("five_hour", 1.0, HOUR)],
               [window("five_hour", 0.4, 5 * HOUR)])
    remembered("a week with room left", [window("seven_day", 0.64, 5 * HOUR)])
    remembered("one model's spent week", [window("seven_day_overage_included", 1.0, 5 * HOUR)])
    remembered("a reset already past", [window("seven_day", 1.0, -60)])
    remembered("a reset beyond eight days", [window("seven_day", 1.0, 9 * 24 * HOUR)])
    remembered("an API key's reading", [week], first=dict(CLAUDE, billing="api"))
    remembered("a hub without the field", [week], features=OFF)
    # A held login never runs. Its result still says when the login resets.
    held = dict(primary_held="2099-01-01T00:00:00Z")
    remembered("a held login without a fallback", [week], second=dict(CLAUDE, **held), prompts=1, expect=5 * HOUR)
    remembered("a held login's limited fallback", [week], expect=5 * HOUR,
               second=dict(CLAUDE, harness="codex", runtime="codex", **held,
                           fallback=dict(harness="claude-code", model="synthetic-fallback")))


def named(name, zone, text, expect=None, *, reading=None, features=ON):
    """Codex refuses its turn. `zone` is a synthetic POSIX rule for the runner."""
    with integration.fixture(["exhausted"], "resume") as hub:
        config = dict(harness="codex", runtime="codex", model="synthetic-primary",
                      billing="subscription", fallback=dict(off=True))
        path = hub.root / "runner.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), synthetic=dict(follow=True))))
        hub.options["env"]["TZ"] = zone
        (hub.root / "refusal").write_text(text)
        (hub.root / "finish").touch()
        if reading is not None:
            (hub.root / "reset").write_text(str(reading))
        hub.completion_bytes = []
        original, refusals = hub.handle, []

        def handle(route, data, key):
            if route == f"runners/desired?kind={integration.KIND}":
                return features
            if route == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=config)]
            if route == "attempts/a1/complete" and not refusals:
                refusals.append(key)
                return 503, {}
            status, answer = original(route, data, key)
            if route == "jobs/claim" and answer["attempt"]:
                answer["attempt"].update(config=config, conversation=dict(id="room", kind="chat"))
            return status, answer

        hub.handle = handle
        integration.run(hub)
        assert (hub.root / "prompts").read_text().splitlines() == ["prompt"], f"{name}: prompts"
        copies = [body for key, body in hub.completion_bytes if key == "complete:a1"]
        assert len(copies) >= 2 and set(copies) == {copies[0]}, f"{name}: replay changed"
        receipt = json.loads(copies[0])
        assert hub.completions == {"a1": receipt}, f"{name}: completions"
        assert receipt["outcome"] == "failed" and receipt["limited"] is True, f"{name}: limit"
        assert ("limit_resets_at" in receipt) == (expect is not None), f"{name}: limit_resets_at"
        if expect is not None:
            stamp = datetime.fromisoformat(receipt["limit_resets_at"].replace("Z", "+00:00"))
            assert stamp.tzinfo and stamp.timestamp() == expect, f"{name}: wrong reset"
        print("PASS named:", name, flush=True)


def named_resets():
    now = datetime.now(timezone.utc)
    # Keep the runner's local time between 10:30 and 11:30, whatever the hour
    # of the test, so a time this afternoon is ahead and one at 9 is past.
    ahead = timedelta(hours=10 - now.hour, minutes=30)
    west = -int(ahead.total_seconds()) // 60
    zone = f"SYN{'-' if west < 0 else ''}{abs(west) // 60}:{abs(west) % 60:02}"
    local = timezone(ahead)
    # Codex drops the seconds, so the reset is the minute after.
    today = now.astimezone(local).replace(hour=15, minute=37, second=0, microsecond=0).timestamp() + 60
    said = "You've hit your usage limit. Upgrade to Pro, or try again at 3:37 PM."
    named("later today", zone, said, today)
    year = now.year + 1
    named("a dated reset", zone, f"You've hit your usage limit. Try again at Feb 3rd, {year} 12:05 AM.",
          datetime(year, 2, 3, 0, 6, tzinfo=local).timestamp())
    named("a time already past", zone, "You've hit your usage limit. Try again at 9:00 AM.")
    named("no time in the text", zone, "You've hit your usage limit. Try again later.")
    named("a hub without the field", zone, said, features=OFF)
    reading = int(time.time()) + 2 * HOUR
    named("a spent reading comes first", zone, said, reading, reading=reading)
    # The clocks change on the second Sunday of March and first of November.
    rule = "SYN5SDT,M3.2.0,M11.1.0"
    march = 14 - datetime(year, 3, 1).weekday()
    november = 7 - datetime(year, 11, 1).weekday()
    named("a repeated hour", rule, f"Try again at Nov {november}th, {year} 1:30 AM.",
          datetime(year, 11, november, 6, 31, tzinfo=timezone.utc).timestamp())
    named("a skipped hour", rule, f"Try again at Mar {march}th, {year} 2:30 AM.")
    remembered("another provider's text is not read", [], error="Usage limit. Try again at Feb 3rd, 2099 1:37 PM.")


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
    remembered_resets()
    named_resets()


if __name__ == "__main__":
    main()
