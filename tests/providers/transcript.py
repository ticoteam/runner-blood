"""A failed plan switch leaves the room cursor available to a later claim."""
import fcntl
import json
from pathlib import Path
import sqlite3


def bound(hub):
    with sqlite3.connect(hub.root / "runner.sqlite") as db:
        return db.execute("SELECT thread FROM sessions WHERE bot='fixture' AND conversation='bot:subscriptions' "
                          "AND runtime='claude-code'").fetchone()[0]


def marks(hub):
    with sqlite3.connect(hub.root / "runner.sqlite") as db:
        return db.execute("SELECT count(*) FROM session_repo_rules WHERE thread LIKE 'refused:%' "
                          "AND digest='1'").fetchone()[0]


def exercise(integration, claim, feature):
    original_fake = integration.FAKE
    integration.FAKE = Path(__file__).with_name("fake-transcript")
    try:
        run(integration, claim, feature)
        upgrade(integration, claim, feature)
    finally:
        integration.FAKE = original_fake
    print("PASS rejected transcript, cleanup, restart, held continuation and durable handoff", flush=True)


def upgrade(integration, claim, feature):
    with integration.fixture(mode="resume") as hub:
        integration.run(hub)
        with sqlite3.connect(hub.root / "runner.sqlite") as db:
            db.execute("INSERT INTO sessions VALUES ('fixture','bot:subscription:old','claude','legacy-id')")
            db.execute("INSERT INTO session_repo_rules VALUES ('refused:legacy-id','1')")
            db.execute("INSERT INTO session_cursors VALUES ('legacy-id','seen')")
        claim(hub, "claude-code", {"a1": {
            "subscriptions": [dict(id="old", runtime="claude")],
            "run_header": "probe-phase-9",
            "history": [dict(id="seen", body="before-marker"), dict(id="later", body="after-marker")],
        }})
        feature(hub)
        hub.pending.append("upgrade")
        integration.run(hub)
        assert hub.completions["a1"]["outcome"] == "completed"
        assert hub.completions["a1"]["session"] == {
            "kind": "new", "why": "resume_failed", "detail": "the provider refused its transcript"}
        assert hub.starts == {"a1": "local-a1"} and bound(hub) == "local-a1"


def run(integration, claim, feature):
    cases = {f"a{i}": dict(
        subscriptions=[{"id": "first" if i == 1 else "next", "runtime": "claude", "revision": 1}],
        run_header=f"probe-phase-{i}", message=dict(id=f"m{i}", body="question"),
    ) for i in range(1, 9)}
    cases["a3"].update(continue_thread="local-a1")
    cases["a4"]["config"] = dict(harness="claude-code", fixture_spawn_failure="claude-code", fallback={"off": True})
    cases["a5"].update(
        message=dict(id="m5", body="replacement-question"), after="m2",
        history=[dict(id="m0", body="too-old"), dict(id="m1", body="previous-question"),
                 dict(id="own", body="own-answer", from_actor="bot:fixture", same_session=True),
                 dict(id="m2", body="handoff-message"), dict(id="private", body="restricted", audience_limited=True)],
    )
    with integration.fixture(["first", "refuse"], mode="resume") as hub:
        claim(hub, "claude-code", cases)
        feature(hub, capacity_continue=True)
        normal = hub.handle
        unlocked = []

        def handle(path, data, key):
            assert "synthetic-private-detail" not in json.dumps(data)
            if path in ("attempts/a2/complete", "attempts/a7/complete"):
                with (hub.root / "synthetic-refusal-lock").open("r") as fp:
                    fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    unlocked.append(path)
            return normal(path, data, key)

        hub.handle = handle
        integration.run(hub)
        assert hub.completions["a1"]["outcome"] == "completed"
        assert hub.completions["a2"]["outcome"] == "failed"
        assert bound(hub) == "local-a1" and marks(hub) == 1
        assert unlocked == ["attempts/a2/complete"]
        assert sum(e["kind"] == "diagnostic" and "refused this session's transcript" in e["payload"]["text"]
                   for e in hub.events["a2"].values()) == 1
        hub.pending.extend(["strict", "failed-spawn"])
        integration.run(hub)
        assert hub.completions["a3"]["outcome"] == "interrupted"
        assert "held for review" in hub.completions["a3"]["text"]
        assert hub.completions["a4"]["outcome"] == "failed"
        assert bound(hub) == "local-a1" and marks(hub) == 1
        hub.pending.append("replacement")
        integration.run(hub)
        assert hub.completions["a5"]["outcome"] == "completed"
        assert hub.completions["a5"]["session"] == {
            "kind": "new", "why": "resume_failed", "detail": "the provider refused its transcript"}
        assert bound(hub) == "local-a5"
        hub.pending.extend(["resume", "acted", "resume-again"])
        integration.run(hub)
        assert hub.completions["a6"]["session"]["kind"] == "resumed"
        assert hub.completions["a7"]["outcome"] == "failed" and marks(hub) == 1
        assert any(e["kind"] == "message" for e in hub.events["a7"].values())
        assert hub.completions["a8"]["session"]["kind"] == "resumed"
        assert hub.completions["a8"]["outcome"] == "completed"
        assert unlocked == ["attempts/a2/complete", "attempts/a7/complete"]
        lines = (hub.root / "synthetic-refusal-stages").read_text().splitlines()
        assert [stage.split()[0] for stage in lines] == ["1", "2", "5", "6", "7", "8"]
        assert lines[0:4] == ["1 --session-id", "2 --resume", "5 --session-id", "6 --resume"]
        assert lines[-1] == "8 --resume"
