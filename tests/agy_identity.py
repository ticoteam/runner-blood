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
changes = []
if plan["effort"]:
    assert sys.argv[2:] == ["acp", "--gemini-dir", ".", "--app-data-dir", "antigravity-cli"]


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
        assert params == dict(methodId="oauth-personal")
        send(id=row["id"], result={})
    elif method in ("session/new", plan["open"]):
        options = dict(cwd=".", mcpServers=[])
        if method != "session/new":
            options["sessionId"] = params["sessionId"]
        assert params == options
        if method != "session/new" and plan["lost"]:
            send(id=row["id"], error=dict(code=-32603, message="conversation missing"))
            continue
        current = plan["new"] if method == "session/new" else params["sessionId"]
        model = dict(id="model", currentValue="gemini-4-neon",
                     options=[dict(value="gemini-4-neon"), dict(value="gemini-4-hydrogen")])
        effort = dict(id="thinking_level", category="thought_level", currentValue="high")
        if plan["effort"]:
            changes = [("model", "gemini-4-hydrogen"), ("thinking_level", plan["effort"])]
        send(id=row["id"], result=dict(sessionId=current, configOptions=[model, effort]))
    elif method == "session/set_config_option":
        field, target = changes.pop(0)
        assert params == dict(sessionId=current, configId=field, value=target)
        (model if field == "model" else effort)["currentValue"] = target
        send(id=row["id"], result=dict(configOptions=[model, effort]))
    elif method == "session/prompt":
        assert not changes
        if plan["prompt"] != "refuse":
            update = dict(sessionUpdate="agent_message_chunk", messageId="m-1",
                          content=dict(type="text", text=plan.get("reply", "synthetic reply")))
            send(method="session/update", params=dict(sessionId=current, update=update))
        if plan.get("hold"):
            import time
            Path("prompt-pending").touch()
            until = time.monotonic() + 12
            while not Path("answer-now").exists():
                assert time.monotonic() < until
                time.sleep(0.01)
        if plan["prompt"] == "answer":
            send(id=row["id"], result=dict(stopReason="end_turn", usage=dict(inputTokens=2, outputTokens=1)))
        else:
            send(id=row["id"], error=dict(code=-32603, message="Internal error"))
        if plan.get("die_parked") and method == "session/prompt":
            import signal
            import time
            word = params["prompt"][0]["text"].splitlines()[-1]
            with open("identity-prompts", "a") as log:
                print(os.getpid(), word, file=log)
            if word == "one":
                until = time.monotonic() + 5
                while not Path("settled").exists():
                    assert time.monotonic() < until
                    time.sleep(0.01)
                fd = int(os.environ["HUB_TOKEN"].rsplit("/", 1)[1])
                assert os.pread(fd, 160, 0) == b""
                Path("blank").touch()
                os.kill(os.getpid(), signal.SIGKILL)
        # The keeper fixture leaves a helper holding stdout after the peer exits.
        if plan.get("leave_helper"):
            import fcntl
            import signal
            import time
            signal.alarm(20)
            if os.fork() == 0:
                signal.alarm(20)
                signal.signal(signal.SIGTERM, signal.SIG_IGN)
                lock = open("locks/helper", "x")
                fcntl.flock(lock, fcntl.LOCK_EX)
                Path("ready").touch()
                while True:
                    signal.pause()
            while not Path("exit-peer").exists():
                time.sleep(0.01)
            os._exit(0)
    else:
        raise AssertionError("unexpected synthetic ACP method")
'''


class Mismatch(Exception):
    """Carries named booleans only."""


def step(prompt, uses, *, saved=None, new=None, lost=False, same=True):
    """One managed attempt. `saved` must be reopened, `new` is what session/new would name, `uses` gets the prompt."""
    return dict(prompt=prompt, uses=uses, saved=saved, new=new, lost=lost, same=same)


CASES = {
    "effort": [step("answer", FIRST, new=FIRST, same=False), step("answer", FIRST, saved=FIRST)],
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


def pairing(root, thread):
    with closing(sqlite3.connect((root / "runner.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("SELECT digest FROM session_repo_rules WHERE thread=?", ("acp-conversation:" + thread,)).fetchall()
        owed = db.execute("SELECT count(*) FROM session_repo_rules WHERE thread LIKE 'acp-history:%' AND digest='owed'").fetchone()[0]
        return [row[0] for row in rows], owed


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
                return 200, [dict(bot="fixture", runner_id="test", config=config)]
            if path.endswith("/started"):
                at_start[path.split("/")[1]] = [row[2] for row in saved_rows(root)]
            status, body = original(path, data, key)
            if path == "jobs/claim" and body["attempt"]:
                body["attempt"]["config"] = config
            return status, body

        hub.handle = handle
        thread, slot = None, None
        for number, want in enumerate(CASES[name], 1):
            aid = f"a{number}"
            effort = ("medium", "xhigh")[number - 1] if name == "effort" else None
            config = dict(CONFIG, model="gemini-4-hydrogen", reasoning_effort=effort) if effort else CONFIG
            reply = ("one", "two")[number - 1] if effort else "synthetic reply"
            (root / "identity-plan").write_text(json.dumps(dict(
                open=method, effort=effort, reply=reply, prompt=want["prompt"], lost=want["lost"], new=want["new"])))
            journal = root / "identity-journal"
            journal.write_text("")
            hub.pending.append(reply if effort else "synthetic message")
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
            finals = [row["payload"]["text"] for row in hub.events[aid].values()
                      if row["kind"] == "message" and row["payload"].get("final")]
            result = hub.completions.get(aid, {})
            remote = want["saved"] if want["prompt"] == "refuse" else want["uses"]
            bindings, owed = pairing(root, started or "")
            checks = dict(
                durable_binding=bindings == ([remote] if remote else []),
                history_owed=owed == int(want["lost"] and want["prompt"] == "partial"),
                effort_requested=sum(method_name == "session/set_config_option" for method_name, _ in calls)
                == (2 if effort else 0),
                runner_exited_cleanly=ran,
                one_attempt=hub.claims == number and len(hub.completions) == number,
                expected_outcome=result.get("outcome") == ("completed" if want["prompt"] == "answer" else "failed"),
                expected_output=output == (want["prompt"] != "refuse"),
                final_message=want["prompt"] != "answer" or finals == [reply],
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


def killed_parked():
    import os
    with integration.fixture(["one"], mode="resume") as hub:
        root = hub.root
        hub.options.update(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        (root / "fake-provider").write_text(PEER)
        settings = root / "runner.json"
        settings.write_text(json.dumps({**json.loads(settings.read_text()), "idle_exit_ms": 2600}))
        plan = dict(open="session/resume", prompt="answer", effort=None, lost=False,
                    new=FIRST, reply="one", die_parked=True)
        (root / "identity-plan").write_text(json.dumps(plan))
        original = hub.handle
        prompts = root / "identity-prompts"

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=CONFIG)]
            if path == "jobs/claim" and hub.claims == 1 and (root / "blank").exists() and not hub.pending:
                pid = int(prompts.read_text().split()[0])
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    (root / "identity-plan").write_text(json.dumps(dict(plan, reply="two")))
                    hub.pending.append("two")
            status, body = original(path, data, key)
            if path == "jobs/claim" and body["attempt"]:
                body["attempt"]["config"] = CONFIG
            if path == "attempts/a1/complete":
                (root / "settled").touch()
            return status, body

        hub.handle = handle
        integration.run(hub)
        lines = [line.split() for line in prompts.read_text().splitlines()]
        assert [line[1] for line in lines] == ["one", "two"] and lines[0][0] != lines[1][0]
        assert hub.starts["a1"] == hub.starts["a2"]
        assert pairing(root, hub.starts["a2"]) == ([FIRST], 0)
        calls = [json.loads(line) for line in (root / "identity-journal").read_text().splitlines()]
        assert [name for name, _ in calls].count("initialize") == 2
        assert [row for row in calls if row[0].startswith("session/")] == [
            ["session/new", None], ["session/prompt", FIRST],
            ["session/resume", FIRST], ["session/prompt", FIRST]]
        assert hub.completions["a2"]["outcome"] == "completed"
        assert [e["payload"]["text"] for e in hub.events["a2"].values()
                if e["kind"] == "message" and e["payload"].get("final")] == ["two"]


def missing_pair():
    # Model an interrupted start or an imported row without a conversation.
    with integration.fixture(mode="resume") as hub:
        hub.options.update(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        (hub.root / "fake-provider").write_text(PEER)
        journal = hub.root / "identity-journal"
        journal.write_text("")
        (hub.root / "identity-plan").write_text(json.dumps(dict(
            open="session/resume", prompt="answer", effort=None, lost=False, new=FIRST)))
        original = hub.handle

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=CONFIG)]
            status, body = original(path, data, key)
            if path == "jobs/claim" and body["attempt"]:
                attempt = body["attempt"]
                attempt["config"] = CONFIG
                attempt["require_existing_session"] = attempt["id"] == "a2"
            return status, body

        hub.handle = handle
        hub.pending.append("first")
        integration.run(hub)
        old = hub.starts["a1"]
        assert local(old) and pairing(hub.root, old) == ([FIRST], 0)
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db, db:
            db.execute("DELETE FROM session_repo_rules WHERE thread=?", ("acp-conversation:" + old,))
        journal.write_text("")
        hub.pending.append("required")
        integration.run(hub)
        assert hub.completions["a2"]["outcome"] == "failed" and "a2" not in hub.starts
        assert not journal.read_text() and [row[2] for row in saved_rows(hub.root)] == [old]
        hub.pending.append("ordinary")
        integration.run(hub)
        fresh = hub.starts["a3"]
        assert local(fresh) and old != fresh and pairing(hub.root, fresh) == ([FIRST], 0)
        assert [json.loads(line)[0] for line in journal.read_text().splitlines()] == [
            "initialize", "authenticate", "session/new", "session/prompt"]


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
    try:
        killed_parked()
    except Exception:
        print("FAIL synthetic Antigravity lost parked peer", flush=True)
        failed = True
    else:
        print("PASS synthetic Antigravity lost parked peer", flush=True)
    try:
        missing_pair()
    except Exception:
        print("FAIL synthetic Antigravity unpaired thread", flush=True)
        failed = True
    else:
        print("PASS synthetic Antigravity unpaired thread", flush=True)
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
