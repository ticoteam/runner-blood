#!/usr/bin/python3
"""Check managed MCP configuration with an offline peer copied into a private fixture."""
import json
import os
from pathlib import Path
import stat
import sys


MCP = "https://fixture.invalid/mcp"
DOCS = "https://fixture.invalid/docs"
AUTH = {"Authorization": "Bearer ${FIXTURE_A}"}
SECOND = {"X-Other": "${FIXTURE_B}"}


def choices():
    first = dict(service="Tico", env="FIXTURE_A", mcp=dict(url=MCP, headers=AUTH))
    docs = dict(service="Docs", env="FIXTURE_A", mcp=dict(url=DOCS, transport="sse", headers=AUTH))
    return dict(
        tools=[
            first, dict(first, service="duplicate"),
            dict(first, service="held", env="FIXTURE_HELD", mcp=dict(url=MCP)),
            dict(first, service="missing", env="FIXTURE_NONE", mcp=dict(url=MCP)),
            dict(first, service="invalid", mcp=dict(url="https://fixture.invalid/extra", headers=SECOND)),
            dict(first, service="command", mcp=dict(url="https://fixture.invalid/extra", command="ignored")),
            dict(first, service="external", mcp=dict(url="https://outside.invalid/mcp")),
            dict(first, service="literal", mcp=dict(url="https://fixture.invalid/extra",
                                                   headers={"X-Value": "discard-me"})),
            docs,
        ],
        mcp_servers=[
            dict(name="duplicate", env="FIXTURE_A", url=MCP, headers=AUTH),
            dict(name="Tico", env="FIXTURE_B", url=MCP, headers=SECOND),
            dict(name="Docs", env="FIXTURE_A", url=DOCS, transport="http", headers=AUTH),
            dict(name="blocked", env="FIXTURE_UNRESOLVED", url="https://fixture.invalid/tools"),
        ],
    )


def expected(host):
    if host == "codex":
        return {"tico_2": dict(url=MCP, bearer_token_env_var="FIXTURE_A"),
                "tico_3": dict(url=MCP, env_http_headers={"X-Other": "FIXTURE_B"}),
                "docs": dict(url=DOCS, bearer_token_env_var="FIXTURE_A")}
    if host == "antigravity":
        primary = [{"name": "Authorization", "value": "Bearer synthetic-2"}]
        second = [{"name": "X-Other", "value": "synthetic-4"}]
        return [dict(name="tico_2", type="http", url=MCP, headers=primary),
                dict(name="docs", type="sse", url=DOCS, headers=primary),
                dict(name="tico_3", type="http", url=MCP, headers=second)]
    common = dict(type="http") if host == "claude-code" else dict(exposure="deferred")
    docs = dict(type="sse") if host == "claude-code" else common
    return {"tico_2": dict(url=MCP, headers=AUTH, **common),
            "tico_3": dict(url=MCP, headers=SECOND, **common),
            "docs": dict(url=DOCS, headers=AUTH, **docs)}


def peer():
    root = Path.cwd()
    assert os.environ.get("TICO_SYNTHETIC") == "1" and root == Path(__file__).resolve().parent
    assert stat.S_IMODE(root.stat().st_mode) == 0o700 and (root / ".synthetic").is_file()
    assert (root / ".mcp-launch").is_file()
    assert {k: v for k, v in os.environ.items() if k.startswith("FIXTURE_")} == {
        "FIXTURE_A": "synthetic-2", "FIXTURE_B": "synthetic-4"}
    assert "discard-me" not in json.dumps([sys.argv, dict(os.environ)])
    host, *args = sys.argv[1:]
    marker = int(os.environ["HUB_TOKEN"].rsplit("/", 1)[1])
    aid = os.pread(marker, 160, 0).decode("ascii")
    assert aid in {"a1", "a2"}
    wanted = expected(host) if aid == "a1" else None
    checked = False

    def confirm(actual):
        nonlocal checked
        assert actual == wanted
        assert "discard-me" not in json.dumps(actual)
        with (root / "observed").open("a") as out:
            out.write(f"{host} {aid}\n")
        checked = True

    if host == "claude-code":
        assert "--strict-mcp-config" in args
        assert args.count("--mcp-config") == (1 if wanted else 0)
        cfg = json.loads(args[args.index("--mcp-config") + 1]) if wanted else {}
        assert cfg == ({"mcpServers": wanted} if wanted else {})
        confirm(cfg.get("mcpServers"))
    else:
        assert "--mcp-config" not in args
    if host == "pi":
        folder = Path(os.environ["PI_CODING_AGENT_DIR"])
        assert folder.resolve().parent == root / "pi-agents"
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
        path = folder / "mcp.json"
        assert path.exists() == bool(wanted)
        if path.exists():
            assert path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1
        cfg = json.loads(path.read_text()) if wanted else {}
        assert cfg == ({"mcpServers": wanted} if wanted else {})
        confirm(cfg.get("mcpServers"))

    def send(**fields):
        print(json.dumps(fields), flush=True)

    def answer(**fields):
        send(jsonrpc="2.0", id=frame["id"], result=fields)

    session = "synthetic-session"
    for raw in sys.stdin:
        assert os.pread(marker, 160, 0).decode("ascii") == aid
        frame = json.loads(raw)
        method, params = frame.get("method"), frame.get("params", {})
        if host == "claude-code":
            assert checked and frame["type"] == "user"
            session = "8c80993d-0000-4000-8000-000000000001"
            send(type="system", subtype="init", session_id=session)
            send(type="user", isReplay=True, uuid=frame["uuid"], message=frame["message"], session_id=session)
            send(type="result", result="checked", subtype="success", stop_reason="end_turn")
        elif host == "pi":
            assert checked and frame["type"] == "prompt"
            send(type="response", id=frame["id"], success=True, command="prompt")
            send(type="message_end", message={"role": "assistant", "content": "checked"})
            send(type="agent_settled")
        elif method == "initialize":
            answer(agentInfo={"version": "1.5.16"}, agentCapabilities={"sessionCapabilities": {"resume": {}}})
        elif method == "initialized":
            continue
        elif method == "authenticate":
            answer()
        elif method in ("thread/start", "thread/resume"):
            confirm(params["config"].get("mcp_servers"))
            session = params.get("threadId", session)
            answer(thread={"id": session})
        elif method == "turn/start":
            assert checked
            turn = "turn-" + aid
            answer(turn={"id": turn})
            send(method="turn/started", params={"threadId": session, "turn": {"id": turn}})
            if (root / "fallback").exists():
                send(method="turn/completed", params={"threadId": session, "turn": {
                    "id": turn, "status": "failed", "error": {"message": "usage limit reached",
                    "codexErrorInfo": "usageLimitExceeded"}}})
                continue
            send(method="item/completed", params={"threadId": session, "turnId": turn, "item": {
                "type": "agentMessage", "id": aid, "text": "checked", "phase": "final_answer"}})
            send(method="turn/completed", params={"threadId": session, "turn": {"id": turn, "status": "completed"}})
        elif method in ("session/new", "session/load", "session/resume"):
            assert "mcpServers" in params
            confirm(params["mcpServers"] if wanted else (params["mcpServers"] or None))
            if not wanted:
                assert params["mcpServers"] == []
            session = params.get("sessionId", session)
            answer(sessionId=session, configOptions=[{"id": "model", "currentValue": "gemini-4-neon"},
                                                    {"id": "thinking_level", "currentValue": "high"}])
        elif method == "session/prompt":
            assert checked
            send(method="session/update", params={"sessionId": session, "update": {
                "sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "checked"}}})
            answer(stopReason="end_turn")
        else:
            raise AssertionError("unexpected provider request")


def exercise(host, fallback=False):
    import integration
    integration.FAKE = Path(__file__)
    with integration.fixture(["check"] * (1 if fallback else 2), mode="resume") as hub:
        root = hub.root
        (root / ".mcp-launch").touch()
        normal = hub.handle
        cfg = {"harness": host}
        if fallback:
            (root / "fallback").touch()
            cfg["fallback"] = {"harness": "antigravity", "model": "gemini-4-neon"}

        def handle(path, data, key):
            if path == "runners/assignments":
                return 200, [{"bot": "fixture", "runner_id": "test", "config": cfg}]
            status, body = normal(path, data, key)
            if path == "jobs/claim" and body["attempt"]:
                a = body["attempt"]
                a["config"] = cfg
                a["fixture_grants"] = [
                    dict(env="FIXTURE_A", source="synthetic", revision=2, value="discard-me"),
                    dict(env="FIXTURE_B", source="mock-reference", resolved=True, revision=4),
                    dict(env="FIXTURE_HELD", source="synthetic", held=True),
                    dict(env="FIXTURE_UNRESOLVED", source="mock-reference"),
                ]
                if a["id"] == "a1":
                    a["fixture_mcp"] = choices()
            return status, body

        hub.handle = handle
        integration.run(hub)
        assert len(hub.completions) == (1 if fallback else 2)
        for row in hub.completions.values():
            assert row["outcome"] == "completed" and row["text"] == "checked"
        expected_rows = [f"{host} a1", "antigravity a1" if fallback else f"{host} a2"]
        assert (root / "observed").read_text().splitlines() == expected_rows
        files = list(root.glob("pi-agents/*/mcp.json"))
        assert len(files) == (1 if host == "pi" else 0)
        if host == "pi":
            assert len(list((root / "pi-agents").iterdir())) == 2
            assert json.loads(files[0].read_text()) == {"mcpServers": expected("pi")}
    assert not root.exists()


if __name__ == "__main__":
    if Path(__file__).name == "fake-provider":
        peer()
    else:
        for runtime in ("claude-code", "codex", "pi", "antigravity"):
            exercise(runtime)
        exercise("codex", fallback=True)
        print("managed MCP launch, removal, isolation and fallback checks passed")
