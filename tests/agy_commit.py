"""Observe the remote binding before the prompt ends and while its completion is unaccepted."""
from contextlib import closing
import json
import sqlite3
import subprocess
import sys
import threading
import time

sys.dont_write_bytecode = True
from agy_identity import CONFIG, FIRST, SECOND, PEER, local, pairing, saved_rows  # noqa: E402
import integration  # noqa: E402


def check(mode):
    stage = "setup"
    try:
        with integration.fixture(["setup"], mode="resume") as hub:
            root = hub.root
            (root / "fake-provider").write_text(PEER)
            hub.options.update(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            hub.handle_error = lambda *_: hub.errors.append("handler")
            journal = root / "identity-journal"
            plan = root / "identity-plan"
            db_uri = (root / "runner.sqlite").as_uri() + "?mode=ro"
            pending, release, delta = threading.Event(), threading.Event(), threading.Event()
            hub.completion_bytes = []
            original = hub.handle
            starts, accepted = [], []

            def handle(path, data, key):
                if path == "runners/assignments":
                    return 200, [dict(bot="fixture", runner_id="test", config=CONFIG)]
                if path.endswith("/started"):
                    starts.append(key)
                if path == "attempts/a2/complete":
                    if not release.is_set():
                        pending.set()
                        release.wait(10)
                        return 503, {}
                    accepted.append(key)
                status, body = original(path, data, key)
                if path == "jobs/claim" and body["attempt"]:
                    body["attempt"]["config"] = CONFIG
                if path == "attempts/a2/events" and any(r["kind"] == "delta" for r in data["events"]):
                    delta.set()
                return status, body

            def saved():
                with closing(sqlite3.connect(db_uri, uri=True)) as db:
                    return db.execute("SELECT phase,completion FROM attempts WHERE id='a2'").fetchone()

            def prepare(prompt, new, replace):
                plan.write_text(json.dumps(dict(prompt=prompt, new=new, lost=replace,
                                               hold=replace, effort=None, open="session/resume")))
                journal.write_text("")

            def calls():
                return [json.loads(line) for line in journal.read_text().splitlines()]

            hub.handle = handle
            prepare("answer", FIRST, False)
            integration.run(hub)
            thread = hub.starts["a1"]
            assert local(thread) and pairing(root, thread) == ([FIRST], 0)
            with closing(sqlite3.connect(root / "runner.sqlite")) as db, db:
                db.execute("INSERT OR REPLACE INTO session_cursors VALUES(?,?)", (thread, "prior-message"))

                if mode == "atomic":
                    # Refuse only the history write, after the pair was staged.
                    db.execute("""CREATE TRIGGER deny_history BEFORE INSERT ON session_repo_rules
                                  WHEN NEW.thread LIKE 'acp-history:%' AND NEW.digest='owed'
                                  BEGIN SELECT RAISE(ABORT, 'synthetic refusal'); END""")

            prepare("partial" if mode == "atomic" else mode, SECOND, True)
            hub.pending.append("replacement")
            expected = ([FIRST], 0) if mode == "refuse" else ([SECOND], 1)
            stage = "pending prompt"
            with subprocess.Popen([integration.RUNNER, "run"], **hub.options) as proc:
                try:
                    deadline = time.monotonic() + 8
                    while not (root / "prompt-pending").exists():
                        assert proc.poll() is None and time.monotonic() < deadline
                        time.sleep(0.01)
                    if mode != "refuse":
                        assert delta.wait(5)
                    assert not pending.is_set() and not saved()[1]
                    assert hub.starts["a2"] == thread and [r[2] for r in saved_rows(root)] == [thread]
                    if mode == "atomic":
                        stage = "rolled back pairing"
                        assert pairing(root, thread) == ([FIRST], 0)
                        with closing(sqlite3.connect(root / "runner.sqlite")) as db, db:
                            db.execute("DROP TRIGGER deny_history")
                    else:
                        assert pairing(root, thread) == expected
                    with closing(sqlite3.connect(db_uri, uri=True)) as db:
                        assert db.execute("SELECT message FROM session_cursors WHERE thread=?", (thread,)).fetchone() == ("prior-message",)
                    stage = "held completion"
                    (root / "answer-now").touch()
                    assert pending.wait(6) and "a2" not in hub.completions
                    if mode == "answer":
                        expected = ([SECOND], 0)
                    assert pairing(root, thread) == expected and delta.is_set() == (mode != "refuse")
                    phase, receipt = saved()
                    assert phase != "synced" and json.loads(receipt)["outcome"] == ("completed" if mode == "answer" else "failed")
                    before = journal.read_bytes()
                    assert [r for r in calls() if r[0] == "session/prompt"] == [["session/prompt", SECOND]]
                finally:
                    if proc.poll() is None:
                        proc.kill()
                    proc.wait(timeout=5)
                    release.set()
            stage = "restart"
            assert pairing(root, thread) == expected
            integration.run(hub)
            assert journal.read_bytes() == before and starts == ["started:a1", "started:a2"]
            copies = [body for key, body in hub.completion_bytes if key == "complete:a2"]
            assert len(copies) >= 2 and len(set(copies)) == 1 and accepted == ["complete:a2"]
            assert saved() == ("synced", receipt) and json.loads(receipt) == hub.completions["a2"]
            stage = "next turn"
            prepare("answer", None, False)
            hub.pending.append("next")
            integration.run(hub)
            assert hub.starts["a3"] == thread and hub.completions["a3"]["outcome"] == "completed"
            assert [r for r in calls() if r[0].startswith("session/")] == [
                ["session/resume", expected[0][0]], ["session/prompt", expected[0][0]]]
            assert pairing(root, thread) == (expected[0], 0)
        print("PASS synthetic ACP pairing", mode, flush=True)
        return True
    except Exception as error:
        print("FAIL synthetic ACP pairing", mode, stage, type(error).__name__, flush=True)
        return False


if __name__ == "__main__":
    sys.exit(not all([check(mode) for mode in ("partial", "refuse", "answer", "atomic")]))
