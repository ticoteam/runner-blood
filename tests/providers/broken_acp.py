"""Release an unusable synthetic ACP conversation, then replay its room once."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from continuation import bound


LOCAL = "10ca1000-0000-4000-8000-000000000001"
OLD = "00000000-0000-4000-8000-000000000001"
NEW = "00000000-0000-4000-8000-000000000002"
BROKEN = ("Antigravity's saved conversation can no longer be sent to the model. "
          "The next message starts a new Antigravity conversation with this thread's context")


def record(hub, remote, *, restore=False, history=False):
    with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
        sessions = list(db.execute("SELECT thread FROM sessions WHERE bot='fixture' AND runtime='antigravity'"))
        assert sessions == [(LOCAL,)]
        assert db.execute("SELECT thread,digest FROM session_repo_rules WHERE thread LIKE 'acp-conversation:%'").fetchall() == (
            [] if remote is None else [("acp-conversation:" + LOCAL, remote)])
        for key, owed in (("acp-restore:%", restore), ("acp-history:%", history)):
            count, = db.execute("SELECT count(*) FROM session_repo_rules WHERE thread LIKE ? AND digest='owed'",
                                (key,)).fetchone()
            assert count == int(owed), key
    if remote:
        bound(hub, LOCAL, remote)


def exercise(integration, claim):
    previous = integration.FAKE
    integration.FAKE = Path(__file__).with_name("fake-broken-acp")
    try:
        for mode in ("ended", "silent", "malformed", "partial", "refused", "superseded"):
            run(integration, claim, mode)
    finally:
        integration.FAKE = previous
    print("PASS indexed ACP errors, silent peer, strict refusal, full history and malformed step", flush=True)


def run(integration, claim, mode):
    with integration.fixture(mode="resume") as hub:
        integration.run(hub)
        (hub.root / "synthetic-step-mode").write_text(mode)
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db, db:
            db.execute("INSERT INTO sessions VALUES ('fixture','bot','antigravity',?)", (LOCAL,))
            db.execute("INSERT INTO session_repo_rules VALUES (?,?)", ("acp-conversation:" + LOCAL, OLD))
        with closing(sqlite3.connect(hub.root / f"synthetic-acp-{OLD}.db")) as db, db:
            db.execute("PRAGMA journal_mode=DELETE")
            db.execute("PRAGMA application_id=0x46414350")
            db.execute("CREATE TABLE steps(idx INTEGER PRIMARY KEY, step_type INTEGER, step_payload BLOB)")
            db.execute("INSERT INTO steps(step_type,step_payload) VALUES (15,X'')")
        replay = dict(after="older", history=[
            dict(id="first", body="before-cursor"), dict(id="older", body="own-reply",
                 from_actor="bot:fixture", same_session=True),
            dict(id="hidden", body="private-filtered", audience_limited=True),
            dict(id="latest", body="recent")])
        claim(hub, "antigravity", {
            "a1": dict(fixture_acp_steps=OLD),
            "a2": dict(require_existing_session=True),
            "a3": replay, "a4": dict(replay, require_existing_session=mode == "partial"), "a5": replay,
        })
        hub.pending.append("first")
        integration.run(hub)
        assert hub.completions["a1"]["outcome"] == "failed" and hub.starts["a1"] == LOCAL, mode
        assert "synthetic-private-step" not in json.dumps([hub.events, hub.completions])
        if mode == "malformed":
            record(hub, OLD)
            return
        assert hub.completions["a1"]["text"] == BROKEN, mode
        if mode == "superseded":
            record(hub, NEW)
            return
        record(hub, None, restore=True)
        hub.pending.append("must-continue")
        integration.run(hub)
        assert hub.completions["a2"]["outcome"] == "failed" and "a2" not in hub.starts
        record(hub, None, restore=True)
        hub.pending.append("try-again")
        integration.run(hub)
        failed = mode in ("partial", "refused")
        assert hub.completions["a3"]["outcome"] == ("failed" if failed else "completed")
        assert hub.starts["a3"] == LOCAL
        record(hub, None if mode == "refused" else NEW, restore=failed, history=mode == "partial")
        expected = ["session/resume", "session/new"]
        if mode == "refused":
            expected.append("session/new")
        for number in range(4, 6 if failed else 5):
            aid = f"a{number}"
            hub.pending.append("follow-up")
            integration.run(hub)
            assert hub.completions[aid]["outcome"] == "completed" and hub.starts[aid] == LOCAL
            record(hub, NEW)
        calls = (hub.root / "synthetic-step-open").read_text().splitlines()
        assert calls == expected + ["session/resume"] * (2 if mode == "partial" else 1), mode
