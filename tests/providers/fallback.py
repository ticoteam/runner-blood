"""A fallback changes providers inside the same leased attempt."""
from pathlib import Path
import sqlite3
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import integration  # noqa: E402

integration.FAKE = Path(__file__).with_name("fake-provider")


def run_case(body, should_switch, *, disabled=False):
    with integration.fixture([body]) as hub:
        original = hub.handle

        def handle(path, data, key):
            status, payload = original(path, data, key)
            if path == "jobs/claim" and payload["attempt"]:
                row = payload["attempt"]
                row["config"]["fallback"] = {"off": disabled, "harness": "codex", "model": "substitute"}
                row["history"] = [{"id": "private", "body": "private text", "audience_limited": True}]
            return status, payload

        hub.handle = handle
        integration.run(hub)
        assert hub.claims == 1 and len(hub.starts) == 1 and len(hub.completions) == 1
        result = hub.completions["a1"]
        stages = [line.split()[1] for line in (hub.root / "synthetic-process-events").read_text().splitlines()]
        with sqlite3.connect(hub.root / "runner.sqlite") as db:
            sessions = set(db.execute("SELECT conversation, runtime FROM sessions"))
        assert ("main", "pi") in sessions
        if should_switch:
            assert stages == ["spawn", "primary", "spawn", "new", "handled"], stages
            assert result["text"] == "handled" and result["outcome"] == "completed"
            assert result["tokens_in"] == 13 and result["tokens_out"] == 3
            assert ("main#side:substitute", "codex") in sessions
            events = list(hub.events["a1"].values())
            assert len([e for e in events if e["kind"] == "diagnostic"]) == 1
            assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
        else:
            assert result["outcome"] == "failed"
            assert stages == ["spawn", "primary"]
            assert not any(runtime == "codex" for _, runtime in sessions)


run_case("fallback first", True)
run_case("after tool", False)
run_case("after text", False)
run_case("disabled", False, disabled=True)
print("PASS fallback, retained billing, session separation, no repeat after tool or text")
