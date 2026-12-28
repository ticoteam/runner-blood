"""Synthetic runtime observations. Never launches or queries a provider."""
import json
import pathlib
import subprocess
import sys
import tempfile

binary = pathlib.Path(sys.argv[1]).resolve(strict=True)


def run(action, **fields):
    with tempfile.TemporaryDirectory() as home:
        proc = subprocess.run(
            [str(binary), "catalog"], input=json.dumps(dict(action=action, **fields)),
            capture_output=True, text=True, timeout=10, cwd=home,
            env={"HOME": home, "PATH": "/usr/bin:/bin"},
        )
        assert proc.returncode == 0, (action, proc.returncode)
        return json.loads(proc.stdout)


for harness, host, executable, version, check in (
    ("antigravity", "antigravity", "agy", "1.5.15", "command"),
    ("claude-code", "claude", "claude", "2.1.74", "json"),
    ("codex", "codex", "codex", "0.140.0", "command"),
    ("pi", "pi", "pi", None, "bot-key"),
):
    manifest = run("manifest", harness=harness)
    assert (manifest["host"], manifest["executable"], manifest.get("minimum")) == (host, executable, version)
    assert manifest["capabilities"]["sign_in_status"]["check"] == check
    assert manifest["capabilities"]["steer"] and manifest["capabilities"]["persistent_session"]
    assert bool(manifest["install"].get("read_only")) == (harness == "antigravity")

assert run("manifest", harness="unknown") is None
for latest, state, predicted in (("0.139.9", "old", False), ("0.140.0", "ok", False),
                                 ("0.153.1", "broken", False), ("0.154.0", "ok", True),
                                 ("unavailable", "unreported", False)):
    update = run("update", harness="codex", version="codex-cli 0.140.0", latest=latest,
                 broken=[">=0.153.0 <0.154.0"])
    assert update == {"compatibility": state, "would_update": predicted, "installed": False}

report = run("readiness", assignments=[
    {"bot": "one", "config": {"runtime": "claude"}, "profile": "one",
     "probe": {"version": "2.1.74", "authenticated": "ready"}},
    {"bot": "two", "config": {"runtime": "claude"}, "profile": "two",
     "probe": {"version": "2.1.74", "rejected": True}},
    {"bot": "three", "config": {"runtime": "pi"}, "bot_key": False},
    {"bot": "four", "config": {"runtime": "pi"}, "bot_key": True},
    {"bot": "five", "config": {"runtime": "codex"}, "probe": {"installed": False}},
    {"bot": "six", "config": {"runtime": "antigravity", "model": "gemini-4-hydrogen"},
     "manifest": {"runtime": "gemini", "harness": "antigravity", "model": "gemini-3.8-flash"}},
    {"bot": "seven", "config": {"runtime": "codex"}, "manifest": {"name": "mismatch"}},
    {"bot": "eight", "config": {"runtime": "codex"}, "repository_present": False},
])
assert report["schema_version"] == 1 and report["isolated"] is False
assert report["runtimes"]["claude"]["authenticated"] == "rejected"
assert report["bots"]["two"]["sign_in"] == "failed"
assert {name for name, row in report["bots"].items() if row["ready"]} == {"one", "four", "six"}
assert not report["bots"]["seven"]["configuration_valid"]

cfg = {"runtime": "codex", "model": "a", "reasoning_effort": "high", "compact_at": 100,
       "fallback_models": [
           {"runtime": "codex", "model": "b"}, {"runtime": "claude", "model": "c"},
           {"runtime": "pi", "model": "tico-high-1.0"},
       ]}
assert run("fallback", config=cfg)["runtime"] == "claude"
assert run("fallback", config={**cfg, "fallback": {"off": True}}) is None
assert run("fallback", config={**cfg, "blocked_fallback_runtimes": ["claude"]}) is None
assert run("fallback", config=cfg, used=["claude"]) is None
assert run("fallback", config={**cfg, "gateway_ready": True}, used=["claude"])["model"] == "tico-high-1.0"
held = {**cfg, "login_holds": [{"runtime": "claude", "at": 100}]}
assert run("fallback", config={**held, "now_s": 1899}) is None
assert run("fallback", config={**held, "now_s": 1900})["runtime"] == "claude"
named = run("fallback", config={**cfg, "fallback": {
    "harness": "antigravity", "model": "gemini-4-neon", "compact_at": 50,
}})
assert named["compact_at"] == 50 and named["reasoning_effort"] == "high" and not named["default"]
simple = {k: v for k, v in cfg.items() if k != "fallback_models"}
for incomplete in ({"harness": "claude"}, {"model": "c"}):
    assert run("fallback", config={**simple, "fallback": incomplete}) is None
refused = {"harness": "claude", "model": "c", "rejected": True}
assert run("fallback", config={**simple, "fallback": refused}) is None
paid = run("fallback", config={**simple, "fallback": {**refused, "subscribed": True}})
assert paid["runtime"] == "claude" and paid["compact_at"] == 100
primary = {"harness": "codex", "model": "b"}
assert run("fallback", config={**cfg, "fallback": primary})["runtime"] == "claude"
wrong = {"runtime": "claude", "harness": "antigravity", "model": "wrong"}
key_only = {"runtime": "pi", "model": "key-only"}
assert run("fallback", config={**cfg, "fallback_models": [wrong, key_only]}) is None
assert run("fallback", config={**cfg, "fallback_models": [wrong, {**key_only, "bot_key": True}]})["model"] == "key-only"
gateway = {"runtime": "pi", "model": "tico-default"}
chain = {**cfg, "fallback": {"harness": "antigravity", "model": "neon"}, "gateway_ready": True,
         "gateway_fallback": "tico-personal", "fallback_models": [gateway, *cfg["fallback_models"]]}
used = []
for runtime, model in [("antigravity", "neon"), ("claude", "c"), ("tico-gateway", "tico-personal")]:
    assert run("fallback", config=chain, used=used)["model"] == model
    used.append(runtime)
assert run("fallback", config=chain, used=used) is None
pi = {"runtime": "pi", "model": "key-only", "gateway_ready": True, "fallback_models": [gateway]}
assert run("fallback", config=pi)["model"] == "tico-default"
assert run("fallback", config={**pi, "model": "tico-main"}) is None

assert run("prompt", attempt={"message": {"body": "bare"}}) == "bare"
attempt = {
    "bot": "writer", "id": "run", "conversation": {"kind": "task", "id": "room"},
    "message": {"id": "current", "from_actor": "human:reader", "body": "question"},
    "task": {"id": "task", "checkpoint": "remembered"},
    "history": [
        {"id": "a", "body": "earlier", "from_actor": "human:reader"},
        {"id": "b", "body": "hidden", "audience_limited": True},
        {"id": "current", "body": "question"},
        {"id": "future", "body": "future"},
    ],
    "task_context": {"pages": [{"id": "p", "title": "reference", "body": "private-body"}]},
    "pipeline_notes": {"pipeline": "pipeline text", "stage": "stage text"},
    "run_header": "synthetic header",
}
prompt = run("prompt", attempt=attempt)
assert prompt.index("earlier") < prompt.index("pipeline text") < prompt.index("stage text") < prompt.index("question")
assert prompt.endswith("synthetic header") and prompt.count("question") == 1
assert "reference" in prompt and "remembered" in prompt
assert all(word not in prompt for word in ("hidden", "future", "private-body"))
resumed = run("prompt", attempt={**attempt, "resumed": True, "after": "a"})
assert "remembered" not in resumed and "earlier" not in resumed
private = run("prompt", attempt={**attempt, "bot": "assistant", "conversation": {"scope": "personal"},
                                 "learned": {"personal": "preference"}, "_fallback": True})
assert "earlier" not in private and "preference" not in private
checkpoint = run("prompt", attempt={**attempt, "resumed": True, "config": {"task_model": {"model": "task"}}})
assert "remembered" in checkpoint
page = run("prompt", attempt={**attempt, "make_page": {"task": {"name": "report-page"}}})
assert "temporary page directory" in page and "requester's rights" in page and page.endswith("synthetic header")
own = {"from_actor": "bot:writer", "refs": {"run": "previous"}}
history = [{"id": "big", "body": "too-old" + "x" * 65000}, {**own, "body": "omit-me", "same_session": True},
           {**own, "body": "other-session", "same_session": False},
           {**own, "body": "morning-report", "refs": {"run": "previous", "morning": {"id": "m"}}},
           {"id": "limited", "body": "restricted", "audience_limited": True}]
normal = run("prompt", attempt={**attempt, "resumed": True, "history": history})
assert "omit-me" not in normal and normal.index("other-session") < normal.index("morning-report")
replay = run("prompt", attempt={**attempt, "_fallback": True, "history": history})
assert "too-old" not in replay and "restricted" not in replay
assert replay.index("omit-me") < replay.index("other-session") < replay.index("morning-report")
metadata = {kind: [{"id": f"{kind}-{i}", "title": "label", "body": "unseen"} for i in range(11)]
            for kind in ("pages", "meetings")}
bounded = run("prompt", attempt={**attempt, "task_context": metadata})
assert all(f"{kind}-{i}" in bounded for kind in metadata for i in range(10))
assert "unseen" not in bounded and "pages-10" not in bounded and "meetings-10" not in bounded
print("Catalog manifests, simulated updates, readiness, fallback and context checks passed")
