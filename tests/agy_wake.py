"""Text an Antigravity peer says between turns reaches its thread exactly once.

Usage: agy_wake.py RUNNER. Text said before the wake goes in the wake. Text said after it, or cut short by the next
turn, starts that turn's reply. The peer and the hub are synthetic and on loopback only. Failures print named
booleans only, never an identifier, a path or provider output.
"""
import json
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
import integration  # noqa: E402

CONFIG = dict(runtime="antigravity", harness="antigravity", model="gemini-4-neon", fallback={"off": True})
MARKER = "synthetic-private"
CUT = "Tests passed with [redacted]\n\ntwo"

PEER = r'''#!/usr/bin/python3
"""Offline ACP peer that speaks again after its first turn has ended."""
import json
import os
from pathlib import Path
import sys
import threading
import time

assert os.environ["TICO_SYNTHETIC"] == "1" and sys.argv[1] == "antigravity"
root = Path.cwd()
assert (root / ".synthetic").is_file()
case = (root / "wake-case").read_text()
current = "a9000000-0000-4000-8000-000000000001"
output = threading.Lock()


def write(text):
    with output:
        sys.stdout.write(text)
        sys.stdout.flush()


def send(**fields):
    write(json.dumps(dict(jsonrpc="2.0", **fields)) + "\n")


def update(kind, session=None, **fields):
    send(method="session/update", params=dict(sessionId=session or current, update=dict(sessionUpdate=kind, **fields)))


def say(text, session=None):
    update("agent_message_chunk", session, content=dict(type="text", text=text))


def note(*row):
    with (root / "wake-journal").open("a") as log:
        print(json.dumps([os.getpid(), *row]), file=log)


def until(name):
    end = time.monotonic() + 15
    while not (root / name).exists():
        if time.monotonic() > end:
            os._exit(3)
        time.sleep(0.01)


def ask():
    tool = dict(toolCallId="t9")
    if case != "untitled":
        tool["title"] = "Push the branch"
    send(id="late-ask", method="session/request_permission", params=dict(
        sessionId=current, toolCall=tool,
        options=[dict(optionId="allow", kind="allow_once", name="Allow")]))


def late():
    until("go")
    if case in ("untitled", "declined", "held", "ask_first", "speaking", "disabled_next"):
        if case in ("held", "declined", "disabled_next"):
            say("Tests passed.")
            update("usage_update", used=2)
        ask()
        if case == "ask_first":
            say("Pushing now.")
        if case == "speaking":
            say("Pushing now.")
            while not (root / "woken").exists():
                say(".")
                time.sleep(0.08)
        until("woken")
        if case == "ask_first":
            say(" Pushed.")
        if case == "declined":
            until("answered")
        (root / "spoken").touch()
        return
    if case in ("cold", "exited", "inflight", "post_exit", "shutdown", "changed_id"):
        if case in ("inflight", "post_exit", "changed_id"):
            say("In the first wake.")
            update("usage_update", used=2)
            until("woken")
        say("elsewhere", "another-conversation")
        say("Before replacement synthetic-")
        say("private")
        # No usage update or terminal frame for these words.
        write('{"jsonrpc":"2.0","method":"session/')
        (root / "spoken").touch()
        if case in ("exited", "post_exit"):
            os._exit(0)
        return
    if case == "burst":
        import fcntl
        import struct
        import termios
        fcntl.fcntl(1, fcntl.F_SETPIPE_SZ, 1 << 20)
        say("Tests passed with synthetic-")
        frame = dict(jsonrpc="2.0", method="session/update", params=dict(
            sessionId="another-conversation", update=dict(sessionUpdate="agent_message_chunk",
            content=dict(type="text", text="elsewhere " * 90))))
        write((json.dumps(frame) + "\n") * 512)
        say("private")
        ask()
        (root / "spoken").touch()
        until("claiming")
        unread, = struct.unpack("i", fcntl.ioctl(1, termios.FIONREAD, bytes(4)))
        note("queued", unread)
        (root / "counted").touch()
        return
    if case in ("after", "sending"):
        say("Tests passed.")
        update("usage_update", used=2)
        if case == "sending":
            return
        until("woken")
        say("elsewhere", "another-conversation")
        say(" Pushed with synthetic-")
    else:
        say("Tests passed with synthetic-")
    # No usage update follows, so this reply has not ended.
    say("private")
    # Asking before the wake would bring it forward to 2 s and race the next claim.
    if case in ("after", "off"):
        ask()
    if case == "partial":
        write('{"jsonrpc":"2.0","method":"session/')
    (root / "spoken").touch()


for raw in sys.stdin:
    row = json.loads(raw)
    if "method" not in row:
        if row.get("id") == "late-ask":
            outcome = row["result"]["outcome"]
            if outcome["outcome"] == "selected":
                assert outcome["optionId"] == "allow"
            note("answer", outcome["outcome"], (root / "second-claimed").exists(), (root / "woken").exists())
            (root / "answered").touch()
        continue
    if "id" not in row:
        continue
    method, params = row["method"], row["params"]
    note(method)
    if method == "initialize":
        send(id=row["id"], result=dict(agentInfo=dict(version="1.5.16"),
                                       agentCapabilities=dict(sessionCapabilities=dict(resume={}))))
    elif method == "authenticate":
        send(id=row["id"], result={})
    elif method in ("session/new", "session/resume"):
        if case == "changed_id" and (root / "changed").exists():
            if method == "session/resume" and not (root / "replaced").exists():
                assert params["sessionId"] == current
                (root / "replaced").touch()
                send(id=row["id"], error=dict(code=-32603, message="conversation missing"))
                continue
            current = "a9000000-0000-4000-8000-000000000002"
        assert params.get("sessionId") == (current if method == "session/resume" else None)
        send(id=row["id"], result=dict(sessionId=current, configOptions=[
            dict(id="model", currentValue="gemini-4-hydrogen" if (root / "changed").exists() else "gemini-4-neon"),
            dict(id="thinking_level", category="thought_level", currentValue="high")]))
    elif method == "session/prompt":
        assert params["sessionId"] == current
        prompt = params["prompt"][0]["text"]
        word = next(word for word in ("first", "two", "three") if prompt.endswith(word))
        say(word)
        send(id=row["id"], result=dict(stopReason="end_turn", usage=dict(inputTokens=2, outputTokens=1)))
        if word == "first":
            threading.Thread(target=late, daemon=True).start()
    else:
        raise AssertionError("unexpected synthetic ACP method")
'''

# The second turn's reply, how many wakes the hub accepts and how many peers run.
CASES = {
    "after": ("Pushed with [redacted]\n\ntwo", 1, 1),
    # The hub refuses the wake until the next turn holds the process. The wake still arrives, and only there.
    "sending": ("two", 1, 1),
    "cut": (CUT, 0, 1),
    "burst": (CUT, 0, 1),
    # A line cut in half cannot cross into the next turn. Its process is replaced and the text is kept.
    "partial": (CUT, 0, 2),
    # Control: without late replies the same text goes nowhere.
    "off": ("two", 0, 1),
}


class Mismatch(Exception):
    """Carries named booleans only."""


PERMISSIONS = ("held", "declined", "untitled", "ask_first", "speaking", "disabled_next")


def exercise(case):
    deferred = case in PERMISSIONS
    reply, wakes, peers = CASES.get(case, ("two", 1, 1))
    if case == "ask_first":
        reply = "Pushed.\n\ntwo"
    with integration.fixture(["first"], mode="resume") as hub:
        root = hub.root
        (root / "fake-provider").write_text(PEER)
        (root / "wake-case").write_text(case)
        journal = root / "wake-journal"
        journal.touch()
        settings = root / "runner.json"
        options = json.loads(settings.read_text())
        if deferred:
            options.setdefault("synthetic", {})["defer_acp_permissions"] = True
        settings.write_text(json.dumps({**options, "idle_exit_ms": 4100 if deferred else 8000}))
        # Tracebacks from the runner, the peer and the hub can name temporary paths.
        hub.options.update(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        hub.handle_error = lambda *_: hub.errors.append("request")
        original = hub.handle
        posts, accepted, leaks, queued = [], [], [], []

        def rows():
            # The peer may be appending its last line.
            return [json.loads(line) for line in journal.read_text().splitlines(True) if line.endswith("\n")]

        def prompts():
            return sum(row[1] == "session/prompt" for row in rows())

        def queue(word):
            if word not in queued:
                queued.append(word)
                hub.pending.append(word)

        def handle(path, data, key):
            sent = json.dumps(data)
            if MARKER in sent or "elsewhere" in sent:
                leaks.append(True)
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=CONFIG)]
            if path.endswith("/late-reply"):
                posts.append((path, key, sent))
                if case == "sending" and prompts() < 2:
                    queue("two")
                    return 503, dict(code="busy")
                accepted.append(data)
                if deferred and (root / "answered").exists():
                    leaks.append(True)
                (root / "woken").touch()
                return 200, dict(woke=case != "declined")
            if path == "jobs/claim" and (root / "spoken").exists():
                if case == "burst" and "two" not in queued:
                    import time
                    (root / "claiming").touch()
                    until = time.monotonic() + 2
                    while not (root / "counted").exists() and time.monotonic() < until:
                        time.sleep(0.002)
                queue("two")
            status, body = original(path, data, key)
            if path == "jobs/claim" and body["attempt"]:
                if body["attempt"]["id"] == "a2":
                    (root / "second-claimed").touch()
                enabled = case != "off" and (case != "disabled_next" or body["attempt"]["id"] == "a1")
                body["attempt"].update(config=CONFIG, fixture_acp_wakes=enabled)
            if path == "attempts/a1/complete":
                (root / "go").touch()
            if path == "attempts/a2/complete":
                queue("three")
            return status, body

        hub.handle = handle
        try:
            integration.run(hub)
            ran = True
        except (AssertionError, subprocess.SubprocessError):
            ran = False

        def final(aid):
            return hub.completions.get(aid, {}).get("text")

        def streamed(aid):
            return "".join(row["payload"]["text"] for row in hub.events[aid].values()
                           if row["kind"] == "delta" and row["payload"].get("delta_kind") != "thought")

        seen = rows()
        answers = [row[2] for row in seen if row[1] == "answer"]
        opens = [row[1] for row in seen if row[1] in ("session/new", "session/resume")]
        expected_wake = dict(text="Tests passed.", asked=[])
        expected_answers = ["cancelled"] if case in ("after", "off", "burst") else []
        ordered = True
        text_ok = True
        if deferred:
            expected_wake["asked"] = ["an action it gave no name" if case == "untitled" else "Push the branch"]
            if case == "untitled":
                expected_wake["text"] = ""
            if case == "ask_first":
                expected_wake["text"] = "Pushing now."
            if case == "speaking":
                text = accepted[0]["text"] if accepted else ""
                text_ok = text.startswith("Pushing now.") and len(text) > 15
                expected_wake["text"] = text
                # Chunks sent while the wake travels can prefix the next answer.
                actual = final("a2") or ""
                text_ok &= actual.lstrip(".") in ("two", "\n\ntwo")
                reply = actual
            expected_answers = ["cancelled" if case in ("declined", "disabled_next") else "selected"]
            order = [row[1] for row in seen if row[1] in ("session/prompt", "answer")]
            ordered = order == ["session/prompt", "answer", "session/prompt", "session/prompt"]
            ordered &= [row[3:] for row in seen if row[1] == "answer"] == [[case != "declined", True]]
        checks = dict(
            answer_after_wake_and_before_prompt=ordered,
            speaking_did_not_delay_wake=text_ok,
            runner_exited_cleanly=ran,
            three_turns_completed=[hub.completions.get(f"a{n}", {}).get("outcome") for n in (1, 2, 3)]
            == ["completed"] * 3,
            first_turn_unchanged=final("a1") == streamed("a1") == "first",
            next_reply_starts_with_late_text=final("a2") == reply,
            next_stream_matches_reply=streamed("a2") == reply,
            later_turn_does_not_repeat_it=final("a3") == streamed("a3") == "three",
            wakes_accepted=accepted == [expected_wake] * wakes,
            one_wake_request=len(set(posts)) == wakes
            and all(post[:2] == ("attempts/a1/late-reply", "late-reply:a1") for post in posts),
            refused_wake_was_retried=case != "sending" or len(posts) >= 2,
            permission_decision=answers == expected_answers,
            pending_at_claim=case != "burst" or any(row[1] == "queued" and row[2] > 65536 for row in seen),
            final_event=[row["payload"]["text"] for row in hub.events["a2"].values()
                         if row["kind"] == "message" and row["payload"].get("final")] == [reply],
            expected_processes=len({row[0] for row in seen}) == peers,
            same_conversation=opens == ["session/new"] + ["session/resume"] * (peers - 1),
            same_thread=len(hub.starts) == 3 and len(set(hub.starts.values())) == 1,
            private_text_stays_off_the_hub=not leaks,
        )
        if not all(checks.values()):
            raise Mismatch(json.dumps(checks, sort_keys=True))


def main():
    failed = False
    for case in (*PERMISSIONS, *CASES):
        label = f"synthetic Antigravity late text {case}"
        if case == "burst" and sys.platform != "linux":
            print("SKIP Linux pipe sizing", flush=True)
            continue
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
