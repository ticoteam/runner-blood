"""Opt-in synthetic ACP snapshots. No provider data or external paths."""
from contextlib import closing
import sqlite3


def exercise(integration, claim_sequence, session):
    for case in ("recover", "before", "again", "before-second", "rpc", "cancel", "auth", "quota",
                 "stale", "superseded", "symlink", "hardlink", "missing", "unmarked", "disabled", "wrong"):
        prompt = "acp-log-" + case
        with integration.fixture([prompt], mode="resume") as hub:
            log = hub.root / f"synthetic-acp-{session}.db"
            target = hub.root / "synthetic-link-target" if case in ("symlink", "hardlink") else log
            if case != "missing":
                with closing(sqlite3.connect(target)) as db, db:
                    db.execute("PRAGMA journal_mode=DELETE")
                    if case != "unmarked":
                        db.execute("PRAGMA application_id=0x46414350")
                    db.execute("CREATE TABLE steps(idx INTEGER PRIMARY KEY, step_type INTEGER, step_payload BLOB)")
                    db.execute("INSERT INTO steps(step_type,step_payload) VALUES (15,X'')")
                    db.execute("INSERT INTO steps(step_type,step_payload) VALUES (17,?)",
                               (b"Error 404, Message: previous, Status: NOT_FOUND",))
                snapshot = target.read_bytes()
            if case == "symlink":
                log.symlink_to(target.name)
            elif case == "hardlink":
                import os
                os.link(target, log)
            expected = session[:-1] + "9" if case == "wrong" else session
            entry = {} if case == "disabled" else {"fixture_acp_steps": expected}
            claim_sequence(hub, "antigravity", {"a1": entry})
            integration.run(hub)
            result = hub.completions["a1"]
            rows = list(hub.events["a1"].values())
            stages = [line.split()[1] for line in (hub.root / "synthetic-process-events").read_text().splitlines()]
            continued = case in ("recover", "again", "before-second", "rpc")
            assert stages == ["spawn", "new", prompt] + (["continue"] if continued else []), case
            failed = case in ("before", "again", "before-second", "rpc", "auth", "quota")
            outcome = "failed" if failed else "interrupted" if case == "cancel" else "completed"
            assert result["outcome"] == outcome, case
            assert "example-detail" not in str(result) + str(rows), case
            spent = (120, 10) if continued and case != "rpc" else (100, 7)
            charges = [e["payload"] for e in rows if e["kind"] == "tokens"]
            assert [(e["input"], e["output"]) for e in charges] == [spent], case
            assert (result["tokens_in"], result["tokens_out"]) == spent, case
            if case == "recover":
                answer = prompt + "\n\ncontinue"
                assert result["text"] == answer
                assert [r["payload"]["text"] for r in rows if r["kind"] == "message" and r["payload"]["final"]] == [answer]
            if case in ("before", "again", "before-second"):
                hint = "the model is unknown or not allowed for this account: " if case == "before" else ""
                assert result["text"] == "Antigravity stopped this turn: HTTP 404 NOT_FOUND: " + hint + "Requested entity was not found."
            if case == "rpc":
                assert "Antigravity backend unavailable" in result["text"]
            if case == "auth":
                assert "401" in result["text"] and not result.get("limited")
            if case == "quota":
                assert "QUOTA_EXHAUSTED" in result["text"] and result.get("limited")
            if case == "missing":
                assert not log.exists()
            if case in ("symlink", "hardlink", "stale"):
                assert target.read_bytes() == snapshot
            assert not list(hub.root.glob("synthetic-acp-*.db-*"))
    print("PASS ACP snapshot bounds, one continuation, accounting and refusal handling", flush=True)
