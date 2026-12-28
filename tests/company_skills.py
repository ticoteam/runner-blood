#!/usr/bin/python3
"""Company skill roots across retained Codex and Antigravity processes.

The runner launches a copy of this file as the synthetic peer. Fixture skills
are text that the peer reads and compares. Nothing in them is ever executed.
"""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import uuid

sys.dont_write_bytecode = True
CONFIGS = {
    "codex": dict(runtime="codex", harness="codex", model="gpt-5.5", reasoning_effort="high"),
    "antigravity": dict(runtime="antigravity", harness="antigravity", model="gemini-4-neon", reasoning_effort="high"),
}
JOURNAL = "skill-journal"


def peer():
    host, flags = sys.argv[1], sys.argv[2:]
    root = Path(__file__).resolve().parent
    assert (root / ".synthetic").is_file()
    folder = None
    thread = ""
    turns = 0

    def record(method, **data):
        with (root / JOURNAL).open("a") as log:
            print(json.dumps(dict(pid=os.getpid(), method=method, folder=folder, **data)), file=log)

    def send(**frame):
        print(json.dumps(dict(jsonrpc="2.0", **frame)), flush=True)

    def visible():
        """What this process can discover through the folder it was given."""
        if folder is None:
            return None
        layout = json.loads((Path(folder) / ".agents/skills.json").read_text())
        assert layout == {"entries": [{"path": ".claude/skills"}]}
        found = {}
        skills = Path(folder) / ".claude/skills"
        for path in sorted(skills.rglob("*")):
            assert not path.is_symlink()
            if path.is_file():
                assert not path.stat().st_mode & 0o111
                found[str(path.relative_to(skills))] = path.read_text()
        return found

    if host == "codex":
        assert flags[0] == "app-server"
    else:
        assert host == "antigravity" and flags[0] == "acp"
    for raw in sys.stdin:
        row = json.loads(raw)
        method, params = row["method"], row.get("params", {})
        if method not in ("skills/extraRoots/set", "session/new", "session/resume"):
            # The folder has one route to each harness. It is never in the
            # thread's settings, its prompt or the command line.
            assert "skill-sessions" not in raw and "skill-sessions" not in " ".join(flags)
        result = {}
        if method == "initialized":
            continue
        if method == "initialize":
            if host == "antigravity":
                session = dict(resume={})
                if not (root / "old-peer").exists():
                    session["additionalDirectories"] = {}
                result = dict(agentInfo=dict(version="1.5.16"), agentCapabilities=dict(sessionCapabilities=session))
            record(method)
        elif method == "authenticate":
            assert host == "antigravity"
        elif method == "skills/extraRoots/set":
            assert host == "codex" and list(params) == ["extraRoots"] and len(params["extraRoots"]) <= 1
            if (root / "old-peer").exists():
                record("refused")
                send(id=row["id"], error=dict(code=-32601, message="method not found"))
                continue
            folder = None
            if params["extraRoots"]:
                path = Path(params["extraRoots"][0])
                assert path.parts[-2:] == (".claude", "skills")
                folder = str(path.parents[1])
            record(method)
            send(method="skills/changed", params={})
        elif method in ("thread/start", "thread/resume"):
            assert host == "codex"
            thread = params["threadId"] if method == "thread/resume" else f"thread-{os.getpid()}"
            record(method)
            result = dict(thread=dict(id=thread))
        elif method in ("session/new", "session/resume"):
            assert host == "antigravity"
            fresh = method == "session/new"
            thread = f"00000000-0000-4000-8000-{os.getpid():012d}" if fresh else params["sessionId"]
            given = params.get("additionalDirectories", [])
            assert len(given) <= 1
            folder = given[0] if given else None
            record(method, thread=thread)
            result = dict(sessionId=thread, configOptions=[
                dict(id="model", currentValue="gemini-4-neon", options=[dict(value="gemini-4-neon")]),
                dict(id="thinking_level", category="thought_level", currentValue="high")])
        elif method == "turn/start":
            assert host == "codex" and params["threadId"] == thread
            turns += 1
            record("turn", seen=visible())
            turn = f"turn-{os.getpid()}-{turns}"
            send(id=row["id"], result=dict(turn=dict(id=turn)))
            send(method="turn/started", params=dict(threadId=thread, turn=dict(id=turn)))
            item = dict(id="reply-" + turn, type="agentMessage", phase="final_answer", text="done")
            send(method="item/completed", params=dict(threadId=thread, turnId=turn, item=item))
            send(method="turn/completed", params=dict(threadId=thread, turn=dict(id=turn, status="completed")))
            continue
        elif method == "session/prompt":
            assert host == "antigravity" and params["sessionId"] == thread
            turns += 1
            record("turn", seen=visible())
            update = dict(sessionUpdate="agent_message_chunk", messageId=f"m-{turns}", content=dict(type="text", text="done"))
            send(method="session/update", params=dict(sessionId=thread, update=update))
            result = dict(stopReason="end_turn", usage=dict(inputTokens=8, outputTokens=2))
        else:
            raise AssertionError("unexpected synthetic method")
        send(id=row["id"], result=result)


def bundle(version):
    files = [dict(path="SKILL.md", content="café " + version),
             dict(path="scripts/inert.sh", content="synthetic text " + version)]
    canonical = json.dumps(files, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()
    return hashlib.sha256(canonical).hexdigest(), files


BUNDLES = {version: bundle(version) for version in ("v1", "v2")}


def contents(version):
    return {"brief/" + f["path"]: f["content"] for f in BUNDLES[version][1]} if version else None


def exercise(harness, turns, *, old_peer=False, damage=None):
    """Run (bot, skill version) turns one after another and return the journal."""
    import integration

    integration.FAKE = Path(__file__)
    config = CONFIGS[harness]
    with integration.fixture([f"Turn {n}" for n in range(len(turns))], mode="resume") as hub:
        root = hub.root
        if old_peer:
            (root / "old-peer").touch()
        sessions = root / "skill-sessions"
        sessions.mkdir(mode=0o700)
        for name, days in (("fixture-aaaaaaaaaaaaaaaa", 3), ("fixture-bbbbbbbbbbbbbbbb", 1), (".fixture-cccccccccccccccc.new", 0)):
            (sessions / name).mkdir(mode=0o700)
            (sessions / name / "leftover").write_text("inert")
            then = time.time() - days * 86400
            os.utime(sessions / name, (then, then))
        (sessions / ".unrelated").write_text("keep")
        outside = root / "outside"
        outside.mkdir()
        (outside / "keep").write_text("untouched")
        original = hub.handle
        fetched, receipts = [], []

        def tamper():
            staged = [p for p in sessions.iterdir() if (p / ".agents").is_dir()]
            assert len(staged) == 1
            skill = staged[0] / ".claude/skills/brief"
            (skill / "SKILL.md").write_text("changed by a session")
            (skill / "scripts/inert.sh").unlink()
            (skill / "planted").symlink_to(outside, target_is_directory=True)

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [dict(bot=bot, runner_id="test", config=config) for bot in ("fixture", "second")]
            if path == "jobs/claim" and data["busy_bots"]:
                return 200, {"attempt": None}
            if path.startswith("skills/bundles/"):
                sha = path.rsplit("/", 1)[1]
                fetched.append(sha)
                return 200, {"files": next(files for known, files in BUNDLES.values() if known == sha)}
            parts = path.split("/")
            if parts[0] == "attempts" and parts[2] == "skills":
                version = turns[int(parts[1][1:]) - 1][1]
                if not version:
                    assert len(parts) == 3
                    return 404, {}
                listed = [dict(name="brief", sha256=BUNDLES[version][0])]
                if parts[3:] == ["receipt"]:
                    assert data == {"staged": listed}
                    receipts.append(parts[1])
                    return 200, {}
                if parts[1] == damage:
                    tamper()
                return 200, {"skills": listed}
            status, payload = original(path, data, key)
            if path == "jobs/claim" and payload["attempt"]:
                attempt = payload["attempt"]
                attempt["config"] = dict(config)
                attempt["bot"] = turns[int(attempt["id"][1:]) - 1][0]
            return status, payload

        hub.handle = handle
        integration.run(hub)
        assert len(hub.completions) == len(turns)
        assert [(row["outcome"], row["text"]) for row in hub.completions.values()] == [("completed", "done")] * len(turns)
        used = [version for _, version in turns if version]
        assert fetched == [BUNDLES[version][0] for version in dict.fromkeys(used)]
        assert receipts == [f"a{n}" for n, (_, version) in enumerate(turns, 1) if version]
        # Leftover and expired folders go. One used within two days stays.
        names = {p.name for p in sessions.iterdir()}
        assert (sessions / ".unrelated").read_text() == "keep"
        names.remove(".unrelated")
        assert len(names) == 1 + len({turn for turn in turns if turn[1]}), names
        assert "fixture-bbbbbbbbbbbbbbbb" in names and "fixture-aaaaaaaaaaaaaaaa" not in names
        assert not any(name.startswith(".") for name in names)
        assert [p.name for p in outside.iterdir()] == ["keep"] and (outside / "keep").read_text() == "untouched"
        # The operator's own provider homes never receive a skill.
        assert not any((root / home).exists() for home in (".codex", ".gemini", "skills"))
        journal = [json.loads(line) for line in (root / JOURNAL).read_text().splitlines()]
        if harness == "antigravity":
            check_threads(hub, turns, journal)
        return journal


def check_threads(hub, turns, journal):
    """Each bot keeps one local thread, mapped to the conversation its prompts used."""
    opened = {row["pid"]: row["thread"] for row in journal if row["method"] in ("session/new", "session/resume")}
    prompted = [opened[row["pid"]] for row in journal if row["method"] == "turn"]
    assert len(prompted) == len(turns)
    with sqlite3.connect(hub.root / "runner.sqlite") as db:
        saved = dict(db.execute("SELECT bot,thread FROM sessions WHERE runtime='antigravity'"))
        remotes = dict(db.execute("SELECT thread,digest FROM session_repo_rules WHERE thread LIKE 'acp-conversation:%'"))
    assert set(saved) == {bot for bot, _ in turns} and len(set(saved.values())) == len(saved)
    for n, (bot, _) in enumerate(turns, 1):
        thread = hub.starts[f"a{n}"]
        assert str(uuid.UUID(thread)) == thread and uuid.UUID(thread).version == 4
        assert thread == saved[bot] != prompted[n - 1]
        assert remotes["acp-conversation:" + thread] == prompted[n - 1]


def split(journal):
    """Group rows into turns: every row up to and including its prompt."""
    groups, current = [], []
    for row in journal:
        current.append(row)
        if row["method"] == "turn":
            groups.append(current)
            current = []
    assert not current
    return groups


TURNS = [("fixture", "v1"), ("fixture", "v1"), ("fixture", "v2"), ("second", "v2"), ("fixture", None)]


def check_folders(groups, turns):
    ends = [group[-1] for group in groups]
    assert [row["seen"] for row in ends] == [contents(version) for _, version in turns]
    for row, (bot, version) in zip(ends, turns):
        if version:
            folder = Path(row["folder"])
            assert folder.parent.name == "skill-sessions" and folder.name.startswith(bot + "-")
        else:
            assert row["folder"] is None
    assert ends[0]["folder"] == ends[1]["folder"], "a repaired folder keeps its path"
    assert len({row["folder"] for row in ends if row["folder"]}) == len({turn for turn in turns if turn[1]})
    return [row["pid"] for row in ends]


def codex_reuse():
    groups = split(exercise("codex", TURNS, damage="a2"))
    pids = check_folders(groups, TURNS)
    opening = ["initialize", "skills/extraRoots/set", "thread/start", "turn"]
    assert [[row["method"] for row in group] for group in groups] == [
        opening, ["turn"], ["skills/extraRoots/set", "turn"], opening, ["skills/extraRoots/set", "turn"]]
    assert pids[0] == pids[1] == pids[2] == pids[4] != pids[3]
    print("PASS Codex keeps one process per bot and is told only changed skill roots", flush=True)


def codex_refusal():
    turns = [("fixture", "v1"), ("fixture", "v1")]
    groups = split(exercise("codex", turns, old_peer=True))
    assert [[row["method"] for row in group] for group in groups] == [
        ["initialize", "refused", "thread/start", "turn"], ["refused", "turn"]]
    assert len({row["pid"] for group in groups for row in group}) == 1
    assert all(group[-1]["seen"] is None for group in groups)
    print("PASS a Codex app-server that refuses skill roots still runs and is asked again", flush=True)


def antigravity_reuse():
    groups = split(exercise("antigravity", TURNS, damage="a2"))
    pids = check_folders(groups, TURNS)
    assert [[row["method"] for row in group] for group in groups] == [
        ["initialize", "session/new", "turn"], ["turn"], ["initialize", "session/resume", "turn"],
        ["initialize", "session/new", "turn"], ["initialize", "session/resume", "turn"]]
    assert pids[0] == pids[1] and len(set(pids)) == 4
    opened = {n: groups[n][1]["thread"] for n in (0, 2, 3, 4)}
    assert opened[0] == opened[2] == opened[4] != opened[3]
    print("PASS Antigravity starts a new process only when its skills change and resumes the session", flush=True)


def antigravity_without_folders():
    groups = split(exercise("antigravity", [("fixture", "v1")], old_peer=True))
    assert [row["method"] for row in groups[0]] == ["initialize", "session/new", "turn"]
    assert all(row["folder"] is None for row in groups[0])
    print("PASS an Antigravity that takes no folders is sent none", flush=True)


if __name__ == "__main__":
    if os.environ.get("TICO_SYNTHETIC") == "1":
        peer()
    else:
        antigravity_reuse()
        antigravity_without_folders()
        codex_refusal()
        codex_reuse()
