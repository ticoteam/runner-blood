"""Managed silence checks for the isolated three-second ACP build only."""
from contextlib import closing
import fcntl
import json
import sqlite3
import sys
import time

sys.dont_write_bytecode = True
import integration  # noqa: E402
from agy_identity import CONFIG, FIRST, pairing  # noqa: E402

SILENT = ("Antigravity sent nothing for 1 minute, so the turn was stopped and Antigravity restarted. "
          "Send a message to continue")

PEER = r'''#!/usr/bin/python3
import fcntl
import json
import os
from pathlib import Path
import signal
import sqlite3
import sys
import time

signal.alarm(20)
assert os.environ["TICO_SYNTHETIC"] == "1" and sys.argv[1] == "antigravity"
assert Path(".synthetic").is_file()
case, sid = Path("scenario").read_text().split()
lock = open("owner", "a")
fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
next_turn = Path("first").exists()


def send(**body):
    print(json.dumps(dict(jsonrpc="2.0", **body)), flush=True)


def update(event, **fields):
    send(method="session/update", params=dict(sessionId=sid, update=dict(sessionUpdate=event, **fields)))


def say(text):
    update("agent_message_chunk", content=dict(type="text", text=text))


for line in sys.stdin:
    row = json.loads(line)
    method = row["method"]
    result = {}
    with open("calls", "a") as out:
        print(method, file=out)
    if method == "initialize":
        result = dict(agentCapabilities=dict(sessionCapabilities=dict(resume={})))
    elif method == "authenticate":
        pass
    elif method in ("session/new", "session/resume"):
        assert (method == "session/resume") == next_turn
        if next_turn:
            assert row["params"]["sessionId"] == sid
        result = dict(sessionId=sid, configOptions=[
            dict(id="model", currentValue="gemini-4-neon"), dict(id="thinking_level", currentValue="high")])
    elif method == "session/prompt":
        assert row["params"]["sessionId"] == sid
        if not next_turn:
            Path("first").write_text(str(time.monotonic()))
            say("thinking")
            if case in ("child", "failed", "tool"):
                child = case != "tool"
                update("tool_call", toolCallId="call", kind="other" if child else "execute",
                       title="Run invoke_subagent" if child else "run", status="in_progress")
                if child:
                    update("tool_call_update", toolCallId="call",
                           status="failed" if case == "failed" else "completed")
                if case == "failed":
                    continue
                time.sleep(4.5)
                if child:
                    send(method="session/update", params=dict(sessionId="elsewhere", update=dict(
                        sessionUpdate="agent_message_chunk", content=dict(type="text", text="unrelated"))))
                else:
                    update("tool_call_update", toolCallId="call", status="completed")
            elif case == "progress":
                time.sleep(2)
                update("terminal_output_chunk")
                time.sleep(2)
                update("tool_call", toolCallId="finished", status="completed")
            elif case == "metadata":
                # Continues past the watchdog. An implementation that counts these
                # as activity will receive the unwanted answer instead.
                for i in range(10):
                    time.sleep(0.5)
                    update("usage_update", used=i)
            elif case == "log":
                with sqlite3.connect("synthetic-acp-" + sid + ".db") as db:
                    db.execute("INSERT INTO steps(step_type,step_payload) VALUES (17,?)",
                               (b"Error 401, Message: synthetic-private, Status: UNAUTHENTICATED, Details: []",))
                continue
            else:
                assert case == "silent"
                continue
        say("done")
        result = dict(stopReason="end_turn")
    else:
        raise AssertionError("unexpected ACP request")
    send(id=row["id"], result=result)
'''


def exercise(case):
    failed = case in ("silent", "failed", "log", "metadata")
    with integration.fixture(["question", "next"] if failed else ["question"], mode="resume") as hub:
        root = hub.root
        (root / "fake-provider").write_text(PEER)
        (root / "scenario").write_text(f"{case} {FIRST}")
        with closing(sqlite3.connect(root / f"synthetic-acp-{FIRST}.db")) as db, db:
            db.execute("PRAGMA application_id=0x46414350")
            db.execute("CREATE TABLE steps(idx INTEGER PRIMARY KEY, step_type INTEGER, step_payload BLOB)")
            db.execute("INSERT INTO steps(step_type,step_payload) VALUES (15,X'')")
        original = hub.handle
        elapsed = []

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=CONFIG)]
            if path == "attempts/a1/complete":
                elapsed.append(time.monotonic() - float((root / "first").read_text()))
                if failed:
                    with (root / "owner").open() as lock:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            status, reply = original(path, data, key)
            if path == "jobs/claim" and reply["attempt"]:
                reply["attempt"].update(config=CONFIG, fixture_acp_steps=FIRST)
            return status, reply

        hub.handle = handle
        integration.run(hub)
        result = hub.completions["a1"]
        assert len(elapsed) == 1 and elapsed[0] >= 2.95, (case, elapsed)
        assert "unrelated" not in json.dumps(hub.events)
        assert "synthetic-private" not in json.dumps([hub.events, hub.completions])
        calls = (root / "calls").read_text().splitlines()
        assert calls.count("session/new") == 1 and calls.count("session/prompt") == 1 + failed, case
        assert pairing(root, hub.starts["a1"]) == ([FIRST], 0)
        if failed:
            assert result["outcome"] == "failed", case
            expected = "Antigravity stopped this turn: HTTP 401 UNAUTHENTICATED" if case == "log" else SILENT
            assert result["text"] == expected, case
            assert calls.count("initialize") == 2 and calls.count("session/resume") == 1
            assert hub.starts["a2"] == hub.starts["a1"]
            assert hub.completions["a2"]["outcome"] == "completed" and hub.completions["a2"]["text"] == "done"
        else:
            assert elapsed[0] >= 3.95 and result["outcome"] == "completed" and result["text"] == "done", case
        print("PASS synthetic ACP inactivity", case, round(elapsed[0], 3), flush=True)


if __name__ == "__main__":
    failures = []
    for name in ("silent", "metadata", "failed", "child", "tool", "progress", "log"):
        try:
            exercise(name)
        except Exception as error:
            import traceback
            print("FAIL synthetic ACP inactivity", name, type(error).__name__,
                  traceback.extract_tb(error.__traceback__)[-1].lineno, flush=True)
            failures.append(name)
    assert not failures, failures
