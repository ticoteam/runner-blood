#!/usr/bin/python3
"""Verify provider state parity: durable Antigravity legacy remote-only binding migration,
complete login-switch invalidation, and full fallback refusal history."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import uuid

sys.dont_write_bytecode = True

LEGACY_REMOTE = "a9000000-0000-4000-8000-000000000077"
CONFIG = dict(runtime="antigravity", harness="antigravity", model="gemini-4-neon", fallback={"off": True})

PEER = r'''#!/usr/bin/python3
import json
import os
from pathlib import Path
import sys

assert os.environ["TICO_SYNTHETIC"] == "1" and sys.argv[1] == "antigravity"
root = Path.cwd()
assert (root / ".synthetic").is_file()


def send(**fields):
    print(json.dumps(dict(jsonrpc="2.0", **fields)), flush=True)


current = None
for raw in sys.stdin:
    row = json.loads(raw)
    if "method" not in row or "id" not in row:
        continue
    method, params = row["method"], row.get("params", {})
    with (root / "migration-journal").open("a") as log:
        print(json.dumps([method, params.get("sessionId")]), file=log)
    if method == "initialize":
        send(id=row["id"], result=dict(agentInfo=dict(version="1.5.16"),
                                       agentCapabilities=dict(sessionCapabilities=dict(resume={}))))
    elif method == "authenticate":
        send(id=row["id"], result={})
    elif method == "session/resume":
        current = params["sessionId"]
        send(id=row["id"], result=dict(sessionId=current, configOptions=[
            dict(id="model", currentValue="gemini-4-neon"),
            dict(id="thinking_level", category="thought_level", currentValue="high")]))
    elif method == "session/prompt":
        send(method="session/update", params=dict(sessionId=current, update=dict(
            sessionUpdate="agent_message_chunk", messageId="m-migrated",
            content=dict(type="text", text="migrated reply"))))
        send(id=row["id"], result=dict(stopReason="end_turn", usage=dict(inputTokens=3, outputTokens=2)))
    else:
        raise AssertionError(f"unexpected {method}")
'''


def is_v4_uuid(text):
    try:
        parsed = uuid.UUID(text)
    except (AttributeError, TypeError, ValueError):
        return False
    return str(parsed) == text and parsed.version == 4


def check_acp_legacy_migration():
    import integration
    with integration.fixture(mode="resume") as hub:
        root = hub.root
        (root / "fake-provider").write_text(PEER)
        (root / "fake-provider").chmod(0o700)
        hub.options.update(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # Initialize schema via an idle run, then seed a legacy remote-only Antigravity row.
        integration.run(hub)
        with closing(sqlite3.connect(root / "runner.sqlite")) as db, db:
            db.execute("INSERT INTO sessions VALUES ('fixture', 'bot', 'antigravity', ?)", (LEGACY_REMOTE,))
            db.execute("INSERT INTO session_cursors VALUES (?, 'm-legacy-9')", (LEGACY_REMOTE,))
            db.execute("INSERT INTO session_sizes VALUES (?, 4, 900)", (LEGACY_REMOTE,))
            db.execute("INSERT INTO session_repo_rules VALUES (?, 'digest-legacy')", (LEGACY_REMOTE,))

        original = hub.handle
        leaks = []

        def handle(path, data, key):
            if LEGACY_REMOTE in json.dumps(data):
                leaks.append(path)
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=CONFIG)]
            status, body = original(path, data, key)
            if path == "jobs/claim" and body["attempt"]:
                body["attempt"]["config"] = CONFIG
                body["attempt"]["require_existing_session"] = True
            return status, body

        hub.handle = handle
        hub.pending.append("resume legacy")
        integration.run(hub)
        assert not leaks, leaks
        assert hub.completions["a1"]["outcome"] == "completed"
        assert hub.completions["a1"]["text"] == "migrated reply"
        migrated_local = hub.starts["a1"]
        assert is_v4_uuid(migrated_local) and migrated_local != LEGACY_REMOTE
        calls = [json.loads(line) for line in (root / "migration-journal").read_text().splitlines()]
        assert ["session/resume", LEGACY_REMOTE] in calls and ["session/prompt", LEGACY_REMOTE] in calls
        with closing(sqlite3.connect(root / "runner.sqlite")) as db:
            row = db.execute("SELECT thread FROM sessions WHERE bot='fixture' AND runtime='antigravity'").fetchone()
            assert row == (migrated_local,)
            pair = db.execute("SELECT digest FROM session_repo_rules WHERE thread=?",
                              ("acp-conversation:" + migrated_local,)).fetchone()
            assert pair == (LEGACY_REMOTE,)
            local_mark = db.execute("SELECT digest FROM session_repo_rules WHERE thread=?",
                                    ("acp-local:" + migrated_local,)).fetchone()
            assert local_mark == ("1",)
            assert db.execute("SELECT message FROM session_cursors WHERE thread=?", (LEGACY_REMOTE,)).fetchone() is None
            assert db.execute("SELECT digest FROM session_repo_rules WHERE thread=?", (migrated_local,)).fetchone() == ("digest-legacy",)
            assert db.execute("SELECT turns FROM session_sizes WHERE thread=?", (migrated_local,)).fetchone() is not None
        # Removing the pairing on an already-local thread must NOT re-migrate it.
        with closing(sqlite3.connect(root / "runner.sqlite")) as db, db:
            db.execute("DELETE FROM session_repo_rules WHERE thread=?", ("acp-conversation:" + migrated_local,))
        hub.pending.append("broken local pair")
        integration.run(hub)
        assert hub.completions["a2"]["outcome"] == "failed" and "a2" not in hub.starts
    print("PASS durable Antigravity legacy remote-only binding migration", flush=True)


def check_login_switch_invalidation(binary):
    now = 1_800_000_000
    flags = dict(sources=True, models=True)
    with tempfile.TemporaryDirectory(prefix="blood-runner-login-switch-", dir="/tmp") as work:
        (Path(work) / ".synthetic").touch()
        ops = [
            dict(op="plan", runtime="claude", plan="max", now=now),
            dict(op="usage", runtime="claude", window_minutes=10080, used_percent=40, resets_at=now + 3600, now=now),
            dict(op="remember_models", runtime="claude", models=["claude-opus", "claude-sonnet"], now=now),
            dict(op="start_read", runtime="claude", now=now),
            dict(op="read", runtime="claude", generation=0, now=now, flags=flags,
                 reply=dict(loggedIn=True, email="ops@example.invalid", subscriptionType="max", orgName="Acme")),
            # Same email + org on another plan preserves windows and cached models.
            dict(op="start_read", runtime="claude", now=now + 600),
            dict(op="read", runtime="claude", generation=0, now=now + 600, flags=flags,
                 reply=dict(loggedIn=True, email="ops@example.invalid", subscriptionType="pro", orgName="Acme")),
            # Switching email invalidates windows, models, rejections, and bumps both generations.
            dict(op="reject", runtime="claude", now=now + 600),
            dict(op="start_read", runtime="claude", now=now + 1200),
            dict(op="read", runtime="claude", generation=0, now=now + 1200, flags=flags,
                 reply=dict(loggedIn=True, email="lab@example.invalid", subscriptionType="max", orgName="Acme")),
            # Switching org on same email also invalidates.
            dict(op="remember_models", runtime="claude", generation=1, models=["claude-opus"], now=now + 1200),
            dict(op="usage", runtime="claude", generation=1, window_minutes=10080, used_percent=25,
                 resets_at=now + 7200, now=now + 1200),
            dict(op="start_read", runtime="claude", now=now + 1800),
            dict(op="read", runtime="claude", generation=1, now=now + 1800, flags=flags,
                 reply=dict(loggedIn=True, email="lab@example.invalid", subscriptionType="max", orgName="OtherOrg")),
        ]
        res = subprocess.run([binary, "accounts"], cwd=work, input=json.dumps(dict(operations=ops)),
                             capture_output=True, text=True, check=True, timeout=15)
        rows = json.loads(res.stdout)
        assert rows[4]["weekly"]["used_percent"] == 40 and rows[4]["reported_models"] == ["claude-opus", "claude-sonnet"]
        assert rows[6]["weekly"]["used_percent"] == 40 and rows[6]["models_generation"] == 0
        assert "weekly" not in rows[9] and "reported_models" not in rows[9]
        assert not rows[9]["rejected"] and rows[9]["generation"] == 1 and rows[9]["models_generation"] == 1
        assert "weekly" not in rows[13] and "reported_models" not in rows[13]
        assert rows[13]["generation"] == 2 and rows[13]["models_generation"] == 2
    print("PASS complete login-switch invalidation (pre-read preservation, email/org/kind switches, models)", flush=True)


def check_fallback_refusal_history(binary):
    with tempfile.TemporaryDirectory(prefix="blood-runner-refusals-", dir="/tmp") as work:
        cfg = dict(
            runtime="claude", model="claude-main", bot="beta",
            fallback_models=[
                dict(runtime="codex", model="gpt-5"),
                dict(runtime="antigravity", model="gemini-4-neon"),
            ],
        )
        ops = [
            dict(op="record", runtime="pi", profile="", bot="alpha", reason="permission_error", attempt_id="a1", now=1000),
            dict(op="check", runtime="pi", profile="", bot="alpha", now=1299),
            dict(op="check", runtime="pi", profile="", bot="beta", now=1299),
            dict(op="check", runtime="pi", profile="", bot="alpha", now=1300),
            dict(op="record", runtime="codex", profile="", bot="alpha", reason="auth_rejected", attempt_id="a2", now=1200),
            dict(op="select", now=1250, used=["claude"], config=cfg),
            dict(op="invalidate_login", runtime="codex", profile="", reason="login_switch", now=1260),
            dict(op="select", now=1265, used=["claude"], config=cfg),
            dict(op="history", now=1350),
        ]
        res = subprocess.run([binary, "catalog"], cwd=work,
                             input=json.dumps(dict(action="refusal_history", operations=ops)),
                             capture_output=True, text=True, check=True, timeout=15)
        rows = json.loads(res.stdout)
        assert rows[1]["refused"] is True and rows[2]["refused"] is False and rows[3]["refused"] is False
        # Codex refusal from bot alpha blocks bot beta and routes to Antigravity with trace reason "refused".
        d1 = rows[5]["decision"]
        assert d1["selected"]["runtime"] == "antigravity"
        assert d1["skipped"] == [dict(runtime="codex", model="gpt-5", slot="codex", named=False, reason="refused")]
        # After login switch invalidation, Codex is selectable again.
        assert rows[6]["cleared"] == 1
        d2 = rows[7]["decision"]
        assert d2["selected"]["runtime"] == "codex" and d2["skipped"] == []
        # Full chronological history retains both expired and cleared entries.
        hist = rows[8]["history"]
        assert len(hist) == 2
        assert hist[0]["state"] == "expired" and hist[0]["attempt_id"] == "a1"
        assert hist[1]["state"] == "cleared" and hist[1]["cleared_reason"] == "login_switch"
    print("PASS full fallback refusal history, scoping, expiry, trace reasons and login-switch clearing", flush=True)


if __name__ == "__main__":
    binary = Path(sys.argv[1]).resolve()
    check_acp_legacy_migration()
    check_login_switch_invalidation(binary)
    check_fallback_refusal_history(binary)
