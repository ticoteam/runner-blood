"""Managed fallback selection with synthetic Pi, Codex and Antigravity peers.

Every login hold, refusal and limit here is fixture data. A peer that no case
may start (Claude) has no handler, so launching it fails the turn and journal.
"""
from contextlib import closing
import json
import sqlite3
import sys

sys.dont_write_bytecode = True
import integration  # noqa: E402

PEER = r'''#!/usr/bin/python3
import json
import os
from pathlib import Path
import sys

assert os.environ["TICO_SYNTHETIC"] == "1" and Path(".synthetic").is_file()
host, flags = sys.argv[1], sys.argv[2:]
limited = json.loads(Path("selection-limits").read_text())
session = "00000000-0000-4000-8000-000000000003" if host == "antigravity" else "th-9"


def note(*row):
    with open("selection-events", "a") as out:
        print(json.dumps(row), file=out)


def send(**row):
    print(json.dumps(row), flush=True)


def prompt(model, text):
    # Pi takes the routed model name on argv. The prompt and limits
    # refer to the bot's configured model name.
    configured = "kimi-k3" if model == "moonshotai/kimi-k3" else model
    note("prompt", host, model, f"fallback {host} model {configured}" in text)
    return configured in limited


def pi(frame):
    kind = frame["type"]
    if kind != "prompt":
        assert kind == "set_thinking_level"
        return
    spent = prompt(flags[flags.index("--model") + 1], frame["message"])
    send(type="response", command="prompt", id=frame["id"], success=True)
    row = dict(role="assistant", content="from pi", stopReason="stop")
    if spent:
        row.update(content=[], stopReason="error", errorMessage="429 Rate limit exceeded")
    send(type="message_end", message=row)
    send(type="agent_settled")


def codex(frame):
    method = frame["method"]
    if method == "initialized":
        return
    if method == "initialize":
        send(id=frame["id"], result={})
    elif method == "thread/start":
        send(id=frame["id"], result=dict(thread=dict(id=session)))
    else:
        assert method == "turn/start"
        params = frame["params"]
        spent = prompt(params["model"], params["input"][0]["text"])
        turn = dict(id="turn-9")
        send(id=frame["id"], result=dict(turn=turn))
        send(method="turn/started", params=dict(threadId=session, turn=turn))
        if spent:
            turn.update(status="failed", error=dict(message="usage limit reached",
                                                    codexErrorInfo="usageLimitExceeded"))
        else:
            turn["status"] = "completed"
            send(method="item/completed", params=dict(threadId=session, turnId="turn-9", item=dict(
                type="agentMessage", id="reply", phase="final_answer", text="from codex")))
        send(method="turn/completed", params=dict(threadId=session, turn=turn))


def antigravity(frame):
    method, params, result = frame["method"], frame["params"], {}
    if method == "initialize":
        result = dict(agentInfo=dict(version="1.5.16"), agentCapabilities=dict(sessionCapabilities=dict(resume={})))
    elif method == "session/new":
        result = dict(sessionId=session, configOptions=[
            dict(id="model", currentValue="gemini-4-neon", options=[dict(value="gemini-4-neon")]),
            dict(id="thinking_level", category="thought_level", currentValue="high")])
    elif method == "session/prompt":
        if prompt("gemini-4-neon", params["prompt"][0]["text"]):
            send(jsonrpc="2.0", id=frame["id"], error=dict(code=-32603, message="Internal error",
                                                          data=dict(reason="QUOTA_EXHAUSTED")))
            return
        send(jsonrpc="2.0", method="session/update", params=dict(sessionId=session, update=dict(
            sessionUpdate="agent_message_chunk", messageId="m1", content=dict(type="text", text="from antigravity"))))
        result = dict(stopReason="end_turn", usage=dict(inputTokens=8, outputTokens=2))
    else:
        assert method == "authenticate"
    send(jsonrpc="2.0", id=frame["id"], result=result)


note("spawn", host)
peer = dict(pi=pi, codex=codex, antigravity=antigravity)[host]
for line in sys.stdin:
    peer(json.loads(line))
'''

HELD = "2027-01-02T06:25:00Z"
AUTO = " (no fallback set; another provider signed in here)"
CODEX = dict(runtime="codex", harness="codex", model="gpt-test")
OTHER = dict(runtime="codex", harness="codex", model="gpt-other")
CLAUDE = dict(runtime="claude", harness="claude", model="claude-test")
AGY = dict(runtime="antigravity", harness="antigravity", model="gemini-4-neon")
PI = dict(runtime="pi", harness="pi", model="kimi-main")
KEYED = dict(runtime="pi", harness="pi", model="kimi-k3", bot_key=True)


def turn(config, *, limited=(), bot="fixture"):
    """Run one leased attempt and return its receipt, events and peer journal."""
    with integration.fixture(["synthetic work"], mode="resume") as hub:
        peer = hub.root / "fake-provider"
        peer.write_text(PEER)
        peer.chmod(0o700)
        (hub.root / "selection-limits").write_text(json.dumps(limited))
        original = hub.handle

        def handle(path, data, key):
            status, answer = original(path, data, key)
            if path == "jobs/claim" and answer["attempt"]:
                answer["attempt"].update(bot=bot, config=config)
            return status, answer

        hub.handle = handle
        integration.run(hub)
        assert hub.claims == 1 and list(hub.completions) == ["a1"]
        log = hub.root / "selection-events"
        journal = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            sessions = {tuple(row) for row in db.execute("SELECT conversation, runtime FROM sessions")}
        rows = [(row["kind"], row["payload"]) for row in hub.events["a1"].values()]
        return hub.completions["a1"], rows, journal, sessions, dict(hub.starts)


def moves(rows):
    return [payload for kind, payload in rows if kind == "diagnostic" and "running this turn on" in payload.get("text", "")]


def verify(config, route, *, end="completed", notes=(), limited=(), primary_limited=False, bot="fixture"):
    """Check the exact ordered providers, outgoing diagnostics and completion.

    route holds the hosts and models that must receive the prompt. When the
    primary is held, the first of them is already a fallback.
    """
    held = bool(config.get("primary_held"))
    result, rows, journal, sessions, starts = turn(config, limited=limited, bot=bot)
    expected = []
    for i, row in enumerate(route):
        routed = "moonshotai/kimi-k3" if row == KEYED else row["model"]
        expected += [["spawn", row["runtime"]], ["prompt", row["runtime"], routed, held or i > 0]]
    assert journal == expected, journal
    assert moves(rows) == [dict(text=text, fallback=host) for host, text in notes], moves(rows)
    # The hub holds a spent login by the error that comes before the note.
    for i, (kind, payload) in enumerate(rows):
        if kind == "diagnostic" and "hit its usage limit; running" in payload.get("text", ""):
            assert any(name == "error" and row["limit"] is True for name, row in rows[:i]), rows
    assert result["outcome"] == end, result
    hops = route if held else route[1:]
    assert result.get("fallback") == (hops[-1]["runtime"] if hops else None), result
    assert bool(result.get("primary_limited")) == primary_limited, result
    assert bool(result.get("primary_held")) == held, result
    assert bool(result.get("limited")) == (end == "failed"), result
    assert list(starts) == (["a1"] if route else [])
    if held:
        assert ("bot", config["runtime"]) not in sessions, sessions
    if end == "completed":
        last = route[-1]
        assert result["text"] == "from " + last["runtime"]
        if hops:
            assert ("bot#side:" + last["model"], last["runtime"]) in sessions, sessions
    return result, rows


def spent(host, target, automatic=True):
    text = f"{host} hit its usage limit; running this turn on {target}"
    return target, text + (AUTO if automatic else "")


def held_to(host, target):
    return target, f"{host} login held (usage limit) until 06:25 UTC; running this turn on {target}"


def refused_for_one_bot():
    # fallback.rs:734. Both bots receive the same refusal list.
    shared = dict(CODEX, now_s=399, fallback=KEYED, fallback_models=[AGY],
                  login_refusals=[dict(runtime="pi", bot="alpha", at=100)])
    verify(shared, [CODEX], end="failed", limited=["gpt-test"], bot="alpha")
    note = [spent("codex", "pi", automatic=False)]
    verify(dict(shared, bot="alpha"), [CODEX, KEYED], notes=note, limited=["gpt-test"], bot="beta")
    verify(dict(shared, bot="alpha", now_s=400), [CODEX, KEYED], notes=note, limited=["gpt-test"], bot="alpha")


def limited_login():
    # fallback.rs:827. Another model on the spent login is not a fallback.
    config = dict(CODEX, fallback=OTHER, fallback_models=[OTHER, AGY])
    verify(config, [CODEX, AGY], notes=[spent("codex", "antigravity")], limited=["gpt-test"], primary_limited=True)
    verify(dict(config, fallback_models=[OTHER]), [CODEX], end="failed", limited=["gpt-test"])
    verify(dict(config, primary_held=HELD), [AGY], notes=[held_to("codex", "antigravity")])
    # A different provider and a bot's own Pi key keep the named choice.
    verify(dict(config, fallback=KEYED), [CODEX, KEYED], notes=[spent("codex", "pi", automatic=False)],
           limited=["gpt-test"])
    verify(dict(PI, fallback=KEYED, fallback_models=[AGY]), [PI, KEYED],
           notes=[spent("pi", "pi", automatic=False)], limited=["kimi-main"])


def spent_company_login():
    # A held default login is skipped until its half hour has passed.
    config = dict(CODEX, fallback_models=[AGY, KEYED], login_holds=[dict(runtime="antigravity", at=100)])
    for now, target in ((1899, KEYED), (1900, AGY)):
        verify(dict(config, now_s=now), [CODEX, target], notes=[spent("codex", target["runtime"])],
               limited=["gpt-test"], primary_limited=True)
    # The hold does not remove a fallback the bot named itself.
    verify(dict(config, now_s=1899, fallback=AGY), [CODEX, AGY],
           notes=[spent("codex", "antigravity", automatic=False)], limited=["gpt-test"])


def default_order():
    # fallback.rs:880. The first usable company row wins and the primary is skipped.
    for choices, target in (([CODEX, AGY, KEYED], AGY), ([CODEX, KEYED, AGY], KEYED)):
        verify(dict(CODEX, fallback_models=choices), [CODEX, target],
               notes=[spent("codex", target["runtime"])], limited=["gpt-test"], primary_limited=True)
    blocked = dict(CODEX, fallback_models=[AGY, KEYED], blocked_fallback_runtimes=["antigravity"])
    verify(blocked, [CODEX, KEYED], notes=[spent("codex", "pi")], limited=["gpt-test"], primary_limited=True)


def explicit_choice_or_off():
    # fallback.rs:880. Neither off nor an unusable named choice becomes a company hop.
    missing = "claude login held (usage limit) until 06:25 UTC, and no fallback is ready on this computer"
    for named in (dict(off=True), dict(off=True, harness="codex", model="gpt-test"),
                  dict(harness="antigravity"), dict(AGY, rejected=True)):
        config = dict(PI, fallback=named, fallback_models=[CODEX, AGY])
        verify(config, [PI], end="failed", limited=["kimi-main"])
        result, rows = verify(dict(CLAUDE, primary_held=HELD, fallback=named, fallback_models=[CODEX, AGY]),
                              [], end="failed")
        assert result["text"] == missing
        assert rows == [("error", dict(error=missing, limit=True))], rows
    verify(dict(PI, fallback=dict(harness="synthetic-missing", model="g"), fallback_models=[CODEX, AGY]),
           [PI], end="failed", limited=["kimi-main"])


def multiple_hops():
    # fallback.rs:1233. The Pi row shares the primary's slot and is never tried.
    choices = [CODEX, KEYED, AGY]
    chain = [spent("pi", "codex"), spent("codex", "antigravity")]
    config = dict(PI, fallback_models=choices)
    verify(config, [PI, CODEX, AGY], notes=chain, limited=["kimi-main", "gpt-test"], primary_limited=True)
    verify(config, [PI, CODEX, AGY], end="failed", notes=chain, primary_limited=True,
           limited=["kimi-main", "gpt-test", "gemini-4-neon"])
    held = dict(CLAUDE, primary_held=HELD, fallback_models=[CODEX, CLAUDE, AGY])
    verify(held, [CODEX, AGY], notes=[held_to("claude", "codex"), spent("codex", "antigravity")],
           limited=["gpt-test"])


def named_hop_ends():
    # Only a company hop moves on. A spent named fallback ends the turn.
    verify(dict(PI, fallback=CODEX, fallback_models=[AGY]), [PI, CODEX], end="failed",
           notes=[spent("pi", "codex", automatic=False)], limited=["kimi-main", "gpt-test"])


if __name__ == "__main__":
    failed = []
    for case in (refused_for_one_bot, limited_login, spent_company_login, default_order,
                 explicit_choice_or_off, multiple_hops, named_hop_ends):
        try:
            case()
        except Exception:
            import traceback
            traceback.print_exc()
            failed.append(case.__name__)
        else:
            print("PASS", case.__name__, flush=True)
    if failed:
        raise SystemExit("Failed scenarios " + ", ".join(failed))
