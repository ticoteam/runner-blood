#!/usr/bin/python3
"""Codex retry deadlines on a logical clock, plus one managed synthetic child.

Failures name only the case. Provider text never reaches the output.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True


def fake_codex():
    assert os.environ["TICO_SYNTHETIC"] == "1" and Path(".synthetic").is_file()
    assert sys.argv[1:3] == ["codex", "app-server"]

    def send(**frame):
        print(json.dumps(frame), flush=True)

    def retry(thread, turn):
        send(method="error", params=dict(threadId=thread, turnId=turn, willRetry=True,
                                         error=dict(message="synthetic reconnect")))

    for raw in sys.stdin:
        request = json.loads(raw)
        method, params = request["method"], request.get("params", {})
        if method == "initialize":
            send(id=request["id"], result={})
        elif method == "thread/start":
            send(id=request["id"], result=dict(thread=dict(id="root")))
        elif method == "turn/start":
            text = params["input"][0]["text"]
            index = 1 if "Question 1" in text else 0
            turn = f"turn-{index}"
            with open("retry-turns", "a") as log:
                print(os.getpid(), index, file=log)
            send(id=request["id"], result=dict(turn=dict(id=turn)))
            send(method="turn/started", params=dict(threadId="root", turn=dict(id=turn)))
            if index == 0:
                send(method="thread/started", params=dict(thread=dict(id="child", parentThreadId="root")))
                retry("root", turn)
            # The second turn hears the first one's subagent, still retrying.
            retry("child", "sub")
            send(method="item/agentMessage/delta", params=dict(threadId="root", turnId=turn, delta="Answer"))
            send(method="item/completed", params=dict(threadId="root", turnId=turn, item=dict(
                type="agentMessage", id="m" + str(index), phase="final_answer", text=f"Answer {index}")))
            send(method="turn/completed", params=dict(threadId="root", turn=dict(id=turn, status="completed")))
        else:
            # Any interrupt here would mean a recovered turn was stopped.
            assert method == "initialized"


if Path(__file__).name == "fake-provider":
    fake_codex()
    sys.exit(0)

import integration  # noqa: E402

BUDGET = 600000
ROUTE = dict(thread_id="root", turn_id="one")
CHILD = dict(thread_id="child", turn_id="sub")
ACTIVE = dict(ROUTE, kind="status", state="active", tool_events=True)
DONE = dict(ROUTE, kind="turn_completed", status="completed")
OPEN = [dict(dir="spawn")]


def incoming(method, **params):
    return dict(dir="in", frame=dict(method=method, params=params))


def at(ms):
    return dict(dir="tick", now_ms=ms)


OPEN += [
    dict(dir="in", frame=dict(id=1, result={})),
    dict(dir="in", frame=dict(id=2, result=dict(thread=dict(id="root")))),
    dict(dir="in", frame=dict(id=3, result=dict(turn=dict(id="one")))),
    incoming("turn/started", threadId="root", turn=dict(id="one")),
]
SUBAGENT = [
    incoming("thread/started", thread=dict(id="child", parentThreadId="root")),
    incoming("turn/started", threadId="child", turn=dict(id="sub")),
]
COMPLETE = incoming("turn/completed", threadId="root", turn=dict(id="one", status="completed"))


def notice(message, thread="root", turn="one", **error):
    return incoming("error", threadId=thread, turnId=turn, willRetry=True, error=dict(message=message, **error))


def said(message):
    return dict(ROUTE, kind="error", error=message, limit=False)


def delta(thread="root", turn="one"):
    return incoming("item/agentMessage/delta", threadId=thread, turnId=turn, delta="Back")


BACK = dict(ROUTE, kind="delta", text="Back")


def replay(case, rows):
    rows = [*OPEN, *rows, dict(dir="exit", code=0)]
    body = dict(input=dict(harness="codex", turns=[dict(prompt="question", actions=[])]), transcript=rows)
    with tempfile.TemporaryDirectory() as home:
        run = subprocess.run([integration.RUNNER, "provider-replay"], input=json.dumps(body), text=True,
                             capture_output=True, cwd=home, timeout=10,
                             env={"HOME": home, "PATH": "/usr/bin:/bin"})
    assert run.returncode == 0 and run.stdout, case
    out = json.loads(run.stdout)
    assert len(out["turns"]) == 1 and out["after"] == [] and out["signals"] == 0, case
    events = out["turns"][0]
    assert events[0] == ACTIVE, case
    # Each interrupt, with the logical time at which the runner wrote it.
    clock, times = 0, [0]
    for row in rows:
        if row["dir"] == "tick":
            clock = row["now_ms"]
        if row["dir"] in ("in", "tick"):
            times.append(clock)
    stops = [(times[offset], frame["params"]) for frame, offset in zip(out["frames"], out["offsets"], strict=True)
             if frame.get("method") == "turn/interrupt"]
    return events[1:], stops


def failure(case, event, route, *words, **fields):
    text = event.get("error", "")
    assert all(word in text for word in (*words, "10 minutes")), case
    expected = dict(route, kind="turn_failed", error=text, limit=False)
    expected.update(fields)
    assert event == expected, case


def stop(route, ms=BUDGET):
    return ms, dict(threadId=route["thread_id"], turnId=route["turn_id"])


def root_budget():
    # Pin 4589. Codex ending the turn afterwards is not a second failure.
    late = incoming("turn/completed", threadId="root", turn=dict(
        id="one", status="failed", error=dict(message="late")))
    events, stops = replay("root", [
        notice("Reconnecting... 1/5"), at(500000), notice("Reconnecting... 2/5"), at(BUDGET - 1), at(BUDGET), late])
    assert events[:-1] == [said("Reconnecting... 1/5"), said("Reconnecting... 2/5")], "root"
    failure("root", events[-1], ROUTE, "Reconnecting... 2/5")
    assert stops == [stop(ROUTE)], "root"


def subagent_ending():
    # Pin 4621. None of these items is the parent's model recovering.
    items = [incoming("item/started", threadId="root", turnId="one", item=dict(type=kind, id=kind))
             for kind in ("subAgentActivity", "contextCompaction", "userMessage")]
    events, stops = replay("subagent-ending", [
        notice("first"), at(500000), *items, notice("second"), at(BUDGET - 1), at(BUDGET)])
    assert events[:-1] == [said("first"), said("second")], "subagent-ending"
    failure("subagent-ending", events[-1], ROUTE, "second")
    assert stops == [stop(ROUTE)], "subagent-ending"


def subagent_budget():
    # Pin 4641. The subagent's turn fails on its own route, the parent goes on.
    events, stops = replay("subagent", [
        *SUBAGENT, notice("first", "child", "sub"), at(400000), notice("last", "child", "sub"),
        delta(), at(BUDGET - 1), at(BUDGET), notice("after", "child", "sub"), at(3 * BUDGET), COMPLETE])
    assert len(events) == 3 and events[0] == BACK and events[2] == DONE, "subagent"
    failure("subagent", events[1], CHILD, "last")
    assert stops == [stop(CHILD)], "subagent"


def subagent_recovery():
    for ending in (delta("child", "sub"),
                   incoming("turn/completed", threadId="child", turn=dict(id="sub", status="completed"))):
        events, stops = replay("subagent-recovery", [
            *SUBAGENT, notice("first", "child", "sub"), at(300000), ending, at(2 * BUDGET), COMPLETE])
        assert events == [DONE] and not stops, "subagent-recovery"


def separate_deadlines():
    # The subagent recovering leaves the parent's deadline where it was.
    events, stops = replay("separate", [
        *SUBAGENT, notice("sub", "child", "sub"), at(100000), notice("main"),
        delta("child", "sub"), at(BUDGET), at(BUDGET + 99999), at(BUDGET + 100000)])
    assert len(events) == 2 and events[0] == said("main"), "separate"
    failure("separate", events[1], ROUTE, "main")
    assert stops == [stop(ROUTE, BUDGET + 100000)], "separate"


def both_expire():
    events, stops = replay("both", [
        *SUBAGENT, notice("main"), notice("sub", "child", "sub"), at(BUDGET)])
    assert len(events) == 3 and events[0] == said("main"), "both"
    failure("both", events[1], CHILD, "sub")
    failure("both", events[2], ROUTE, "main")
    assert stops == [stop(CHILD), stop(ROUTE)], "both"


def recovery():
    # Pin 4662. A run after the recovery has its own deadline.
    events, stops = replay("recovery", [
        notice("first"), at(300000), delta(), at(700000), notice("second"),
        at(700000 + BUDGET - 1), at(700000 + BUDGET)])
    assert events[:-1] == [said("first"), BACK, said("second")], "recovery"
    failure("recovery", events[-1], ROUTE, "second")
    assert stops == [stop(ROUTE, 700000 + BUDGET)], "recovery"


def refused_sign_in():
    # Pins 4704 and 4728. A notice is not a refusal yet. The stalled turn is.
    refused = dict(code="api_error_401", **{"class": "permission_error"})
    for case, words, info in (
        ("status", "unexpected status 401 Unauthorized", dict(responseStreamDisconnected=dict(httpStatusCode=401))),
        ("routing", "workspace routing discovery unauthorized (401)", "other"),
    ):
        fields = dict(additionalDetails=words, codexErrorInfo=info)
        events, stops = replay(case, [notice("Reconnecting... 1/5", **fields), at(BUDGET)])
        assert len(events) == 2 and events[0] == said(words), case
        failure(case, events[1], ROUTE, words, "authentication_error", **refused)
        assert stops == [stop(ROUTE)], case
        events, _ = replay(case, [
            *SUBAGENT, notice("Reconnecting... 1/5", "child", "sub", **fields), at(BUDGET), COMPLETE])
        assert len(events) == 2 and events[1] == DONE, case
        failure(case, events[0], CHILD, words, "authentication_error", **refused)
    # Codex giving up on the lookup reads the same way, a timeout does not.
    for words, extra in (("workspace routing discovery unauthorized (401)", refused),
                         ("workspace routing discovery timed out", {})):
        events, stops = replay("routing-final", [incoming("turn/completed", threadId="root", turn=dict(
            id="one", status="failed", error=dict(message=words, codexErrorInfo="other")))])
        assert events == [dict(ROUTE, kind="turn_failed", error=words, limit=False, **extra)], "routing-final"
        assert not stops, "routing-final"


def managed_recovery():
    # Real time cannot reach the ten minutes. This covers the live host's
    # handling of the notices: neither turn fails and the process is kept.
    integration.FAKE = Path(__file__)
    config = dict(runtime="codex", harness="codex", model="gpt-5.5", reasoning_effort="high")
    with integration.fixture(["Question 0", "Question 1"], "resume") as hub:
        original = hub.handle

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=config)]
            if path == "jobs/claim" and "fixture" in data["busy_bots"]:
                return 200, {"attempt": None}
            status, payload = original(path, data, key)
            if path == "jobs/claim" and payload["attempt"]:
                payload["attempt"]["config"] = dict(config)
            return status, payload

        hub.handle = handle
        integration.run(hub)
        for index in range(2):
            result = hub.completions[f"a{index + 1}"]
            assert result["outcome"] == "completed" and result["text"] == f"Answer {index}", "managed"
        turns = [line.split() for line in (hub.root / "retry-turns").read_text().splitlines()]
        assert [turn[1] for turn in turns] == ["0", "1"] and turns[0][0] == turns[1][0], "managed"


for check in (root_budget, subagent_ending, subagent_budget, subagent_recovery, separate_deadlines,
              both_expire, recovery, refused_sign_in, managed_recovery):
    check()
    print("PASS Codex retry", check.__name__, flush=True)
