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
        assert ("bot", "pi") in sessions
        if should_switch:
            assert stages == ["spawn", "primary", "spawn", "new", "handled"], stages
            assert result["text"] == "handled" and result["outcome"] == "completed"
            assert result["fallback"] == "codex" and "primary_limited" not in result and "primary_held" not in result
            assert result["tokens_in"] == 13 and result["tokens_out"] == 3
            assert ("bot#side:substitute", "codex") in sessions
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



def held_case(mode):
    with integration.fixture(["fallback first"]) as hub:
        original = hub.handle
        starts = []

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [{"bot": "fixture", "runner_id": "test", "config": {"harness": "claude-code"}}]
            if path == "attempts/a1/started":
                starts.append(key)
                if mode == "refused":
                    return 409, {"error": {"code": "refuse_start", "message": "Synthetic stop"}}
            status, payload = original(path, data, key)
            if path == "jobs/claim" and payload["attempt"]:
                named = {"harness": "demonstration-missing" if mode == "missing" else "codex", "model": "substitute"}
                config = {"runtime": "claude", "harness": "claude-code", "model": "fixture",
                          "primary_held": "2027-01-02T06:25:00Z",
                          "fallback": {"off": True} if mode == "off" else named}
                payload["attempt"].update(bot="fixture", config=config)
            return status, payload

        hub.handle = handle
        integration.run(hub)
        assert len(hub.completions) == 1
        completion = hub.completions["a1"]
        assert completion.get("primary_held") is True
        journal = hub.root / "synthetic-process-events"
        records = [(row["kind"], row["payload"]) for row in hub.events["a1"].values()]
        if mode == "ready":
            assert starts == ["started:a1"] and hub.starts == {"a1": "side-a1-1"}
            assert completion["outcome"] == "completed" and completion["text"] == "handled"
            assert completion["fallback"] == "codex"
            assert [line.split()[1] for line in journal.read_text().splitlines()] == ["spawn", "new", "handled"]
            with sqlite3.connect(hub.root / "runner.sqlite") as db:
                assert list(db.execute("SELECT conversation, runtime FROM sessions")) == [("bot#side:substitute", "codex")]
            return
        assert not journal.exists() and not hub.starts
        if mode == "refused":
            assert starts == ["started:a1"] and completion["outcome"] == "interrupted"
            assert not completion.get("limited") and not completion.get("fallback")
            assert not any(kind == "error" for kind, _ in records)
            return
        assert not starts and completion["outcome"] == "failed" and completion["limited"] is True
        prefix = "claude login held (usage limit)"
        if mode == "missing":
            error = prefix + "; its fallback demonstration-missing did not start on this computer"
            assert records == [
                ("diagnostic", {"text": prefix + " until 06:25 UTC; running this turn on demonstration-missing",
                                "fallback": "demonstration-missing"}),
                ("diagnostic", {"text": "RuntimeError: fallback harness interrupted; inspect local runner"}),
                ("error", {"error": error, "limit": True}),
            ], records
        else:
            error = prefix + " until 06:25 UTC, and no fallback is ready on this computer"
            assert records == [("error", {"error": error, "limit": True})]
        assert completion["text"] == error and not completion.get("fallback")


for case in ("missing", "off", "refused", "ready"):
    held_case(case)
print("PASS held primary, unavailable fallback before start, explicit refusal, and direct side-session launch")
