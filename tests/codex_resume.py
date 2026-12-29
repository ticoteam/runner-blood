"""Codex session continuity across managed restarts with a disposable database."""
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
import sys

sys.dont_write_bytecode = True
import integration  # noqa: E402

integration.FAKE = Path(__file__).with_name("fake-codex-resume")
RESUMED = dict(kind="resumed", why=None, detail=None)
INTERRUPTED = ("Your previous turn in this session was interrupted before it finished (a restart or a Stop), "
               "and it may already have done part of its work. Check what it did (`git status`, `git log`, "
               "`tico task show`) before repeating any step.")


def saved(hub):
    with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
        return db.execute("SELECT thread FROM sessions WHERE bot='fixture' "
                          "AND conversation='task:resume' AND runtime='codex'").fetchall()


@contextmanager
def fixture():
    with integration.fixture(mode="resume") as hub:
        settings = hub.root / "runner.json"
        settings.write_text(json.dumps({**json.loads(settings.read_text()), "synthetic": {"follow": True}}))
        original = hub.handle
        config = dict(harness="codex", runtime="codex", model="gpt-5.5")

        def handle(path, data, key):
            assert "synthetic-hidden-root" not in json.dumps(data)
            if path == f"runners/desired?kind={integration.KIND}":
                return 200, dict(version="0.5.4", features=dict(run_session=True, run_failure=True))
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=config)]
            status, payload = original(path, data, key)
            if path == "jobs/claim" and payload["attempt"]:
                a = payload["attempt"]
                i = int(a["id"][1:])
                a["message"]["id"] = f"m{i}"
                a.update(config=config, task=dict(id="resume", title="Test", checkpoint="synthetic-checkpoint",
                                                 checkpoint_at="2026-10-29T08:00:00Z"))
                if i > 1:
                    a["history"] = [
                        dict(id="old", body="before-cursor"),
                        dict(id=f"m{i-1}", body="previous-cursor"),
                        dict(id="update", body="recent-update"),
                        dict(id="restricted", body="restricted-history", audience_limited=True),
                    ]
            return status, payload

        hub.handle = handle
        yield hub


def turn(hub, case, methods, outcome="completed"):
    (hub.root / "resume-case").write_text(case)
    hub.pending.append("Question " + case)
    aid = f"a{hub.claims+1}"
    integration.run(hub)
    result = hub.completions[aid]
    assert result["outcome"] == outcome and result.get("fallback") is None, case
    log = [json.loads(row) for row in (hub.root / "resume-methods").read_text().splitlines()]
    calls = [row for row in log if row["case"] == case]
    assert [row["method"] for row in calls] == methods, case
    messages = [e["payload"].get("text", "") for e in hub.events[aid].values() if e["kind"] == "diagnostic"]
    return result, calls[-1].get("prompt", ""), messages


def initial(hub):
    _, _, messages = turn(hub, "first", ["thread/start", "turn/start"])
    assert saved(hub) == [("th-old",)]
    assert not any("new session" in msg.lower() for msg in messages)


def refused():
    with fixture() as hub:
        initial(hub)
        result, _, _ = turn(hub, "once", ["thread/resume", "thread/resume", "turn/start"])
        assert result["session"] == RESUMED and saved(hub) == [("th-old",)]
        result, prompt, notices = turn(hub, "twice", [
            "thread/resume", "thread/resume", "thread/start", "turn/start"])
        assert result["session"] == dict(kind="new", why="resume_failed", detail="app server busy")
        assert saved(hub) == [("th-new",)]
        assert any("could not be resumed" in msg and "app server busy" in msg for msg in notices)
        assert "New session:" in prompt and "Where this task stood" in prompt
        assert all(part in prompt for part in ("synthetic-checkpoint", "recent-update", "Question twice"))
        assert all(part not in prompt for part in ("before-cursor", "previous-cursor", "restricted-history"))


def missing(case):
    with fixture() as hub:
        initial(hub)
        methods = ["thread/resume", "thread/start", "turn/start"]
        if case == "die":
            turn(hub, case, methods, "failed")
            assert saved(hub) == [("th-old",)]
            result, _, _ = turn(hub, "recovered", ["thread/resume", "turn/start"])
            assert result["session"] == RESUMED and saved(hub) == [("th-old",)]
        else:
            result, prompt, notices = turn(hub, case, methods)
            assert result["session"] == dict(kind="new", why="not_found", detail=None)
            assert saved(hub) == [("th-new",)]
            assert any("not on this computer" in msg for msg in notices)
            assert "was not on this computer" in prompt


def interrupted():
    with fixture() as hub:
        initial(hub)
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db, db:
            db.execute("INSERT OR REPLACE INTO session_repo_rules VALUES (?,?)", ("interrupted:th-old", "1"))
        result, prompt, _ = turn(hub, "after", ["thread/resume", "turn/start"])
        assert result["session"] == RESUMED and saved(hub) == [("th-old",)]
        assert prompt.count(INTERRUPTED) == 1
        result, prompt, _ = turn(hub, "again", ["thread/resume", "turn/start"])
        assert result["session"] == RESUMED and INTERRUPTED not in prompt


def requirement(case, setting):
    with fixture() as hub:
        methods = ["thread/start"] if case in ("sandbox", "never") else ["thread/start", "turn/start"]
        result, _, _ = turn(hub, case, methods, "failed")
        assert "retryable" not in result and "fallback" not in result and not saved(hub)
        if setting:
            assert result["failure"] == dict(kind="validation_error", code="codex_requirements", retryable=False)
            assert setting in result["text"] and "requirements.toml" in result["text"]
            assert "GranularApprovalConfig" not in result["text"] and "synthetic-hidden-root" not in result["text"]
        else:
            assert "requirements.toml" not in result["text"]
            assert result.get("failure", {}).get("code") != "codex_requirements"


refused()
for mode in ("missing", "absent", "die"):
    missing(mode)
interrupted()
print("PASS Codex resume retry, replacement confirmation and one-shot interruption", flush=True)
for name, expected in {
    "granular": "approval policy `Granular`", "never": "approval policy `Never`",
    "workspace": "sandbox mode `WorkspaceWrite`", "sandbox": "sandbox mode `DangerFullAccess`",
    "other": "", "model": "", "busy": "",
}.items():
    requirement(name, expected)
print("PASS Codex managed requirement failures and unrelated errors")
