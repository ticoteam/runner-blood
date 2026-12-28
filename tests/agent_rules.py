"""Managed standing instructions across changes within a disposable checkout."""
import json
from pathlib import Path
import sys

sys.dont_write_bytecode = True
import integration  # noqa: E402

integration.FAKE = Path(__file__).with_name("fake-agent-rules")
ORIGINAL = "synthetic-file-only original rules\n"
UPDATED = "synthetic-file-only modified rules\n"


def exercise(case, decisions):
    count = len(decisions) - decisions.count("compact")
    with integration.fixture([f"Question {i}" for i in range(count)], "resume") as hub:
        settings = hub.root / "runner.json"
        settings.write_text(json.dumps(dict(json.loads(settings.read_text()), synthetic=dict(follow=True))))
        checkout = hub.root / "instructions" / "fixture"
        checkout.mkdir(parents=True)
        legacy = checkout / "AGENT.md"
        primary = checkout / "AGENTS.md"
        target = checkout / "rules.md"
        if case == "symlink":
            target.write_text(ORIGINAL)
            legacy.symlink_to("rules.md")
        else:
            legacy.write_text(ORIGINAL)
        if case == "preferred":
            primary.write_text(ORIGINAL)
        config = dict(harness="claude-code", runtime="claude")
        original = hub.handle

        def handle(path, data, key):
            if path == f"runners/desired?kind={integration.KIND}":
                return 200, dict(version="0.5.4", features=dict(run_session=True, run_notes=True))
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=config)]
            if path == "jobs/claim" and ("fixture" in data.get("busy_bots", []) or
                                         any(x.startswith("fixture|") for x in data.get("busy_lanes", []))):
                return 200, dict(attempt=None)
            status, result = original(path, data, key)
            if path != "jobs/claim" or not result["attempt"]:
                return status, result
            n = hub.claims - 1
            if case == "symlink" and n == 2:
                target.write_text(UPDATED)
            if case == "missing":
                if n == 2:
                    legacy.unlink()
                if n == 4:
                    legacy.write_text(ORIGINAL)
            if case == "preferred":
                if n == 1:
                    legacy.write_text(UPDATED)
                if n == 2:
                    primary.write_text(UPDATED)
                if n == 4:
                    primary.unlink()
                    primary.symlink_to("AGENT.md")
                if n == 6:
                    primary.unlink()
            row = result["attempt"]
            row.update(config=config, conversation=dict(kind="task", id="room"),
                       task=dict(id="ticket", title="Monitor the build", description="stable-ticket"),
                       pipeline_notes=dict(stage="stable-stage"),
                       _agent_hash="untrusted-hash")
            row["message"].update(id=f"m{n}", from_actor="human:reader", refs={})
            if case == "compaction":
                if n == 2:
                    row["message"]["body"] += " test-mid-turn-compaction"
                if n == 5:
                    row["config"] = dict(config, compact_first=True)
            return status, result

        hub.handle = handle
        integration.run(hub)
        observed = [json.loads(line) for line in (hub.root / "agent-observations").read_text().splitlines()]
        assert [item["action"] for item in observed] == decisions, case
        assert len(hub.completions) == len(hub.starts) == count
        assert all(item["thread"] == hub.starts["a1"] for item in observed)
        assert len(set(hub.starts.values())) == 1
        for n, item in enumerate(row for row in observed if row["action"] != "compact"):
            assert item["index"] == n
            completion = hub.completions[f"a{n+1}"]
            assert completion["outcome"] == "completed", (case, n)
            assert completion["session"]["kind"] == ("resumed" if n else "new")
            # Rules can change independently of the task and its notes.
            repeat = n == 0 or (case == "compaction" and n in (3, 5))
            assert item["task"] == item["stage"] == repeat, (case, n)
            given = repeat or item["action"] == "held+restored"
            assert completion["notes"] == dict(stage="given" if given else "held")
        if case == "symlink":
            assert legacy.is_symlink() and legacy.readlink() == Path("rules.md")
            assert target.read_text() == UPDATED and legacy.read_text() == UPDATED
        if case == "compaction":
            assert hub.completions["a6"]["session"]["why"] == "compacted"
            assert hub.completions["a7"]["session"]["why"] is None


exercise("symlink", ["full", "full", "full"])
exercise("missing", ["full", "held", "full", "full", "full", "held"])
exercise("preferred", ["full", "held", "full", "held", "full", "full", "full", "held"])
exercise("compaction", ["full", "held", "held+restored", "full", "held", "compact", "full", "held"])
print("PASS standing prompt decisions for changed, missing and symlinked rules, recovery and compaction")
