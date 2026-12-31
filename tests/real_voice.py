#!/usr/bin/python3 -B
"""Drive a registered runner through a meeting using local, scripted peers only."""
import json
import os
from pathlib import Path
import shutil
import sys

sys.dont_write_bytecode = True

# Install this file as the provider. Keep the usual fake for discovery and
# account reads. Only the peer on the other end of stdin uses fixture mode.
command = Path(sys.argv[0])
if command.name in {"codex", "claude"}:
    root = command.resolve().parent.parent
    if "HUB_TOKEN" not in os.environ or sys.argv[1:] == ["--version"]:
        probe = root / "probe.py"
        exec(compile(probe.read_bytes(), str(probe), "exec"))
    assert "TICO_SYNTHETIC" not in os.environ
    assert os.environ["HUB_TOKEN"].startswith("tico-file:") and os.environ["TICO_TURN_MARK"]
    if command.name == "claude":
        assert os.environ["CLAUDE_CODE_OAUTH_TOKEN"] == "synthetic-call-token"
    else:
        login = Path(os.environ["CODEX_HOME"]) / "auth.json"
        assert json.loads(login.read_text())["tokens"]["access_token"] == "synthetic-call-token"
    os.environ["TICO_SYNTHETIC"] = "1"
    host = "codex" if command.name == "codex" else "claude-code"
    os.execv(sys.executable, [sys.executable, str(root / "peer.py"), host])

import full_providers_login as live  # noqa: E402


def meeting(name, host):
    row = live.attempt(name, host)
    row.update(job_id="meeting", run_header="synthetic-header")
    row["config"].update(voice_requires_subscription=True, stateless=True)
    row["message"].update(sender_id="keeper", body="brief\n\nwarmup",
                          refs={"live_meeting": {"voice_call": "synthetic"}})
    return row


def call(host):
    with live.fixture() as hub:
        row = meeting("call", host)
        name = row["config"]["runtime"]
        executable = hub.root / "bin" / name
        executable.rename(hub.root / "probe.py")
        shutil.copyfile(__file__, executable)
        executable.chmod(0o700)
        shutil.copyfile(Path(__file__).parent / "providers/fake-voice", hub.root / "peer.py")
        if name == "claude":
            plan = live.plan(name, "synthetic-call-token", env="CLAUDE_CODE_OAUTH_TOKEN")
        else:
            plan = live.plan(name, json.dumps(dict(tokens=dict(access_token="synthetic-call-token"))))
        row["subscriptions"] = [{k: v for k, v in plan.items() if k != "value"}]
        hub.grants[row["token"]] = dict(credentials=[], subscriptions=[plan])
        hub.turns = [row]
        original = hub.answer
        phases, keys = [], set()
        claimed = None

        def answer(path, body, token, key):
            nonlocal claimed
            if not path.startswith("attempts/call/inputs?voice="):
                return original(path, body, token, key)
            assert token == live.RUNNER_TOKEN and body == {}
            assert key.startswith("voice-input:") and key not in keys
            keys.add(key)
            phase = path.rsplit("=", 1)[1]
            phases.append(phase)
            events = hub.events["call"]
            finals = sum(e["kind"] == "message" and e["payload"]["final"] for e in events)
            stalled = any(e["kind"] == "delta" and e["payload"]["text"] == "stall" for e in events)
            i = finals + int(stalled)
            state = dict(closed=i == 3)
            if i < 3 and (phase == "ready" or claimed == i):
                claimed = i
                # A long recap crosses the short HTTP response limit.
                state["turn"] = dict(id=f"q{i}", notes="synthetic-notes" + "x"*70000,
                                     text=("first", "revoke", "last")[i])
            return 200, dict(messages=[], call_voice=state)

        hub.answer = answer
        log = live.runs(hub, lambda: "call" in hub.completions)
        result = hub.completions["call"]
        assert result["outcome"] == "completed", (result, log[-2000:])
        assert phases[0] == "busy" and "ready" in phases, phases
        steps = (hub.root / "work/bot-demo/call-steps").read_text().splitlines()
        assert len({line.split()[0] for line in steps}) == 1, steps
        assert [line.split()[1] for line in steps] == ["spawn", "primer", "first", "revoke", "interrupt", "last"], steps
        usage = result["usage"]
        assert (usage["billing"], usage["input_tokens"], usage["output_tokens"]) == ("subscription", 12, 3), result
        assert (result["tokens_in"], result["tokens_out"]) == (12, 3), result
        assert "last answer" not in json.dumps(result), result
        events = hub.events["call"]
        finals = [e["payload"] for e in events if e["kind"] == "message"]
        assert [(p["voice_turn"], p["text"]) for p in finals] == [("q0", "first answer"), ("q2", "last answer")]
        assert all(p["final"] and p["timing"]["poll_ms"] >= 0 for p in finals)
        deltas = [e["payload"] for e in events if e["kind"] == "delta"]
        assert "".join(d["text"] for d in deltas if d["voice_turn"] == "q1") == "stall", deltas
        assert "synthetic-call-token" not in log + json.dumps([events, result])
        print("PASS", host, "registered voice, long notes, revocation, process reuse and usage", flush=True)


def refused():
    with live.fixture() as hub:
        api = live.plan("claude", "fixture-api-key", env="ANTHROPIC_API_KEY")
        api["billing"] = "api"
        wrong = live.plan("claude", "fixture-other-token", env="CLAUDE_CODE_OAUTH_TOKEN")
        for name, grants in (("missing", []), ("api", [api]), ("different", [wrong]), ("spoken", [])):
            row = meeting(name, "claude-code")
            if name == "different":
                row["subscriptions"] = [dict(runtime="claude", id="original", billing="subscription")]
            if name == "spoken":
                del row["message"]["refs"]
            hub.turns.append(row)
            hub.grants[row["token"]] = dict(credentials=[], subscriptions=grants)
        live.runs(hub, lambda: len(hub.completions) == 4)
        for name, result in hub.completions.items():
            assert result["outcome"] == "failed", result
            assert "Voice requires a company subscription" in json.dumps([result, hub.events[name]]), result
        assert not any("HUB_TOKEN" in r["env"] for r in live.journal_rows(hub, "claude"))
        print("PASS calls and spoken replies refuse missing, API and unrelated plans", flush=True)


if __name__ == "__main__":
    call("codex")
    call("claude-code")
    refused()
