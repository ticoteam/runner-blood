"""Managed Antigravity identity: the runner's thread is not the provider's conversation.

The runner names its own thread and saves it before the start receipt. The peer names a different conversation,
which only the provider protocol may carry. Every step below is a separate runner process on one session key.
Failures print named booleans only, never an identifier, a path or provider output.
"""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import uuid

sys.dont_write_bytecode = True
import integration  # noqa: E402

CONFIG = dict(runtime="antigravity", harness="antigravity", model="gemini-4-neon", fallback={"off": True})
REMOTE = "a9000000-0000-4000-8000-00000000000"
FIRST, SECOND = REMOTE + "1", REMOTE + "2"

PEER = r'''#!/usr/bin/python3
"""Offline ACP peer. It only follows the plan its fixture wrote."""
import json
import os
from pathlib import Path
import sys

assert os.environ["TICO_SYNTHETIC"] == "1" and sys.argv[1] == "antigravity"
root = Path.cwd()
assert (root / ".synthetic").is_file()
plan = json.loads((root / "identity-plan").read_text())
current = None


def send(**fields):
    print(json.dumps(dict(jsonrpc="2.0", **fields)), flush=True)


for raw in sys.stdin:
    row = json.loads(raw)
    if "method" not in row or "id" not in row:
        continue
    method, params = row["method"], row.get("params", {})
    with (root / "identity-journal").open("a") as log:
        print(json.dumps([method, params.get("sessionId")]), file=log)
    if method == "initialize":
        offered = dict(loadSession=True) if plan["open"] == "session/load" else dict(sessionCapabilities=dict(resume={}))
        send(id=row["id"], result=dict(agentInfo=dict(version="1.5.16"), agentCapabilities=offered))
    elif method == "authenticate":
        send(id=row["id"], result={})
    elif method in ("session/new", plan["open"]):
        if method != "session/new" and plan["lost"]:
            send(id=row["id"], error=dict(code=-32603, message="conversation missing"))
            continue
        current = plan["new"] if method == "session/new" else params["sessionId"]
        send(id=row["id"], result=dict(sessionId=current, configOptions=[
            dict(id="model", currentValue="gemini-4-neon", options=[dict(value="gemini-4-neon")]),
            dict(id="thinking_level", category="thought_level", currentValue="high")]))
    elif method == "session/prompt":
        if plan["prompt"] != "refuse":
            update = dict(sessionUpdate="agent_message_chunk", messageId="m-1",
                          content=dict(type="text", text="synthetic reply"))
            send(method="session/update", params=dict(sessionId=current, update=update))
        if plan["prompt"] == "answer":
            send(id=row["id"], result=dict(stopReason="end_turn", usage=dict(inputTokens=2, outputTokens=1)))
        else:
            send(id=row["id"], error=dict(code=-32603, message="Internal error"))
    else:
        raise AssertionError("unexpected synthetic ACP method")
'''


class Mismatch(Exception):
    """Carries named booleans only."""


def step(prompt, uses, *, saved=None, new=None, lost=False, same=True):
    """One managed attempt. `saved` must be reopened, `new` is what session/new would name, `uses` gets the prompt."""
    return dict(prompt=prompt, uses=uses, saved=saved, new=new, lost=lost, same=same)


CASES = {
    # A restart reopens the peer's conversation under the unchanged local thread, also after either refusal.
    "restart": [
        step("answer", FIRST, new=FIRST, same=False),
        step("answer", FIRST, saved=FIRST),
        step("refuse", FIRST, saved=FIRST),
        step("answer", FIRST, saved=FIRST),
        step("partial", FIRST, saved=FIRST),
        step("answer", FIRST, saved=FIRST),
    ],
    # Nothing ran in the first conversation, so its thread has no record. The next attempt names a new thread.
    "new-refused": [
        step("refuse", FIRST, new=FIRST, same=False),
        step("answer", SECOND, new=SECOND, same=False),
        step("answer", SECOND, saved=SECOND),
    ],
    # Partial output binds the first conversation even though the attempt failed.
    "new-partial": [
        step("partial", FIRST, new=FIRST, same=False),
        step("answer", FIRST, saved=FIRST),
    ],
    # A replacement refused before any work leaves the saved conversation in place.
    "replacement-refused": [
        step("answer", FIRST, new=FIRST, same=False),
        step("refuse", SECOND, saved=FIRST, lost=True, new=SECOND),
        step("answer", FIRST, saved=FIRST),
    ],
    # A replacement that worked takes over, and the local thread still does not change.
    "replacement-partial": [
        step("answer", FIRST, new=FIRST, same=False),
        step("partial", SECOND, saved=FIRST, lost=True, new=SECOND),
        step("answer", SECOND, saved=SECOND),
    ],
    "replacement-answered": [
        step("answer", FIRST, new=FIRST, same=False),
        step("answer", SECOND, saved=FIRST, lost=True, new=SECOND),
        step("answer", SECOND, saved=SECOND),
    ],
}


def saved_rows(root):
    try:
        with closing(sqlite3.connect((root / "runner.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute("SELECT bot,conversation,thread FROM sessions WHERE runtime='antigravity'").fetchall()
    except sqlite3.Error:
        return []


def local(thread):
    try:
        value = uuid.UUID(thread)
    except (AttributeError, TypeError, ValueError):
        return False
    return str(value) == thread and value.version == 4 and not thread.startswith(REMOTE)


def exercise(name, method):
    with integration.fixture(mode="resume") as hub:
        root = hub.root
        (root / "fake-provider").write_text(PEER)
        # Tracebacks from the runner, the peer and the hub can name temporary paths.
        hub.options.update(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        hub.handle_error = lambda *_: hub.errors.append("request")
        original = hub.handle
        at_start, leaks = {}, []

        def handle(path, data, key):
            if REMOTE in json.dumps(data):
                leaks.append(True)
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=CONFIG)]
            if path.endswith("/started"):
                at_start[path.split("/")[1]] = [row[2] for row in saved_rows(root)]
            status, body = original(path, data, key)
            if path == "jobs/claim" and body["attempt"]:
                body["attempt"]["config"] = CONFIG
            return status, body

        hub.handle = handle
        thread, slot = None, None
        for number, want in enumerate(CASES[name], 1):
            aid = f"a{number}"
            (root / "identity-plan").write_text(json.dumps(dict(
                open=method, prompt=want["prompt"], lost=want["lost"], new=want["new"])))
            journal = root / "identity-journal"
            journal.write_text("")
            hub.pending.append("synthetic message")
            try:
                integration.run(hub)
                ran = True
            except (AssertionError, subprocess.SubprocessError):
                ran = False
            calls = [tuple(json.loads(line)) for line in journal.read_text().splitlines()]
            opens = [call for call in calls if call[0] in ("session/new", "session/resume", "session/load")]
            expected = [(method, want["saved"])] if want["saved"] else []
            if want["new"]:
                expected.append(("session/new", None))
            started = hub.starts.get(aid)
            rows = saved_rows(root)
            key = rows[0][:2] if len(rows) == 1 else None
            slot = slot or key
            output = any(row["kind"] == "delta" for row in hub.events[aid].values())
            result = hub.completions.get(aid, {})
            checks = dict(
                runner_exited_cleanly=ran,
                one_attempt=hub.claims == number and len(hub.completions) == number,
                expected_outcome=result.get("outcome") == ("completed" if want["prompt"] == "answer" else "failed"),
                expected_output=output == (want["prompt"] != "refuse"),
                started_is_local_uuid=local(started),
                started_continuity=(started == thread) == want["same"],
                saved_before_started=at_start.get(aid) == [started],
                saved_after_settlement=[row[2] for row in rows] == [started],
                same_session_key=key is not None and key == slot,
                one_provider_process=[call[0] for call in calls].count("initialize") == 1,
                remote_opened_as_expected=opens == expected,
                remote_prompted_once=[call[1] for call in calls if call[0] == "session/prompt"] == [want["uses"]],
                remote_stays_off_the_hub=not leaks,
            )
            if not all(checks.values()):
                raise Mismatch(f"step {number}: " + json.dumps(checks, sort_keys=True))
            thread = started


def main():
    failed = False
    runs = [(name, "session/resume") for name in CASES]
    # A peer without resume is asked to load the same saved conversation.
    runs += [("restart", "session/load"), ("replacement-refused", "session/load"),
             ("replacement-partial", "session/load")]
    for name, method in runs:
        label = f"synthetic Antigravity identity {name} by {method}"
        try:
            exercise(name, method)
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
