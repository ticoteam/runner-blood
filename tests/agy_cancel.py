"""A managed Antigravity turn is stopped by the hub. Only a confirmed cancellation keeps its process.

Each case runs two attempts on one session key in one runner process. The peer answers the second attempt normally.
Failures print named booleans only, never an identifier, a path or provider output.
"""
from contextlib import closing
import json
import os
import sqlite3
import subprocess
import sys
import time
import uuid

sys.dont_write_bytecode = True
import integration  # noqa: E402

CONFIG = dict(runtime="antigravity", harness="antigravity", model="gemini-4-neon", fallback={"off": True})
REMOTE = "a9000000-0000-4000-8000-000000000001"

# Case: (hub stops the first turn, outcome of the first turn, process is kept)
CASES = {
    # Control: ordinary reuse works in this fixture.
    "completed": (False, "completed", True),
    "confirmed": (True, "interrupted", True),
    "silent": (True, "interrupted", True),
    "crossed": (True, "interrupted", True),
    # The peer answers the cancelled prompt with an error.
    "error": (True, "interrupted", False),
    # The peer confirms some other request, so the prompt runs out its 15 s.
    "unmatched": (True, "interrupted", False),
    # The peer confirms, but a command it started never ended.
    "unfinished": (True, "interrupted", False),
    # The peer reports a cancellation that nobody requested.
    "unrequested": (False, "interrupted", False),
}

PEER = r'''#!/usr/bin/python3
"""Offline ACP peer. It only follows the case its fixture wrote."""
import json
import os
from pathlib import Path
import signal
import sys

signal.alarm(40)
assert os.environ["TICO_SYNTHETIC"] == "1" and sys.argv[1] == "antigravity"
root = Path.cwd()
assert (root / ".synthetic").is_file()
case = (root / "cancel-case").read_text()
journal = root / "cancel-journal"
REMOTE = "a9000000-0000-4000-8000-000000000001"
hanging = None


def send(**fields):
    print(json.dumps(dict(jsonrpc="2.0", **fields)), flush=True)


def update(**fields):
    send(method="session/update", params=dict(sessionId=REMOTE, update=fields))


def chunk(text):
    update(sessionUpdate="agent_message_chunk", messageId="m-" + text.split()[0], content=dict(type="text", text=text))


def finish(number, reason, given, made):
    send(id=number, result=dict(stopReason=reason, usage=dict(inputTokens=given, outputTokens=made)))


for raw in sys.stdin:
    row = json.loads(raw)
    if "method" not in row:
        continue
    method, params = row["method"], row.get("params", {})
    earlier = [json.loads(line)[1] for line in journal.read_text().splitlines()]
    with journal.open("a") as log:
        print(json.dumps([os.getpid(), method, params.get("sessionId")]), file=log)
    if method == "initialize":
        send(id=row["id"], result=dict(agentInfo=dict(version="1.5.16"),
                                       agentCapabilities=dict(sessionCapabilities=dict(resume={}))))
    elif method == "authenticate":
        send(id=row["id"], result={})
    elif method in ("session/new", "session/resume"):
        assert method == "session/new" or params["sessionId"] == REMOTE
        model = dict(id="model", currentValue="gemini-4-neon", options=[dict(value="gemini-4-neon")])
        effort = dict(id="thinking_level", category="thought_level", currentValue="high")
        send(id=row["id"], result=dict(sessionId=REMOTE, configOptions=[model, effort]))
    elif method == "session/prompt":
        assert params["sessionId"] == REMOTE and hanging is None
        if "session/prompt" in earlier:
            chunk("second reply")
            finish(row["id"], "end_turn", 3, 1)
            continue
        if case == "unfinished":
            update(sessionUpdate="tool_call", toolCallId="t-1", kind="execute", title="run", status="in_progress")
        if case != "silent":
            chunk("first reply")
        if case == "completed":
            finish(row["id"], "end_turn", 5, 2)
        elif case == "unrequested":
            finish(row["id"], "cancelled", 5, 2)
        else:
            hanging = row["id"]
    elif method == "session/cancel":
        assert "id" not in row and params == dict(sessionId=REMOTE) and hanging is not None
        if case == "error":
            send(id=hanging, error=dict(code=-32603, message="Internal error"))
        elif case == "crossed":
            finish(hanging, "end_turn", 5, 2)
        elif case == "unmatched":
            finish(hanging + 1000, "cancelled", 5, 2)
        else:
            finish(hanging, "cancelled", 5, 2)
        hanging = None
    else:
        raise AssertionError("unexpected synthetic ACP method")
'''


class Mismatch(Exception):
    """Carries named booleans only."""


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def gone(pid):
    deadline = time.monotonic() + 3
    while alive(pid):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)
    return True


def local(thread):
    try:
        value = uuid.UUID(thread)
    except (AttributeError, TypeError, ValueError):
        return False
    return str(value) == thread and value.version == 4 and thread != REMOTE


def exercise(case):
    stops, outcome, kept = CASES[case]
    with integration.fixture(["first request", "second request"], mode="resume") as hub:
        root = hub.root
        (root / "fake-provider").write_text(PEER)
        (root / "cancel-case").write_text(case)
        journal = root / "cancel-journal"
        journal.write_text("")
        # Tracebacks from the runner, the peer and the hub can name temporary paths.
        hub.options.update(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        hub.handle_error = lambda *_: hub.errors.append("request")
        original = hub.handle
        settled = []

        def calls():
            return [json.loads(line) for line in journal.read_text().splitlines()]

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=CONFIG)]
            if path == "attempts/a1/inputs":
                # Hold the poll until the hub has output of the running prompt, then stop it.
                deadline = time.monotonic() + 5
                while stops and time.monotonic() < deadline:
                    if case == "silent" and any(row[1] == "session/prompt" for row in calls()):
                        return 200, {"stop": True}
                    if any(row["kind"] == "delta" for row in list(hub.events["a1"].values())):
                        return 200, {"stop": True}
                    time.sleep(0.02)
                return 200, {"stop": False}
            if path == "attempts/a1/complete" and not settled:
                # The runner keeps or retires the process before it reports the result.
                first = calls()[0][0]
                settled.append(alive(first) if kept else gone(first))
            status, body = original(path, data, key)
            if path == "jobs/claim" and body["attempt"]:
                body["attempt"]["config"] = CONFIG
            return status, body

        hub.handle = handle
        try:
            integration.run(hub)
            ran = True
        except (AssertionError, subprocess.SubprocessError):
            ran = False
        seen = calls()
        pids = list(dict.fromkeys(row[0] for row in seen))
        by_process = [[row[1] for row in seen if row[0] == pid] for pid in pids]
        opening = ["initialize", "authenticate", "session/new", "session/prompt"]
        if stops:
            opening.append("session/cancel")
        expected = [opening + ["session/prompt"]] if kept else [
            opening, ["initialize", "authenticate", "session/resume", "session/prompt"]]
        first, second = hub.completions.get("a1", {}), hub.completions.get("a2", {})
        started = hub.starts.get("a1")
        try:
            with closing(sqlite3.connect((root / "runner.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
                saved = db.execute("SELECT thread FROM sessions WHERE runtime='antigravity'").fetchall()
        except sqlite3.Error:
            saved = []
        checks = dict(
            runner_exited_cleanly=ran,
            two_attempts=hub.claims == 2 and len(hub.completions) == 2,
            first_outcome=first.get("outcome") == outcome,
            second_outcome=second.get("outcome") == "completed",
            second_reply_only=second.get("text") == "second reply",
            second_usage_only=(second.get("tokens_in"), second.get("tokens_out")) == (3, 1),
            one_cancel_when_stopped=[row[1] for row in seen].count("session/cancel") == int(stops),
            process_state_at_settlement=settled == [True],
            process_count=len(pids) == (1 if kept else 2),
            calls_by_process=by_process == expected,
            one_remote_conversation=all(row[2] == REMOTE for row in seen if row[1] in
                                        ("session/resume", "session/prompt", "session/cancel")),
            one_local_thread=local(started) and hub.starts.get("a2") == started and saved == [(started,)],
            nothing_left_running=all([gone(pid) for pid in pids]),
        )
        if not all(checks.values()):
            raise Mismatch(json.dumps(checks, sort_keys=True))


def main():
    failed = False
    for case in CASES:
        label = f"synthetic Antigravity cancellation {case}"
        try:
            exercise(case)
        except Mismatch as error:
            failed = True
            print(f"FAIL {label} {error}", flush=True)
        except Exception:  # A raw message could contain a temporary path.
            failed = True
            print(f"FAIL {label} " + json.dumps(dict(fixture_completed=False)), flush=True)
        else:
            print(f"PASS {label}", flush=True)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
