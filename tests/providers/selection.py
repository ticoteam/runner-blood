"""Run the CLI with archived Codex threads, skill inputs and display settings."""
import json
from pathlib import Path


def exercise(integration, claim):
    previous = integration.FAKE
    integration.FAKE = Path(__file__).with_name("fake-selection")
    try:
        for host in ("codex", "claude-code"):
            run(integration, claim, host)
    finally:
        integration.FAKE = previous
    print("PASS archived thread, skill selection, display settings, reuse and Claude tool progress", flush=True)


def verify_progress(hub):
    rows = list(hub.events["a5"].values())
    assert "private-" not in json.dumps(rows)
    signals = [e["payload"] for e in rows if e["kind"] == "delta"]
    assert [(e["delta_kind"], e["text"]) for e in signals] == [("thought", "")]
    visible = [e for e in rows if e["kind"] in ("message", "tool")]
    assert [e["kind"] for e in visible] == ["message"] + ["tool"] * 7
    intro = visible[0]["payload"]
    assert intro["progress"] is True and intro["final"] is False
    assert intro["text"] == "Saving notes." and intro["item_id"] == "m:thinking"
    tools = [e["payload"] for e in visible[1:]]
    assert [(e["item_id"], e["tool"], e["status"], e.get("summary")) for e in tools] == [
        ("w", "Write", "started", ""), ("w", "Write", "started", "notes.md"),
        ("w", "Write", "completed", None),
        ("mcp", "mcp__tico__task_list", "started", ""), ("mcp", "mcp__tico__task_list", "completed", None),
        ("shell", "Bash", "started", "gh"), ("shell", "Bash", "completed", None)]
    assert tools[5]["outside_actions"] == ["merge pull request"]


def run(integration, claim, host):
    cases = {}
    for i, (level, style) in enumerate(((None, "Default"), (" low ", "Concise"), ("low", "Concise"),
                                        ("HIGH", None), ("bad", "Concise")), 1):
        config = dict(harness=host, verbosity=level, output_style=style, reasoning_effort="high")
        if host == "codex":
            config["model"] = "gpt-5.5"
            config["output_style"] = "Concise"
        cases[f"a{i}"] = dict(config=config)
    size = len(cases)
    with integration.fixture(["hi"] * size, mode="resume") as hub:
        claim(hub, host, cases)
        integration.run(hub)
        journal = [line.split() for line in (hub.root / "synthetic-selection").read_text().splitlines()]
        by_attempt = {aid: [method for a, _, method in journal if aid == a] for aid in cases}
        for i in range(1, size + 1):
            aid = f"a{i}"
            row = hub.completions[aid]
            if aid == "a4" and host == "codex":
                assert row["outcome"] == "failed" and "restore the requested thread" in row["text"]
            elif aid == "a5" and host == "claude-code":
                assert row["outcome"] == "completed" and row["text"] == ""
                verify_progress(hub)
            else:
                assert row["outcome"] == "completed" and row["text"] == "answer", (host, aid)
        assert "private-arguments" not in json.dumps(hub.events)
        assert "private-root" not in json.dumps(hub.events)
        tools = [e["payload"] for e in hub.events["a1"].values() if e["kind"] == "tool"]
        if host == "codex":
            assert by_attempt["a2"] == ["initialize", "thread/resume", "thread/unarchive", "thread/resume", "turn/start"]
            assert by_attempt["a3"] == ["turn/start"]
            assert by_attempt["a4"] == ["initialize", "thread/resume", "thread/unarchive"]
            assert by_attempt["a5"] == ["initialize", "thread/resume", "turn/start"]
            assert hub.starts["a2"] == hub.starts["a5"] == "th-7"
            base = dict(thread_id="th-7", turn_id="turn-a1", tool="Skill", item_id="skill:u1:brief", parent_id=None)
            assert [e for e in tools if e["tool"] == "Skill"] == [
                dict(base, summary="", status="started", skill="brief"), dict(base, status="completed")]
        else:
            calls = {e["item_id"]: e for e in tools if e["status"] == "started"}
            assert calls["s1"]["tool"] == "Skill" and calls["s1"]["skill"] == "brief"
            assert all("skill" not in calls[name] for name in ("s2", "s3"))
            assert calls["s4"]["tool"] == "mcp__repo__run" and calls["s4"]["summary"] == ""
            assert calls["s5"]["summary"] == "note.txt"
            pids = [pid for aid, pid, method in journal]
            assert len(pids) == 5 and pids[0] != pids[1] == pids[2] != pids[3] != pids[4]
