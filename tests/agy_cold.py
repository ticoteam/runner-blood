"""Retire a parked peer mid-reply. Lose both acknowledgements and restart."""
from contextlib import closing
import json
import sqlite3
import subprocess
import sys
import threading
import time

sys.dont_write_bytecode = True
import integration
from agy_wake import CONFIG, MARKER, PEER


def exercise(case):
    with integration.fixture(["first"], mode="resume") as hub:
        root = hub.root
        (root / "fake-provider").write_text(PEER)
        (root / "wake-case").write_text(case)
        settings = root / "runner.json"
        settings.write_text(json.dumps(dict(json.loads(settings.read_text()), idle_exit_ms=5000)))
        hub.options.update(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        hub.handle_error = lambda *_: hub.errors.append("handler")
        hub.completion_bytes, hub.wake_bytes = [], []
        normal = hub.handle
        wake, completion, resume = threading.Event(), threading.Event(), threading.Event()
        accepted, leaks, starts = {}, [], []
        tail = "Before replacement [redacted]"
        submitted = case in ("inflight", "post_exit")
        expected = "In the first wake." if submitted or case == "changed_id" else tail
        reply = tail + "\n\ntwo" if submitted else "two"

        claim = case not in ("post_exit", "shutdown")

        def outbox(pattern="acp-wake:*"):
            with closing(sqlite3.connect((root / "runner.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
                return db.execute("SELECT thread,digest FROM session_repo_rules WHERE thread GLOB ?", (pattern,)).fetchall()

        def handle(path, data, key):
            sent = json.dumps(data)
            if MARKER in sent or "elsewhere" in sent:
                leaks.append(True)
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=CONFIG)]
            if path.endswith("/started"):
                starts.append(key)
            if path.endswith("/late-reply"):
                assert (path, key) == ("attempts/a1/late-reply", "late-reply:a1")
                assert accepted.setdefault(key, data) == data == dict(text=expected, asked=[])
                (root / "woken").touch()
                if not resume.is_set():
                    wake.set()
                    return 503, {}
                return 200, {"woke": True}
            if claim and path == "jobs/claim" and hub.claims == 1 and (root / "spoken").exists() and not hub.pending:
                (root / "changed").touch()
                hub.pending.append("two")
            if path == "attempts/a2/complete" and not resume.is_set():
                completion.set()
                return 503, {}
            status, answer = normal(path, data, key)
            if path == "jobs/claim" and answer["attempt"]:
                config = CONFIG if hub.claims == 1 else dict(CONFIG, model="gemini-4-hydrogen")
                answer["attempt"].update(config=config, fixture_acp_wakes=True)
            if path == "attempts/a1/complete":
                (root / "go").touch()
            return status, answer

        def calls():
            return [json.loads(line)[1] for line in (root / "wake-journal").read_text().splitlines()]

        hub.handle = handle
        if case == "shutdown":
            # Idle shutdown precedes the 20 second quiet timer.
            settings.write_text(json.dumps(dict(json.loads(settings.read_text()), idle_exit_ms=1200)))
            integration.run(hub)
            assert (root / "spoken").exists() and hub.claims == 1 and not hub.wake_bytes
            [(key, body)] = outbox()
            assert key == "acp-wake:a1" and json.loads(body) == dict(text=tail, asked=[])
            settings.write_text(json.dumps(dict(json.loads(settings.read_text()), idle_exit_ms=5000)))
            claim = True
        elif not claim:
            # The first process has exited after adding words to an already
            # submitted wake. Crash before another claim can take those words.
            with subprocess.Popen([integration.RUNNER, "run"], **hub.options) as first:
                try:
                    assert wake.wait(9)
                    end = time.monotonic() + 4
                    while not outbox("acp-tail:*"):
                        assert first.poll() is None and time.monotonic() < end
                        time.sleep(.01)
                    [(key, body)] = outbox("acp-tail:*")
                    assert key == "acp-tail:" + hub.starts["a1"] and json.loads(body)[-1] == tail
                    assert MARKER not in body and hub.claims == 1
                finally:
                    if first.poll() is None:
                        first.kill()
                    first.wait(timeout=5)
            claim = True
        with subprocess.Popen([integration.RUNNER, "run"], **hub.options) as process:
            try:
                assert completion.wait(12), "second completion"
                assert wake.wait(4), "unacknowledged wake"
                assert outbox() == [("acp-wake:a1", hub.wake_bytes[0][1].decode())], "frozen bytes"
                assert calls().count("initialize") == 2 and calls().count("session/resume") == 1, "cold resume"
                assert calls().count("session/prompt") == 2, "prompt count"
                assert "a2" not in hub.completions
                if case == "changed_id":
                    assert (root / "replaced").exists() and len(outbox("acp-tail:*")) == 1
                else:
                    assert outbox("acp-tail:*") == []
            finally:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=5)
        resume.set()
        hub.pending.append("three")
        settings.write_text(json.dumps(dict(json.loads(settings.read_text()), idle_exit_ms=2300)))
        integration.run(hub)
        assert outbox() == [] and len(accepted) == 1, "acknowledged outbox"
        assert len(hub.wake_bytes) >= 2 and len(set(hub.wake_bytes)) == 1, "wake replay"
        receipts = [body for key, body in hub.completion_bytes if key == "complete:a2"]
        assert len(receipts) >= 2 and len(set(receipts)) == 1, "completion replay"
        assert starts == ["started:a1", "started:a2", "started:a3"] and len(set(hub.starts.values())) == 1
        assert calls().count("session/prompt") == 3 and calls().count("session/new") == 1 + (case == "changed_id")
        for aid, text in zip(("a1", "a2", "a3"), ("first", reply, "three")):
            result = hub.completions[aid]
            assert result["outcome"] == "completed" and result["text"] == text, "final"
            assert "".join(row["payload"]["text"] for row in hub.events[aid].values()
                           if row["kind"] == "delta") == text, "stream"
        assert not leaks
        before = len(hub.wake_bytes)
        integration.run(hub)
        assert len(hub.wake_bytes) == before and calls().count("session/prompt") == 3, "quiet restart"


if __name__ == "__main__":
    for mode in ("shutdown", "changed_id", "post_exit", "cold", "exited", "inflight"):
        try:
            exercise(mode)
        except Exception as exc:
            point = exc.__traceback__
            while point.tb_next:
                point = point.tb_next
            sys.exit(f"FAIL cold ACP {mode} {type(exc).__name__} line {point.tb_lineno}")
        print(f"PASS cold ACP {mode} lost receipts replay once without repeating prompts", flush=True)
