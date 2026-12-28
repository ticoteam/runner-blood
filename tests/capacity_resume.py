"""Run all five real backoffs once, then branch the settled local state."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys

sys.dont_write_bytecode = True
import integration  # noqa: E402

integration.FAKE = Path(__file__).with_name("fake-capacity-resume")
THREAD = "th-capacity"


def saved(root):
    with closing(sqlite3.connect(root / "runner.sqlite")) as db:
        return db.execute("SELECT bot,conversation,runtime,thread FROM sessions").fetchall()


def snapshot(source, target):
    # The predecessor runner has already exited, and the target hasn't
    # started. Copy its database only, not the process journal or settings.
    uri = (source / "runner.sqlite").as_uri() + "?mode=ro"
    path = target / "runner.sqlite"
    with closing(sqlite3.connect(uri, uri=True)) as source_db, closing(sqlite3.connect(path)) as branch:
        source_db.backup(branch)
    path.chmod(0o600)
    assert saved(target) == [("fixture", "task:capacity", "codex", THREAD)]


def attempt(hub, case):
    first = case in ("capacity", "ordinary")
    hub.claims = 0 if first else 1
    aid = "a1" if first else "a2"
    hub.pending.append("synthetic request " + case)
    (hub.root / "capacity-case").write_text(case)
    path = hub.root / "runner.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "synthetic": {"follow": True}}))
    config = dict(harness="codex", runtime="codex", model="gpt-5.5")
    if case in ("other", "compact", "compact-refused"):
        config["compact_first"] = True
    original = hub.handle
    started = []
    renewals = []

    def handle(path, data, key):
        if path == f"runners/desired?kind={integration.KIND}":
            return 200, dict(version="0.5.4", features=dict(capacity_continue=True, run_session=True))
        if path == "runners/assignments":
            return 200, [dict(bot="fixture", runner_id="test", config=config)]
        if path.endswith("/started"):
            started.append((key, data["thread_id"]))
        if path.endswith("/renew"):
            renewals.append(path)
        status, payload = original(path, data, key)
        if path == "jobs/claim" and payload["attempt"]:
            row = payload["attempt"]
            assert row["id"] == aid
            row.update(bot="fixture", config=config, lease_seconds=180, task=dict(id="capacity"),
                       conversation=dict(id="room"), session_epoch=int(case == "cleared"))
            if not first:
                row["continue_thread"] = "another-thread" if case == "other" else THREAD
        return status, payload

    hub.handle = handle
    if case == "capacity":
        subprocess.run([integration.RUNNER, "run"], **hub.options, check=True, timeout=130)
        assert not hub.errors and hub.heartbeat and len(renewals) >= 4
    else:
        integration.run(hub)
    told = "local-" + aid if first or case == "other" else THREAD
    assert started == [("started:" + aid, told)], case
    assert list(hub.completions) == [aid]
    result = hub.completions[aid]
    assert not result.get("fallback")
    log = hub.root / "capacity-log"
    rows = [json.loads(row) for row in log.read_text().splitlines()] if log.exists() else []
    methods = [row["method"] for row in rows]
    assert all(row["thread"] == THREAD for row in rows if row["method"] not in ("spawn", "thread/start"))
    assert len({row["pid"] for row in rows}) == int(bool(rows))
    expected_saved = [] if case == "cleared" else [("fixture", "task:capacity", "codex", THREAD)]
    assert saved(hub.root) == expected_saved, case
    if first:
        count = 6 if case == "capacity" else 1
        assert methods == ["spawn", "thread/start"] + ["turn/start"] * count
        if case == "capacity":
            assert result["outcome"] == "failed" and result["continues"] is True
            turns = rows[2:]
            assert [row["inputs"] for row in turns] == [1, 0, 0, 0, 0, 0]
            for left, right, seconds in zip(turns, turns[1:], (2, 4, 8, 16, 30)):
                assert right["at"] - left["at"] >= seconds - 0.1
            events = list(hub.events[aid].values())
            retries = [e["payload"]["error"] for e in events if e["kind"] == "error"
                       and "retrying" in e["payload"].get("error", "")]
            assert retries == [f"Model overloaded, retrying ({i}/5)" for i in range(1, 6)]
            tools = [e["payload"]["status"] for e in events if e["kind"] == "tool"]
            assert tools == ["started", "completed"] * 6
        else:
            assert result["outcome"] == "completed"
    else:
        assert not result.get("continues")
        if case in ("continue", "compact"):
            assert result["outcome"] == "completed" and result["text"] == "continued"
            assert result["session"] == dict(kind="resumed", why="compacted" if case == "compact" else None,
                                              detail=None)
        else:
            assert result["outcome"] == "interrupted" and "held for review" in result["text"]
        expected = {
            "continue": ["spawn", "thread/resume", "turn/start"],
            "missing": ["spawn", "thread/resume"],
            "refused": ["spawn", "thread/resume", "thread/resume"],
            "cleared": [],
            "other": [],
            "compact": ["spawn", "thread/resume", "thread/compact/start", "turn/start"],
            "compact-refused": ["spawn", "thread/resume", "thread/compact/start"],
        }
        assert methods == expected[case], (case, methods)
    print("PASS", case, "processes", methods.count("spawn"), "provider requests", len(methods) - methods.count("spawn"),
          "turns", methods.count("turn/start"), flush=True)


for original, branches in [
    ("capacity", ("continue", "missing", "refused", "cleared", "compact", "compact-refused")),
    ("ordinary", ("other",)),
]:
    with integration.fixture() as predecessor:
        attempt(predecessor, original)
        for branch_name in branches:
            with integration.fixture() as successor:
                snapshot(predecessor.root, successor.root)
                attempt(successor, branch_name)
