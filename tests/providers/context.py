"""Synthetic context files. All fixtures live under a private guarded root."""
from difflib import SequenceMatcher
import json
from pathlib import Path
import subprocess
import sys
import tempfile

runner = Path(sys.argv[1]).resolve(strict=True)


def check(action, bot="fixture", **kwargs):
    proc = subprocess.run(
        [runner, "bot-context"], cwd=home, input=json.dumps({"action": action, "bot": bot, **kwargs}),
        capture_output=True, text=True, timeout=10, env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
    )
    assert proc.returncode == 0, (action, proc.returncode)
    return json.loads(proc.stdout)


with tempfile.TemporaryDirectory(prefix="blood-runner-context-", dir="/tmp") as temp:
    home = Path(temp)
    (home / ".synthetic").touch()
    root = home / "instructions" / "fixture"
    root.mkdir(parents=True)
    target = home / "sentinel"
    target.write_text("unchanged")
    file = root / "notes.md"
    file.symlink_to(target)
    assert check("read", path="notes.md")["text"] is None
    assert check("write", path="notes.md", text="fixture")["ok"]
    assert target.read_text() == "unchanged" and not file.is_symlink()
    assert check("read", path="notes.md")["text"] == "fixture"
    assert check("remove", path="notes.md")["ok"] and not file.exists()
    file.symlink_to(target)
    assert check("remove", path="notes.md")["ok"] and target.read_text() == "unchanged"
    (root / "ref").symlink_to(home, target_is_directory=True)
    for path in ["../out.md", "ref/out.md", ".git/config.md", "nested//file.md"]:
        assert not check("write", path=path, text="bad")["ok"]
    assert not (home / "out.md").exists()
    assert not check("status")["checkout"]
    (root / ".git").write_text("gitdir: synthetic")
    assert check("status")["checkout"]
    (root / ".git").unlink()
    (root / ".git").mkdir()
    assert check("status")["checkout"]

    payload = [{"path": "AGENTS.md", "content": "fixture policy"}]
    assert not check("bootstrap", files=payload)["eligible"]
    for slug in ("assistant", "botops", "librarian"):
        assert check("bootstrap", bot=slug, files=payload)["changed"] == ["AGENTS.md"]
        assert not check("bootstrap", bot=slug, files=payload)["changed"]
    templated = {"template": "service"}
    assert check("refresh", config=templated, files=payload)["unpushed"]
    assert not check("refresh", config=templated, files=payload)["changed"]

    skills = root / ".claude" / "skills"
    commands = root / ".claude" / "commands"
    for name in ("first", "hidden", "invalid", "unnamed"):
        (skills / name).mkdir(parents=True)
    (skills / "first" / "SKILL.md").write_text(
        "---\nname: 'draft'\ndescription: >-\n  Draft a\n  weekly report\nargument-hint: [date]\n---\nprivate body")
    (skills / "hidden" / "SKILL.md").write_text("---\nuser-invocable: FALSE\n---\n")
    (skills / "invalid" / "SKILL.md").write_text("---\nname: -unsafe\n---\n")
    (skills / "unnamed" / "SKILL.md").write_text("no header")
    (commands / "ops").mkdir(parents=True)
    (commands / "ops" / "Report.md").write_text("---\ndescription: " + "猫" * 90 + "\n---")
    (commands / "compact.md").write_text("built-in takes priority")
    (commands / "linked.md").symlink_to(target)
    (commands / "shadow").symlink_to(commands, target_is_directory=True)
    builtin = {"name": "compact", "help": "Built in", "args": "", "kind": "harness"}
    assignment = {"bot": "fixture", "config": {"harness": "claude-code"}, "probe": {"commands": [builtin]}}
    discovered = check("commands", assignments=[assignment])["bots"]["fixture"]["commands"]
    assert discovered == [
        builtin, {"name": "draft", "help": "Draft a weekly report", "args": "[date]", "kind": "harness"},
        {"name": "report", "help": "猫" * 79 + "…", "args": "", "kind": "harness"},
    ]
    codex = {**assignment, "config": {"harness": "codex"}}
    assert check("commands", assignments=[codex])["bots"]["fixture"]["commands"] == [builtin]
    for index in range(35):
        (commands / f"task{index}.md").write_text("entry")
    assert len(check("commands", assignments=[assignment])["bots"]["fixture"]["commands"]) == 30

    for left, right in (("abcd", "bcde"), ("", ""), ("hello reader", "hello new reader"),
                        ("xyz", "a" * 298 + "xy"), ("猫♥", "猫AB♥"), ("aba", "abba"),
                        ("xyba", "abxy"), ("☕" * 4000 + "w", "☕" * 4000)):
        their = SequenceMatcher(None, left[:4000], right[:4000]).ratio()
        ours = check("ratio", left=left, right=right)["ratio"]
        assert abs(their - ours) < 1e-12, (their, ours)
    new = "# Review\nRead items and file a summary."
    old = "# Review\nRead the items."
    assert check("write", path="playbooks/checks.md", text=new)["ok"]
    routine = {"automation": "automation-id", "id": "old-id"}
    note = check("prompt", routine=routine, task={"instructions": old})["text"]
    assert "Run playbooks/checks.md" in note
    assert "tico automation show automation-id" in note and "tico automation update automation-id --file" in note
    for text in (new.replace("\n", "   "), "Run playbooks/checks.md", "Different instructions"):
        assert "older copy" not in check("prompt", routine=routine, task={"instructions": text})["text"]
    assert "older copy" not in check("prompt", task={"instructions": old})["text"]

    source = {"thread_id": "saved", "runtime": "claude", "harness": "claude-code", "model": "test-model",
              "reasoning_effort": "high", "profile": "team", "epoch": ["room", 7]}
    attempt = {"job_id": "job", "conversation": {"id": "room"}, "session_epoch": 7,
               "profile": {"name": "team", "binding": "v1"}, "worktree": True, "source_continuation": source,
               "config": {"runtime": "pi", "primary_held": True, "task_model_fallback": True}}
    result = check("source", attempt=attempt, previous="saved")
    assert result["accepted"] and result["scope"] == "source:job:profile:team:v1:worktree"
    assert result["provider"] == "claude-code" and result["model"] == "test-model" and result["effort"] == "high"
    assert result["fallback_off"]
    for override in ({"session_epoch": 8}, {"profile": {"name": "other", "binding": "v1"}},
                     {"source_continuation": {"thread_id": "saved"}}, {"fork_thread": "saved"}):
        assert not check("source", attempt={**attempt, **override, "_source_refused": False}, previous="saved")["accepted"]
    assert not check("source", attempt=attempt, previous="different")["accepted"]
    assert not check("source", attempt=attempt, previous="saved", replayed=True)["accepted"]
    for host in ("codex", "claude-code"):
        fork = {"fork_thread": "parent", "config": {"harness": host}}
        assert check("source", attempt=fork, previous="parent")["accepted"]
        assert not check("source", attempt=fork, previous="unrelated")["accepted"]
print("PASS symlink handling, checkout identity, product templates, stale playbooks, score parity and source guards")
