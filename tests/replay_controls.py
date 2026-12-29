#!/usr/bin/python3
"""Synthetic, clocked provider controls and a managed Pi cancellation."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True


def fake_pi():
    assert os.environ["TICO_SYNTHETIC"] == "1" and Path(".synthetic").is_file()
    assert sys.argv[1:4] == ["pi", "--mode", "rpc"]

    def send(**frame):
        print(json.dumps(frame), flush=True)

    def observe(stage):
        with open("pi-controls", "a") as out:
            print(stage, os.getpid(), file=out)

    observe("spawn")
    clearing = None
    delayed = None
    mode = Path("stop-mode").read_text()
    for line in sys.stdin:
        frame = json.loads(line)
        kind = frame["type"]
        if kind == "clear_queue":
            assert clearing is None
            observe("clear")
            clearing = time.monotonic()
            if mode == "early":
                delayed = frame["id"]
                send(type="agent_settled")
                continue
            if mode == "ack":
                send(type="response", id=frame["id"], command="clear_queue", success=True)
                continue
            # The old prompt's reply must not finish the newer clear.
            send(type="response", command="prompt", id="1", success=True)
        elif kind == "abort":
            assert clearing is not None and mode != "early"
            if mode == "timeout":
                assert 1.8 <= time.monotonic() - clearing < 8
            observe("abort")
            send(type="agent_settled", aborted=True)
        else:
            assert kind == "prompt"
            text = frame["message"]
            if text not in ("first", "cancel"):
                # A successfully interrupted session carries a warning on
                # its first resumed prompt, even with no other context.
                if "previous turn in this session was interrupted" not in text or "resume" not in text:
                    observe("missing-recovery-context")
                    raise AssertionError
                observe("resume")
                if delayed is not None:
                    assert int(frame["id"]) > int(delayed)
                    send(type="response", id=delayed, command="clear_queue", success=True)
                    observe("late-clear")
                    delayed = None
            else:
                observe(text)
            send(type="response", command="prompt", id=frame["id"], success=True)
            if frame["message"] == "cancel":
                Path("interrupt-ready").touch()
                continue
            send(type="message_end", message={"role": "assistant", "content": [{"type": "text", "text": "ok"}]})
            send(type="agent_settled")


def fake_claude():
    import signal
    from threading import Event

    assert os.environ["TICO_SYNTHETIC"] == "1" and Path(".synthetic").is_file()
    stopped = Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    start = json.loads(sys.stdin.readline())
    assert start["type"] == "user"
    thread = sys.argv[sys.argv.index("--session-id") + 1]
    print(json.dumps(dict(type="system", subtype="init", session_id=thread)))
    print(json.dumps(dict(type="user", uuid=start["uuid"], isReplay=True, session_id=thread)), flush=True)
    Path("ready").touch()
    request = json.loads(sys.stdin.readline())
    assert request["request"]["subtype"] == "interrupt"
    began = time.monotonic()
    assert stopped.wait(16) and sys.stdin.read() == ""
    elapsed = time.monotonic() - began
    assert elapsed >= 9.5
    # Output is produced only after both stdin EOF and TERM.
    time.sleep(.05)
    Path("term-time").write_text(str(elapsed))
    print(json.dumps(dict(type="stream_event", event=dict(type="content_block_delta",
          delta=dict(type="text_delta", text="late-output")))), flush=True)


def fake_codex():
    import signal
    from threading import Event

    assert os.environ["TICO_SYNTHETIC"] == "1" and Path(".synthetic").is_file()
    stopped = Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())

    def send(**frame):
        print(json.dumps(dict(jsonrpc="2.0", **frame)), flush=True)

    with open(os.environ["HUB_TOKEN"][10:], "rb") as lease:
        assert os.pread(lease.fileno(), 256, 0) == b"a1"
        for raw in sys.stdin:
            row = json.loads(raw)
            method = row["method"]
            if method == "initialized":
                continue
            if method == "turn/start":
                send(id=row["id"], result=dict(turn=dict(id="turn")))
                send(method="turn/started", params=dict(threadId="saved", turn=dict(id="turn")))
                send(method="turn/completed", params=dict(threadId="saved", turn=dict(id="turn", status="completed")))
            elif method == "thread/start":
                send(id=row["id"], result=dict(thread=dict(id="saved")))
            else:
                assert method == "initialize"
                send(id=row["id"], result={})
        assert stopped.wait(2) and not os.pread(lease.fileno(), 256, 0)
        # Prove the runner drains more than one pipe buffer before reaping.
        print("x" * 131072, flush=True)
        Path("codex-closed").touch()


if Path(__file__).name == "fake-provider":
    if sys.argv[1] == "codex":
        fake_codex()
    elif sys.argv[1] == "claude-code":
        fake_claude()
    else:
        fake_pi()
    sys.exit(0)

import integration  # noqa: E402
sys.path.insert(0, str(Path(__file__).with_name("providers")))
import pinned  # noqa: E402

SPAWN = {"dir": "spawn"}
CLOSE = {"dir": "close"}
TERM = {"dir": "signal", "signal": "TERM"}
EXIT = {"dir": "exit", "code": 0}
ACTIVE = {"kind": "status", "state": "active"}
IDLE = {"kind": "status", "state": "idle"}
DONE = {"kind": "turn_completed", "status": "completed"}
INTERRUPTED = dict(DONE, status="interrupted")
ACTION = {"act": "interrupt", "ok": True}


def incoming(**values):
    return dict(dir="in", frame=values)


def outgoing(**values):
    return dict(dir="out", frame=values)


def peer(spec, rows, turns, *, reject=False, clock=False, stop=True, quiet=False):
    stats = {}
    answer = dict(turns=turns, after=[])
    ok = pinned.compare_pipe(integration.RUNNER, spec, rows, answer, False, stats,
                             strict_controls=True, clock=clock, quiet=quiet)
    assert not stats.get("pipe_event_diff") and not stats.get("pipe_frame_diff"), stats
    assert ok != reject and bool(stats["pipe_control_diff"]) == reject, stats
    if not reject:
        assert not stats["pipe_control_order_diff"] and not stats["pipe_control_late"]
        assert not stats["pipe_control_extra"] and not stats["pipe_control_missing"]
        # Run the whole turn list independently. Remove the control
        # expectations, asking only for shutdown before the final exit.
        # Substitute a wait only for a blocked peer. An answer that already
        # produced close must not advance time through the interrupt grace.
        marks = [i for i, row in enumerate(rows) if row["dir"] in ("close", "signal")]
        data = [{"dir": "wait"} if i in marks else row for i, row in enumerate(rows[:-1])
                if i not in marks or (stats.get("pipe_waits") == 1 and i == marks[0])]
        body = {"input": spec, "transcript": [*data, *([{"dir": "stop"}] if stop else []), EXIT]}
        with tempfile.TemporaryDirectory() as home:
            run = subprocess.run([integration.RUNNER, "provider-replay"], input=json.dumps(body),
                                 text=True, capture_output=True, check=True, timeout=10, cwd=home,
                                 env={"HOME": home, "PATH": "/usr/bin:/bin"})
        result = json.loads(run.stdout)
        assert result["turns"] == turns and not result["after"]
        frames = [pinned.frame(spec["harness"], row["frame"]) for row in data if row["dir"] == "out"]
        assert pinned.equal(frames, result["frames"], wildcard=True)
        assert result["processes"] == [1] * len(frames) and not result["writes_after_close"]
        assert result["controls"] == [rows[i].get("signal", "close") for i in marks]
        assert result["control_offsets"] == [
            sum(r["dir"] in ("in", "tick") for r in rows[:i]) for i in marks]
    return stats


def claude():
    spec = dict(harness="claude", resident=True, turns=[dict(prompt="first"), dict(prompt="second")])
    rows = [SPAWN]
    expected = []
    for i, prompt in enumerate(("first", "second")):
        uuid = "fixture-" + str(i)
        rows.append(outgoing(type="user", uuid=uuid, message={
            "role": "user", "content": [{"type": "text", "text": prompt}]}))
        if not i:
            rows.append(incoming(type="system", subtype="init", session_id="fixture"))
        rows.append(incoming(type="user", isReplay=True, uuid=uuid, session_id="fixture"))
        rows.append(incoming(type="result", subtype="success", result=prompt, stop_reason="end_turn"))
        start = dict(ACTIVE, tool_events=True, warm=bool(i))
        if not i:
            start["warm_miss"] = "not_reused"
        expected.append([start, dict(kind="message", final=True, text=prompt),
                         dict(DONE, stop_reason="end_turn"), IDLE])
    peer(spec, [*rows, CLOSE, TERM, EXIT], expected)
    peer(spec, [*rows, TERM, CLOSE, EXIT], expected, reject=True)
    # A silent peer holding a live interruption reaches the provider grace
    # deadline. No event or control is fed to Blood to trigger shutdown.
    stop = dict(prompt="cancel", actions=[{"after_events": 1, "interrupt": True}])
    interrupted = [SPAWN, outgoing(type="user", uuid="fixture", message={
        "role": "user", "content": [{"type": "text", "text": "cancel"}]}),
        outgoing(type="control_request", request_id="fixture", request={"subtype": "interrupt", "cancel_queued": True}),
        dict(dir="tick", now_ms=9999), dict(dir="tick", now_ms=10000), CLOSE, TERM, EXIT]
    peer(dict(harness="claude", turns=[stop]), interrupted, [[expected[0][0], ACTION, INTERRUPTED, IDLE]], stop=False)


def claude_silent():
    # The tool never yields and nobody answers the interrupt. The trace has no
    # clock rows. The peer can only say that it is blocked.
    spec = dict(harness="claude", turns=[dict(prompt="hold", actions=[{"after_events": 2, "interrupt": True}])])
    opening = [SPAWN, outgoing(type="user", uuid="fixture", message={
        "role": "user", "content": [{"type": "text", "text": "hold"}]}),
        incoming(type="system", subtype="init", session_id="fixture"),
        incoming(type="user", isReplay=True, uuid="fixture", session_id="fixture"),
        incoming(type="assistant", message={"id": "m", "content": [{"type": "text", "text": "Holding."}]}),
        outgoing(type="control_request", request_id="fixture", request={"subtype": "interrupt", "cancel_queued": True})]
    late = incoming(type="system", subtype="status")
    turn = [[dict(ACTIVE, tool_events=True, warm=False, warm_miss="not_reused"),
             dict(kind="message", text="Holding.", final=False, item_id="m"), ACTION, INTERRUPTED, IDLE]]
    rows = [*opening, CLOSE, TERM, late, EXIT]
    assert peer(spec, rows, turn, clock=True, stop=False)["pipe_waits"] == 1
    # Without a clock the same delay must stay visible.
    plain = peer(spec, rows, turn, reject=True)
    assert "pipe_waits" not in plain and plain["pipe_control_late"] == 1 and plain["pipe_control_missing"] == 1
    # Time cannot justify a close recorded before the answer that caused it.
    answer = incoming(type="control_response", response={"subtype": "success", "request_id": "fixture"})
    early = peer(spec, [*opening, CLOSE, answer, EXIT], turn, clock=True, reject=True)
    assert early["pipe_control_extra"] == 1
    peer(spec, [*opening, answer, CLOSE, EXIT], turn, clock=True, stop=False)


def claude_drain():
    # The steered answer is in before the last background task leaves. Input
    # closes on that empty list, while the final words are still to come.
    def said(text, uuid, **extra):
        return outgoing(type="user", uuid=uuid, message={
            "role": "user", "content": [{"type": "text", "text": text}]}, **extra)

    def listed(*tasks):
        return incoming(type="system", subtype="background_tasks_changed", tasks=list(tasks))

    def result(text):
        return incoming(type="result", subtype="success", result=text, stop_reason="end_turn")

    spec = dict(harness="claude", turns=[dict(prompt="watch", actions=[{"after_events": 2, "steer": "count"}])])
    before = [SPAWN, said("watch", "one"), incoming(type="system", subtype="init", session_id="fixture"),
              incoming(type="user", isReplay=True, uuid="one", session_id="fixture"),
              incoming(type="assistant", message={"id": "m", "content": [
                  {"type": "tool_use", "id": "w", "name": "Monitor", "input": {}}]}),
              said("count", "two", priority="next"),
              listed({"task_id": "t", "tool_use_id": "w"}), result("Watching."),
              incoming(type="user", isReplay=True, uuid="two", session_id="fixture"), result("Four.")]
    after = [incoming(type="system", subtype="task_notification", task_id="t", tool_use_id="w", status="completed"),
             result("Finished.")]
    tool = dict(kind="tool", tool="Monitor", item_id="w", parent_id=None, background=True)
    head = [dict(ACTIVE, tool_events=True, warm=False, warm_miss="not_reused"),
            dict(tool, status="started", summary=""), {"act": "steer", "ok": True}]

    def tail(text):
        return [dict(kind="message", final=True, text=text), dict(DONE, stop_reason="end_turn"), IDLE]

    full = [[*head, dict(tool, status="completed"), *tail("Finished.")]]
    peer(spec, [*before, listed(), CLOSE, *after, EXIT], full)
    peer(spec, [*before, listed(), *after, CLOSE, EXIT], full, reject=True)
    # A blocked peer with no deadline behind it gains nothing by waiting.
    early = peer(spec, [*before, CLOSE, listed(), *after, EXIT], full, clock=True, reject=True)
    assert early["pipe_waits"] == 1 and early["pipe_control_late"] == 1
    # A clean exit without more words leaves the steered answer standing.
    peer(spec, [*before, listed(), CLOSE, EXIT], [[*head, *tail("Four.")]], stop=False)


def pi():
    stop = dict(prompt="second", effort="high", actions=[{"after_events": 2, "interrupt": True}])
    spec = dict(harness="pi", turns=[dict(prompt="first"), stop])
    rows = [SPAWN, outgoing(type="prompt", id="1", message="first"),
            incoming(type="response", command="prompt", id="1", success=True),
            incoming(type="agent_settled"), outgoing(type="set_thinking_level", level="high"),
            outgoing(type="prompt", id="2", message="second"),
            incoming(type="response", command="prompt", id="2", success=True),
            incoming(type="message_update", assistantMessageEvent={"type": "text_delta", "delta": "working"}),
            outgoing(type="clear_queue", id="3"), dict(dir="tick", now_ms=1999),
            dict(dir="tick", now_ms=2000), outgoing(type="abort"),
            incoming(type="agent_settled", aborted=True)]
    expected = [[ACTIVE, DONE, IDLE],
                [ACTIVE, dict(kind="delta", text="working", delta_kind="text"), ACTION, INTERRUPTED, IDLE]]
    peer(spec, [*rows, TERM, EXIT], expected)
    peer(spec, [*rows, EXIT], expected, reject=True)


def codex():
    policy = {"approvalPolicy": {"granular": {
        "mcp_elicitations": True, "request_permissions": False, "rules": False,
        "sandbox_approval": False, "skill_approval": False,
    }}, "approvalsReviewer": "user"}
    spec = dict(harness="codex", session_id="saved", turns=[dict(prompt="one"), dict(prompt="two")])
    rows = [SPAWN, outgoing(jsonrpc="2.0", id=1, method="initialize", params={
        "clientInfo": {"name": "tico-keeper", "title": "Tico keeper", "version": "0.1"},
        "capabilities": {"experimentalApi": True, "optOutNotificationMethods": ["turn/diff/updated"]}}),
        incoming(id=1, result={}), outgoing(jsonrpc="2.0", method="initialized", params={}),
        outgoing(jsonrpc="2.0", id=2, method="thread/resume", params={
            **policy, "threadId": "saved", "excludeTurns": True, "sandbox": "danger-full-access"}),
        incoming(id=2, result={"thread": {"id": "saved"}})]
    expected = []
    for number, text in enumerate(("one", "two"), 3):
        turn = "t-" + text
        rows.extend([outgoing(jsonrpc="2.0", id=number, method="turn/start", params={
            **policy, "threadId": "saved", "input": [{"type": "text", "text": text}],
            "cwd": ".", "summary": "auto", "sandboxPolicy": {"type": "dangerFullAccess"}}),
            incoming(id=number, result={"turn": {"id": turn}}),
            incoming(method="turn/started", params={"threadId": "saved", "turn": {"id": turn}}),
            incoming(method="turn/completed", params={"threadId": "saved", "turn": {"id": turn, "status": "completed"}})])
        route = {"thread_id": "saved", "turn_id": turn}
        expected.append([dict(ACTIVE, **route, tool_events=True), dict(DONE, **route)])
    peer(spec, [*rows, CLOSE, TERM, EXIT], expected)
    peer(spec, [*rows, TERM, CLOSE, EXIT], expected, reject=True)
    trailing = incoming(method="ignored")
    peer(spec, [*rows, trailing, CLOSE, TERM, EXIT], expected, reject=True)
    peer(spec, [*rows, trailing, CLOSE, TERM, EXIT], expected, clock=True, quiet=True)
    peer(spec, [*rows, trailing, TERM, CLOSE, EXIT], expected, clock=True, quiet=True, reject=True)
    peer(spec, [*rows, CLOSE, trailing, TERM, EXIT], expected, clock=True, quiet=True, reject=True)


def managed_codex():
    integration.FAKE = Path(__file__)
    with integration.fixture(["park"], "resume") as hub:
        original = hub.handle

        def handle(path, data, key):
            status, result = original(path, data, key)
            if path == "jobs/claim" and result["attempt"]:
                result["attempt"]["config"] = dict(harness="codex", runtime="codex")
            return status, result

        hub.handle = handle
        integration.run(hub)
        assert hub.completions["a1"]["outcome"] == "completed"
        assert (hub.root / "codex-closed").is_file()
        print("PASS parked Codex observed EOF, TERM, empty lease and shutdown drain", flush=True)


def managed_claude():
    integration.FAKE = Path(__file__)
    with integration.fixture(["drain"]) as hub:
        original = hub.handle

        def handle(path, data, key):
            if path == "attempts/a1/inputs":
                return 200, {"stop": (hub.root / "ready").exists()}
            status, result = original(path, data, key)
            if path == "jobs/claim" and result["attempt"]:
                result["attempt"]["config"] = dict(harness="claude-code", runtime="claude")
            return status, result

        hub.handle = handle
        integration.run(hub)
        assert hub.completions["a1"]["outcome"] == "interrupted"
        elapsed = float((hub.root / "term-time").read_text())
        assert [e["payload"]["text"] for e in hub.events["a1"].values() if e["kind"] == "delta"] == ["late-output"]
        print(f"PASS managed Claude read after TERM, grace {elapsed:.3f}s", flush=True)


def managed_abort(mode):
    integration.FAKE = Path(__file__)
    with integration.fixture(["first", "cancel", "resume"], "resume") as hub:
        (hub.root / "stop-mode").write_text(mode)
        original = hub.handle

        def handle(path, data, key):
            if path == "attempts/a2/inputs":
                return 200, {"stop": (hub.root / "interrupt-ready").exists()}
            return original(path, data, key)

        hub.handle = handle
        integration.run(hub)
        stages = [line.split() for line in (hub.root / "pi-controls").read_text().splitlines()]
        tail = {"timeout": ["abort", "spawn", "resume"], "ack": ["abort", "resume"],
                "early": ["resume", "late-clear"]}[mode]
        labels = [s[0] for s in stages]
        assert labels == ["spawn", "first", "cancel", "clear", *tail], labels
        if mode == "timeout":
            assert len({s[1] for s in stages[:5]}) == 1 and stages[4][1] != stages[5][1]
        else:
            assert len({s[1] for s in stages}) == 1
        assert hub.starts["a1"] == hub.starts["a2"] == hub.starts["a3"]
        assert [hub.completions[a]["outcome"] for a in ("a1", "a2", "a3")] == ["completed", "interrupted", "completed"]


claude()
claude_silent()
claude_drain()
pi()
codex()
managed_codex()
for mode in ("timeout", "ack", "early"):
    managed_abort(mode)
    print("PASS Pi managed stop", mode, flush=True)
managed_claude()
print("PASS synthetic resident Claude, blocked interrupt, background drain, resumed Codex, Pi warm effort, strict controls and managed clear timeout")
