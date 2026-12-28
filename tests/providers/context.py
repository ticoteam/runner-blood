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


def catalog(action, **fields):
    proc = subprocess.run(
        [runner, "catalog"], cwd=home, input=json.dumps({"action": action, **fields}),
        capture_output=True, text=True, timeout=10, env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
    )
    assert proc.returncode == 0, (action, proc.returncode)
    return json.loads(proc.stdout)


def fallback_choices():
    company = dict(harness="codex", runtime="codex", model="synthetic-large")
    gateway = dict(harness="pi", runtime="pi", model="tico-fixture")
    paid = dict(harness="pi", runtime="pi", model="personal")
    base = dict(runtime="claude", harness="claude-code", model="main", compact_at=160,
                reasoning_effort="high", fallback_models=[gateway, company])

    def pick(used=(), **changes):
        return catalog("fallback", config={**base, **changes}, used=used)

    assert pick()["harness"] == "codex"
    assert pick(["codex"]) is None
    assert pick(fallback_models=[paid, company])["harness"] == "codex"
    assert pick(fallback_models=[paid, company], bot_key=True)["harness"] == "pi"
    assert pick(fallback_models=[dict(company, harness="pi"), company])["harness"] == "codex"
    for change in ({}, paid):
        cfg = {**change, "gateway_ready": True}
        used = [change.get("runtime", "claude")]
        for slot, model in (("codex", "synthetic-large"), ("tico-gateway", "tico-fixture")):
            hop = pick(used, **cfg)
            assert hop["model"] == model and hop["compact_at"] == 160 and hop["default"]
            used.append(slot)
        assert pick(used, **cfg) is None
    assert pick(["codex"], **gateway, gateway_ready=True) is None
    for override, expected in (("tico-team", "tico-team"), ("", "tico-fixture"), ("other", "tico-fixture")):
        hop = pick(["codex"], gateway_ready=True, gateway_fallback=override)
        assert hop["harness"] == "pi" and hop["model"] == expected and hop["default"]
    for invalid in ({"harness": "codex"}, {"model": "small"}):
        assert pick(fallback=invalid, fallback_models=[]) is None
    candidate = dict(harness="codex", model="small")
    inherited = pick(fallback=candidate)
    assert inherited["compact_at"] == 160 and inherited["reasoning_effort"] == "high"
    preferred = {**candidate, "compact_at": 65, "effort": "low"}
    chosen = pick(fallback=preferred)
    assert chosen["compact_at"] == 65 and chosen["reasoning_effort"] == "low" and not chosen["default"]
    assert pick(["codex"], fallback=preferred, gateway_ready=True)["compact_at"] == 160
    rejected = {**candidate, "rejected": True}
    assert pick(fallback=rejected, fallback_models=[]) is None
    subscribed = pick(fallback={**rejected, "subscribed": True}, fallback_models=[])
    assert subscribed["harness"] == subscribed["runtime"] == "codex"
    held = dict(login_holds=[{"runtime": "codex", "at": 100}], gateway_ready=True)
    assert pick(now_s=1899, **held)["model"] == "tico-fixture"
    assert pick(now_s=1899, profile="independent", **held)["model"] == "synthetic-large"
    assert pick(now_s=1900, **held)["model"] == "synthetic-large"


def prompt_boundaries():
    def render(refs=None, **fields):
        msg = dict(id="ask", from_actor="human:requester", body="synthetic", refs=refs or {})
        return catalog("prompt", attempt={"bot": "writer", "message": msg, **fields})

    finance = "Current finance brief"
    assert finance not in render() and finance not in render(finance={"lines": []})
    assert finance + "\nfirst\nsecond" in render(finance={"lines": ["first", "second"]})
    assert "Page provided" not in render({"page": {}})
    assert "Page provided" in render({"page": {"path": "#/docs", "title": "Docs"}})
    title = 'docs" quoted "name'
    item = dict(kind="doc", id="fixture", body="private-body")
    quoted = render({"from_page": {"page": title, "label": "Docs", "item": item}})
    line = next(line for line in quoted.splitlines() if "as quoted data" in line)
    assert json.loads(line[line.index("{"):]) == dict(page=title, label="Docs", item=dict(kind="doc", id="fixture"))
    assert "private-body" not in quoted
    restarted = dict(_replaced=True, task={"checkpoint": "current"})
    for cfg in ({}, {"stateless": False}, {"stateless": True}):
        text = render(config=cfg, **restarted)
        assert "Read the task chat" in text and "current" in text and "state.md" not in text
        assert ("memory/" not in text) == bool(cfg.get("stateless"))
    history = [
        dict(id="seen", body="already-read"), dict(id="cursor", body="checkpoint-message"),
        dict(id="public", body="open-message"), dict(id="private", body="hidden-message", audience_limited=True),
    ]
    text = render(history=history, after="cursor", resumed=True)
    assert "open-message" in text
    assert all(word not in text for word in ("already-read", "checkpoint-message", "hidden-message"))


def readiness_boundaries():
    for both in (False, True):
        entries = [dict(bot=name, config={"runtime": "pi", "model": model}, bot_key=grant)
                   for name, model, grant in (("first", "fixture", True), ("second", "fixture", both),
                                              ("gateway", "tico-fixture", False))]
        status = catalog("readiness", assignments=entries)
        assert status["runtimes"]["pi"]["authenticated"] == ("ready" if both else "missing")
        for name, observed in status["bots"].items():
            available = name != "second" or both
            assert observed["ready"] == available
            assert observed["sign_in"] == ("ready" if available else "missing")
            assert observed["problems"] == ([] if available else ["OpenRouter API key required"])
        assert set(status["bots"]) == {"first", "second", "gateway"}
    for state in ("missing", "rejected"):
        assignments = [dict(bot=bot, config={"runtime": "claude"}, probe={"authenticated": state},
                            subscriptions={"claude": plan}) for bot, plan in (("bare", ""), ("covered", "fixture"))]
        status = catalog("readiness", assignments=assignments)
        assert status["runtimes"]["claude"]["authenticated"] == state
        covered, bare = (status["bots"][bot] for bot in ("covered", "bare"))
        assert covered["ready"] and covered["sign_in"] == ("ready" if state == "missing" else "failed")
        assert not bare["ready"] and bare["sign_in"] == ("missing" if state == "missing" else "failed")
    for state in ("missing", "ready"):
        entry = dict(bot="fixture", config={"runtime": "antigravity"}, probe={"authenticated": state})
        bot = catalog("readiness", assignments=[entry])["bots"]["fixture"]
        assert bot["sign_in"] == state and bot["ready"] == (state == "ready")
    plain = [{"slug": "current"}]
    for enabled in (True, False):
        entry = dict(bot="fixture", config={"runtime": "antigravity"}, readiness_listed_models=enabled,
                     probe={"model_listing": "Only synthetic models\nhelium-high\tHelium (High)\nhelium-low\tHelium (Low)"})
        rows = catalog("readiness", assignments=[entry])["runtimes"]["antigravity"]
        assert rows.get("listed_models") == ([{"slug": "helium", "efforts": ["low", "high"],
                                               "default_effort": "high", "display_name": "Helium"}] if enabled else None)
    for listed in (plain, [*plain, {"slug": "older", "legacy": True}]):
        for models, legacy in ((False, False), (False, True), (True, False), (True, True)):
            assignment = dict(bot="fixture", config={"runtime": "claude"}, probe={"listed_models": listed},
                              readiness_listed_models=models, readiness_listed_legacy=legacy)
            observed = catalog("readiness", assignments=[assignment])["runtimes"]["claude"]
            allowed = models and (listed == plain or legacy)
            assert observed.get("listed_models") == (listed if allowed else None)


with tempfile.TemporaryDirectory(prefix="blood-runner-context-", dir="/tmp") as temp:
    home = Path(temp)
    fallback_choices()
    prompt_boundaries()
    readiness_boundaries()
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
print("PASS fallback choices, prompt boundaries, context files, stale playbooks, scores and source guards")
