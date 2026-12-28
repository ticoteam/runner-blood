"""Isolated child rosters and post-turn output from the synthetic ACP peer."""
from contextlib import closing
import json
import sqlite3

from continuation import bound


def exercise(integration, claim_sequence, session):
    with integration.fixture(["acp-child"], mode="resume") as hub:
        with closing(sqlite3.connect(hub.root / f"synthetic-acp-{session}.db")) as db, db:
            db.execute("PRAGMA journal_mode=DELETE")
            db.execute("PRAGMA application_id=0x46414350")
            db.execute("CREATE TABLE roster(root TEXT PRIMARY KEY, snapshot TEXT)")
        claim_sequence(hub, "antigravity", {"a1": {"fixture_acp_steps": session}})
        previous = hub.handle

        def child(path, data, key):
            if path == "attempts/a1/inputs" and (hub.root / "child-replied").exists():
                if any(row["kind"] == "tool" for row in hub.events["a1"].values()):
                    assert not hub.completions
                    (hub.root / "release-acp").touch()
            return previous(path, data, key)

        hub.handle = child
        integration.run(hub)
        assert (hub.root / "release-acp").exists()
        assert hub.completions["a1"]["text"] == "child done"
        assert hub.completions["a1"]["outcome"] == "completed"
        assert [(e["payload"]["input"], e["payload"]["output"])
                for e in hub.events["a1"].values() if e["kind"] == "tokens"] == [(6, 2)]
        # The roster file is the peer's, so it is found by the peer's conversation.
        bound(hub, hub.starts["a1"], session)

    with integration.fixture(["acp-wake"], mode="resume") as hub:
        config = hub.root / "runner.json"
        config.write_text(json.dumps({**json.loads(config.read_text()), "idle_exit_ms": 5400}))
        claim_sequence(hub, "antigravity", {"a1": {"fixture_acp_wakes": True}, "a2": {}})
        previous = hub.handle
        wakes = []
        kept = []

        def detached(path, data, key):
            if path == "attempts/a1/late-reply":
                assert hub.completions["a1"]["text"] == "first"
                assert key == "late-reply:a1" and not wakes
                assert data == {"text": "late [redacted]", "asked": ["Run [redacted]"]}
                wakes.append(key)
                return 200, {"woke": False}
            status, answer = previous(path, data, key)
            if path == "attempts/a1/complete":
                (hub.root / "release-acp").touch()
            if path == "runners/heartbeat":
                current = data.get("kept_sessions")
                if current:
                    assert current == ["a1"] and "a1" in hub.completions
                elif kept and kept[-1] == ["a1"]:
                    assert wakes
                    hub.pending.append("followup")
                kept.append(current)
            return status, answer

        hub.handle = detached
        integration.run(hub)
        assert wakes == ["late-reply:a1"] and ["a1"] in kept and kept[-1] is None
        assert hub.completions["a2"]["text"] == "followup" and hub.starts["a2"] == hub.starts["a1"]
        bound(hub, hub.starts["a1"], session)
        assert "foreign-output" not in str(hub.events) and "synthetic-private" not in str(hub.events)
        journal = (hub.root / "synthetic-process-events").read_text().splitlines()
        assert [line.split()[1] for line in journal] == ["spawn", "new", "acp-wake", "refused", "spawn", "resume", "followup"]
    print("PASS ACP child roster, parked wake, scrubbed permission and safe handoff", flush=True)
