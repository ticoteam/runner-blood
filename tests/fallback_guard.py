"""Managed fallback checks with synthetic Pi and Codex peers."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

sys.dont_write_bytecode = True
import integration  # noqa: E402

integration.FAKE = Path(__file__).with_name("fake-fallback-guard")
PI = dict(harness="pi", runtime="pi", model="tico-medium-1.1")
CODEX = dict(harness="codex", runtime="codex", model="gpt-test")
NAMED = dict(harness="pi", model="kimi-k3-fallback", bot_key=True)


def exercise(case, config):
    with integration.fixture(["synthetic work"], mode="resume") as hub:
        (hub.root / "guard-case").write_text(case)
        original = hub.handle

        def handle(path, data, key):
            status, result = original(path, data, key)
            if path == "jobs/claim" and result["attempt"]:
                result["attempt"]["config"] = config
            return status, result

        hub.handle = handle
        integration.run(hub)
        assert hub.claims == 1 and len(hub.completions) == 1
        result = hub.completions["a1"]
        path = hub.root / "guard-events"
        journal = path.read_text().splitlines() if path.exists() else []
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            sessions = sorted(db.execute("SELECT conversation, runtime FROM sessions"))
        if case == "mismatch":
            assert result["outcome"] == "interrupted" and result.get("fallback") is None
            assert not hub.starts and not journal and not sessions
            return

        assert hub.starts == {"a1": "local-a1"}
        expected = ["spawn pi", "prompt " + PI["model"]]
        tools = [event["payload"]["phase"] for event in hub.events["a1"].values() if event["kind"] == "tool"]
        assert tools == {
            "tool": ["tool_execution_start", "tool_execution_end"],
            "crash": ["tool_execution_start"],
            "end": ["tool_execution_end"],
        }.get(case, [])
        if case == "quota":
            side = config.get("fallback", CODEX)
            host, model = side["harness"], side["model"]
            assert journal == expected + ["spawn " + host, "prompt " + model], journal
            assert sessions == [("bot", "pi"), ("bot#side:" + model, host)]
            assert result["outcome"] == "completed" and result["text"] == "handled"
            assert result["fallback"] == host
            assert bool(result.get("primary_limited")) == ("fallback_models" in config)
            return
        assert journal == expected and sessions == [("bot", "pi")]
        assert result["outcome"] == "failed" and result.get("fallback") is None
        if case != "crash":
            assert result["limited"] is True


named = dict(PI, fallback=NAMED)
company = dict(PI, fallback_models=[CODEX])
for policy in (named, company):
    exercise("quota", policy)
    exercise("tool", policy)
for scenario in ("end", "crash", "text"):
    exercise(scenario, named)

old = dict(harness="antigravity", runtime="gemini", model="gemini-4-neon")
exercise("mismatch", old)
exercise("mismatch", dict(old, primary_held="2027-01-02T06:25:00Z", fallback=CODEX))
print("PASS fallback admission, tool activity, partial output, provider loss and incompatible runtime")
