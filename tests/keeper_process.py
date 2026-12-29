"""Kept provider groups must release real file locks at each keeper boundary.

The synthetic Codex peer and its descendant hold separate advisory locks. A new
peer probes every earlier lock before doing anything else, so a survivor is seen
at the spawn itself. Probes never wait. Nothing here signals a process by PID,
and every peer also ends itself on an alarm if the runner leaves it behind.

Usage: keeper_process.py <runner binary>
"""
import fcntl
import json
from pathlib import Path
import subprocess
import sys
import time

sys.dont_write_bytecode = True
import integration  # noqa: E402
import agy_identity  # noqa: E402

PEER = r'''#!/usr/bin/python3
import fcntl
import json
import os
from pathlib import Path
import signal
import subprocess
import sys

DESCENDANT = """
import fcntl, os, signal, sys
signal.alarm(45)
signal.signal(signal.SIGTERM, signal.SIG_IGN)
assert os.getpgrp() == os.getppid()
lock = open(sys.argv[1], "x")
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
os.write(1, b"ready\\n")
while True:
    signal.pause()
"""


def held():
    names = []
    for path in sorted(Path("locks").iterdir()):
        with path.open() as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                names.append(path.name)
    return names


def record(event, **fields):
    row = json.dumps(dict(event=event, launch=launch, **fields)) + "\n"
    fd = os.open("journal", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    os.write(fd, row.encode())
    os.close(fd)


def send(**frame):
    print(json.dumps(frame), flush=True)


# Observe the previous owners before this process takes a lock of its own.
survivors = held()
signal.alarm(45)
assert os.environ["TICO_SYNTHETIC"] == "1" and sys.argv[1:3] == ["codex", "app-server"]
assert os.getpgrp() == os.getpid()
launch = 1 + len(list(Path("locks").glob("leader-*")))
lifetime = open(f"locks/leader-{launch}", "x")
fcntl.flock(lifetime, fcntl.LOCK_EX | fcntl.LOCK_NB)
descendant = subprocess.Popen(["/usr/bin/python3", "-c", DESCENDANT, f"locks/child-{launch}"],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
assert descendant.stdout.readline() == b"ready\n"
record("spawn", held=survivors)
stuck = False
thread = ""
terminals = []

for raw in sys.stdin:
    msg = json.loads(raw)
    method, params = msg["method"], msg.get("params", {})
    if method == "initialize":
        send(id=msg["id"], result={})
    elif method == "initialized":
        continue
    elif method in ("thread/start", "thread/resume"):
        thread = params["threadId"] if method == "thread/resume" else f"thread-{launch}"
        record(method, thread=thread, model=params["model"])
        send(id=msg["id"], result=dict(thread=dict(id=thread)))
    elif method == "thread/backgroundTerminals/list":
        assert params["threadId"] == thread
        send(id=msg["id"], result=dict(data=[dict(processId=name) for name in terminals]))
    elif method == "turn/start":
        assert params["threadId"] == thread
        # The hub leases one attempt at a time and writes this before the lease.
        plan = json.loads(Path("plan").read_text())
        turn = "turn-" + plan["attempt"]
        route = dict(threadId=thread, turnId=turn)
        if plan["kind"] == "stuck" and not stuck:
            stuck = True
            signal.signal(signal.SIGTERM, lambda *_: record("term"))
        record("turn", thread=thread, attempt=plan["attempt"], model=params["model"], held=held())
        send(id=msg["id"], result=dict(turn=dict(id=turn)))
        send(method="turn/started", params=dict(threadId=thread, turn=dict(id=turn)))
        if plan["kind"] == "busy":
            terminals.append("terminal-" + plan["attempt"])
            send(method="item/started", params=dict(route, item=dict(
                type="commandExecution", id="command-" + plan["attempt"],
                processId=terminals[-1], command="cat fixture")))
        send(method="item/completed", params=dict(route, item=dict(
            id="reply-" + turn, type="agentMessage", phase="final_answer", text="Answer " + plan["attempt"])))
        usage = dict(inputTokens=10, outputTokens=2, totalTokens=12)
        send(method="thread/tokenUsage/updated", params=dict(route, tokenUsage=dict(total=usage, last=usage)))
        send(method="turn/completed", params=dict(threadId=thread, turn=dict(id=turn, status="completed")))
    else:
        raise AssertionError(method)

# An ordinary peer leaves on EOF. A stuck one also outlives SIGTERM.
if stuck:
    record("eof")
    while True:
        signal.pause()
'''


def held(root):
    """Return locks owned now. A free lock is taken and dropped without waiting."""
    names = set()
    for path in (root / "locks").iterdir():
        with path.open() as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                names.add(path.name)
    return names


def groups(*launches):
    return {f"{role}-{launch}" for launch in launches for role in ("leader", "child")}


def exercise(turns, on_heartbeat=None, capacity=4):
    """Run (bot, model, kind) turns in order, the last ones released by a heartbeat."""
    ready = len(turns) if on_heartbeat is None else len(turns) - 1
    with integration.fixture(["synthetic"] * ready, mode="resume") as hub:
        (hub.root / "fake-provider").write_text(PEER)
        (hub.root / "locks").mkdir()
        settings = hub.root / "runner.json"
        # An empty claim can back off for up to two seconds.
        settings.write_text(json.dumps(dict(json.loads(settings.read_text()), capacity=capacity, idle_exit_ms=4000)))
        original = hub.handle
        parked = []

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=dict(runtime="codex", harness="codex"))]
            if path == "jobs/claim":
                if len(hub.completions) == len(turns) and not parked:
                    # The last turn has settled and the runner is still up.
                    parked.append(held(hub.root))
                if hub.pending and hub.claims == len(hub.completions):
                    (hub.root / "plan").write_text(json.dumps(
                        dict(attempt=f"a{hub.claims + 1}", kind=turns[hub.claims][2])))
            status, answer = original(path, data, key)
            if path == "jobs/claim" and answer["attempt"]:
                bot, model, _ = turns[hub.claims - 1]
                answer["attempt"].update(bot=bot, config=dict(
                    runtime="codex", harness="codex", model=model, reasoning_effort="high"))
            if path == "runners/heartbeat" and on_heartbeat:
                on_heartbeat(hub, data.get("kept_sessions"), answer)
            return status, answer

        hub.handle = handle
        integration.run(hub)
        # Read this before anything else can give a survivor time to leave.
        remaining = held(hub.root)
        log = [json.loads(line) for line in (hub.root / "journal").read_text().splitlines()]
        assert not remaining, ("locks held after shutdown", remaining, log)
        assert len(hub.completions) == len(turns), (hub.completions, log)
        for i in range(1, len(turns) + 1):
            result = hub.completions[f"a{i}"]
            assert (result["outcome"], result["text"]) == ("completed", f"Answer a{i}"), (i, result, log)
        assert parked, "no claim followed the last completion"
        return log, parked[0]


def select(log, event):
    return [row for row in log if row["event"] == event]


def assert_stuck_at_shutdown(log, launch):
    # The final peer saw both polite requests and ignored them. Its lock is
    # free only because the runner then killed and reaped the group.
    seen = [row["event"] for row in log if row["launch"] == launch and row["event"] in ("eof", "term")]
    assert sorted(seen) == ["eof", "term"], (seen, log)


def replacement(kind):
    log, parked = exercise([
        ("fixture", "gpt-5.5", kind), ("fixture", "gpt-5.5", kind),
        ("fixture", "gpt-5.4", kind), ("fixture", "gpt-5.4", kind),
    ])
    spawns, turns = select(log, "spawn"), select(log, "turn")
    # Matching inputs reuse the group, changed inputs replace it exactly once.
    assert [row["launch"] for row in turns] == [1, 1, 2, 2], log
    assert [row["model"] for row in turns] == ["gpt-5.5"] * 2 + ["gpt-5.4"] * 2
    # Control: the probe does see both live owners across the warm turn.
    assert [set(row["held"]) for row in turns] == [groups(1)] * 2 + [groups(2)] * 2, log
    assert [row["held"] for row in spawns] == [[], []], ("replaced group survived", log)
    assert [row["thread"] for row in select(log, "thread/resume")] == ["thread-1"], log
    assert parked == groups(2), (parked, log)
    if kind == "stuck":
        assert_stuck_at_shutdown(log, 2)
    print("PASS", kind, "group reused warm, replaced before the next spawn, gone at shutdown", flush=True)


def past_the_limit():
    # The keeper holds eight. The ninth evicts the oldest, which is stuck. Its
    # thread's next spawn must see the other eight and nothing of its own.
    kinds = ["stuck"] + ["plain"] * 7 + ["stuck"]
    turns = [(f"bot{i}", "gpt-5.5", kind) for i, kind in enumerate(kinds, 1)]
    log, parked = exercise(turns + [("bot1", "gpt-5.5", "plain")])
    spawns = select(log, "spawn")
    assert [row["launch"] for row in select(log, "turn")] == list(range(1, 11)), log
    for i, row in enumerate(spawns[:9]):
        assert set(row["held"]) == groups(*range(1, i + 1)), (i, row)
    assert set(spawns[9]["held"]) == groups(*range(2, 10)), spawns[9]
    assert [row["thread"] for row in select(log, "thread/resume")] == ["thread-1"], log
    assert parked == groups(*range(3, 11)), parked
    assert_stuck_at_shutdown(log, 9)
    print("PASS stuck oldest evicted alone, eight kept groups gone at shutdown", flush=True)


def larger_computer():
    # Room for eleven turns at once is room for eleven idle groups, so the
    # first bot is still warm after ten others. All of them leave at the stop.
    log, parked = exercise([(f"bot{i}", "gpt-5.5", "plain") for i in range(1, 12)] + [("bot1", "gpt-5.5", "plain")],
                           capacity=11)
    assert [row["launch"] for row in select(log, "turn")] == [*range(1, 12), 1], log
    assert not select(log, "thread/resume"), log
    assert parked == groups(*range(1, 12)), parked
    print("PASS eleven groups kept, the oldest reused warm, all gone at shutdown", flush=True)


def named_stop():
    # Two groups keep background work and a third is quiet. The hub ends a1
    # and also names a2, whose thread a4 has since taken back.
    reports, after = [], []

    def heartbeat(hub, kept, answer):
        reports.append(kept)
        if kept == ["a1", "a4"]:
            answer["end_kept"] = ["a1", "a2"]
        elif kept == ["a4"] and ["a1", "a4"] in reports and not after:
            after.append(held(hub.root))
            hub.pending.append("synthetic")

    log, parked = exercise([
        ("bot1", "gpt-5.5", "busy"), ("bot2", "gpt-5.5", "busy"), ("bot3", "gpt-5.5", "plain"),
        ("bot2", "gpt-5.5", "plain"), ("bot1", "gpt-5.5", "plain"),
    ], heartbeat)
    assert [row["launch"] for row in select(log, "turn")] == [1, 2, 3, 2, 4], log
    assert not any("a3" in (kept or []) for kept in reports), reports
    assert after == [groups(2, 3)], (after, reports)
    assert set(select(log, "spawn")[3]["held"]) == groups(2, 3), log
    assert [row["thread"] for row in select(log, "thread/resume")] == ["thread-1"], log
    assert parked == groups(2, 3, 4), parked
    print("PASS named background group stopped alone, later owner and quiet group kept", flush=True)


def exited_peer():
    with integration.fixture(["one"], mode="resume") as hub:
        root = hub.root
        (root / "locks").mkdir()
        (root / "fake-provider").write_text(agy_identity.PEER)
        (root / "identity-plan").write_text(json.dumps(dict(
            open="session/resume", effort=None, prompt="answer", new=agy_identity.FIRST, lost=False, leave_helper=True)))
        settings = root / "runner.json"
        settings.write_text(json.dumps(dict(json.loads(settings.read_text()), idle_exit_ms=5000)))
        original = hub.handle

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=agy_identity.CONFIG)]
            status, answer = original(path, data, key)
            if path == "jobs/claim" and answer["attempt"]:
                answer["attempt"]["config"] = agy_identity.CONFIG
            return status, answer

        hub.handle = handle
        with subprocess.Popen([integration.RUNNER, "run"], **hub.options) as process:
            try:
                until = time.monotonic() + 10
                while not ((root / "ready").exists() and hub.completions) and time.monotonic() < until:
                    time.sleep(0.01)
                assert hub.completions["a1"]["outcome"] == "completed" and held(root) == {"helper"}
                (root / "exit-peer").touch()
                until = time.monotonic() + 3
                while held(root) and time.monotonic() < until:
                    time.sleep(0.01)
                assert not held(root) and process.poll() is None and hub.claims == 1
                assert process.wait(timeout=12) == 0
            finally:
                if process.poll() is None:
                    process.terminate()
        print("PASS exited Antigravity peer releases a helper with inherited stdout before idle shutdown", flush=True)


if __name__ == "__main__":
    exited_peer()
    replacement("plain")
    replacement("stuck")
    past_the_limit()
    larger_computer()
    named_stop()
