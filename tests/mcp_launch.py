#!/usr/bin/python3
"""Check managed MCP configuration with an offline peer copied into a private fixture."""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys


MCP = "https://fixture.invalid/mcp"
DOCS = "https://fixture.invalid/docs"
AUTH = {"Authorization": "Bearer ${FIXTURE_A}"}
SECOND = {"X-Other": "${FIXTURE_B}"}
BASIC = {"X-Basic": "Basic ${FIXTURE_B}"}
EXTRA = "https://fixture.invalid/extra"
TOOLS = "https://fixture.invalid/tools"
SSE = "https://fixture.invalid/sse"
PUBLISHED = "https://tico.invalid/api/v2/tool-proxy/"
RELAY = "https://fixture.invalid/api/v2/tool-proxy/"
OMITTED = "MCP server not passed"
# Manifest wording at the pinned revision.
REASONS = {
    "codex": "Codex cannot use it: it takes http servers, not sse",
    "pi": "pi (multi-provider) cannot use it: it takes http servers, not sse",
    "antigravity": "Antigravity cannot use it: agy takes no http or sse MCP servers over ACP (its initialize offers "
                   "none), and Tico does not touch the config file in the operator's home (the operator's own servers "
                   "would reach every bot)",
}


def bearer(name):
    return {"Authorization": "Bearer ${%s}" % name}


def choices():
    first = dict(service="Tico", env="FIXTURE_A", mcp=dict(url=MCP, headers=AUTH))
    docs = dict(service="Docs", env="FIXTURE_A", mcp=dict(url=DOCS, transport="sse", headers=AUTH))
    return dict(
        tools=[
            first, dict(first, service="duplicate"),
            dict(first, service="Held", env="FIXTURE_HELD", mcp=dict(url=MCP, headers=bearer("FIXTURE_HELD"))),
            dict(first, service="missing", env="FIXTURE_NONE", mcp=dict(url=MCP, headers=bearer("FIXTURE_NONE"))),
            # No header carries this variable, so the server needs no grant.
            dict(service="open", env="FIXTURE_NONE", mcp=dict(url=TOOLS)),
            dict(first, service="invalid", mcp=dict(url="https://fixture.invalid/extra", headers=SECOND)),
            dict(first, service="command", mcp=dict(url="https://fixture.invalid/extra", command="ignored")),
            dict(first, service="external", mcp=dict(url="https://outside.invalid/mcp")),
            dict(first, service="literal", mcp=dict(url="https://fixture.invalid/extra",
                                                   headers={"X-Value": "discard-me"})),
            docs,
            # Only SSE reaches this one, declared twice and reported once.
            dict(service="Events", mcp=dict(url=SSE, transport="sse")),
            dict(service="again", mcp=dict(url=SSE, transport="sse")),
        ],
        mcp_servers=[
            dict(name="duplicate", env="FIXTURE_A", url=MCP, headers=AUTH),
            dict(name="Tico", env="FIXTURE_B", url=MCP, headers=SECOND),
            dict(name="Docs", env="FIXTURE_A", url=DOCS, transport="http", headers=AUTH),
            dict(name="Stream", env="FIXTURE_B", url=SSE, transport="sse", headers=SECOND),
            dict(name="blocked", tool="Blocked Tool", env="FIXTURE_UNRESOLVED", url=TOOLS),
            dict(name="literal", env="FIXTURE_A", url=EXTRA, headers={"X-Value": "discard-me"}),
        ],
    )


def merge_choices():
    """Relayed, repeated and colliding servers in the pinned merge order."""
    linear = dict(service="Linear", env=" FIXTURE_A ", mcp=dict(url=MCP, headers=AUTH))
    return dict(
        proxied_tools=[
            dict(env="FIXTURE_A", url=RELAY + "linear", base="https://fixture.invalid/"),
            # This base shares only the first letters of the docs path.
            dict(name="Partial App", env="FIXTURE_B", url=RELAY + "partial", base="https://fixture.invalid/do"),
        ],
        codex_stubs=["linear", "bot_linear", "tico"],
        tools=[
            linear, linear,
            dict(service="partial", env="FIXTURE_B", mcp=dict(url=DOCS, headers=SECOND)),
            dict(service="acme.docs", mcp=dict(url=f" {EXTRA} ", transport=" HTTP ")),
            dict(service="google-drive", env=None, mcp=dict(url=TOOLS, transport=None, headers=None)),
        ],
        mcp_servers=[
            # The declared server again, reached through the hub's own origin.
            dict(name="linear", tool="Linear", env="FIXTURE_A", proxied=True, upstream=MCP,
                 url=PUBLISHED + "linear/mcp", headers=AUTH),
            # Another account at the same address stays separate.
            dict(name="linear", env="FIXTURE_B", url=MCP, headers=BASIC),
            # An older hub sends no upstream for a relayed grant.
            dict(name="acme-docs", env="FIXTURE_A", proxied=True, url=PUBLISHED + "acme-docs/docs", headers=AUTH),
            dict(name="unrouted", env="FIXTURE_A", proxied=True, url="https://tico.invalid/other/mcp", headers=AUTH),
            dict(name="outside", env="FIXTURE_A", proxied=True, upstream="https://outside.invalid/mcp",
                 url=PUBLISHED + "outside/mcp", headers=AUTH),
            dict(name="sneaky", env="FIXTURE_A", url=DOCS, headers={"X-Key": "${HOME}"}),
            dict(name=" ", env="FIXTURE_A", url=DOCS, headers=AUTH),
        ],
    )


def expected(host, case="base"):
    if case == "merge":
        return merged(host)
    if host == "codex":
        return {"tico_2": dict(url=MCP, bearer_token_env_var="FIXTURE_A"),
                "tico_3": dict(url=MCP, env_http_headers={"X-Other": "FIXTURE_B"}),
                "docs": dict(url=DOCS, bearer_token_env_var="FIXTURE_A"), "open": dict(url=TOOLS)}
    if host == "antigravity":
        # ACP can encode remote servers but this pinned harness has no
        # enabled MCP transports. Even a fallback gets an empty list.
        return []
    common = dict(type="http") if host == "claude-code" else dict(exposure="deferred")
    docs = dict(type="sse") if host == "claude-code" else common
    servers = {"tico_2": dict(url=MCP, headers=AUTH, **common),
               "tico_3": dict(url=MCP, headers=SECOND, **common),
               "docs": dict(url=DOCS, headers=AUTH, **docs), "open": dict(url=TOOLS, **common)}
    if host == "claude-code":
        servers.update(events=dict(url=SSE, type="sse"), stream=dict(url=SSE, type="sse", headers=SECOND))
    return servers


def merged(host):
    if host == "antigravity":
        return []
    rows = [("linear", RELAY + "linear/mcp", AUTH), ("acme_docs", EXTRA, {}), ("google_drive", TOOLS, {}),
            ("linear_2", MCP, BASIC), ("acme_docs_2", RELAY + "acme-docs/docs", AUTH)]
    if host == "codex":
        # Codex has environment fields for a bearer or a bare value only.
        fields = {"Authorization": dict(bearer_token_env_var="FIXTURE_A"),
                  "X-Basic": dict(http_headers={"X-Basic": "Basic synthetic-4"})}
        servers = {name: dict(url=url, **fields.get(next(iter(headers), None), {})) for name, url, headers in rows}
        servers["bot_linear_2"] = servers.pop("linear")
        return dict(servers, linear=dict(enabled=False), bot_linear=dict(enabled=False))
    common = dict(type="http") if host == "claude-code" else dict(exposure="deferred")
    return {name: dict(url=url, **common, **(dict(headers=headers) if headers else {}))
            for name, url, headers in rows}


def omissions(host, case="base"):
    """Turn diagnostics in order: missing grants and relays, then what the harness cannot take."""
    if case == "merge":
        lines = [f"partial: {OMITTED}. Tico holds its key, so it is reached through Tico, and its address {DOCS} is not "
                 "under Partial App's API address https://fixture.invalid/do. Set that address to the MCP server's in "
                 "Library > Apps > Partial App"]
        # The relayed grant is the declared linear server, so it adds no line.
        refused = ["linear", "acme.docs", "google-drive", "linear", "acme-docs"] if host == "antigravity" else []
    else:
        lines = [f"held: {OMITTED}, FIXTURE_HELD is not granted to this bot",
                 f"missing: {OMITTED}, FIXTURE_NONE is not granted to this bot"]
        # Docs is declared over SSE and granted over HTTP. Codex and Pi pass
        # the grant and say nothing about the declaration.
        refused = {"claude-code": [], "antigravity": ["tico", "open", "docs", "events", "tico", "stream"]}.get(
            host, ["events", "stream"])
    return lines + [f"{name}: {OMITTED}. {REASONS[host]}" for name in refused]


def rejections(case):
    """Grants refused before a harness is chosen, in the runner's own log."""
    lines = {"base": [f"Blocked Tool: {OMITTED}, its key did not reach this turn",
                      f"literal: {OMITTED}. mcp.headers.X-Value holds a value this fixture does not pass"],
             "merge": [f"unrouted: {OMITTED}, its address is not Tico's tool proxy",
                       f"outside: {OMITTED}. mcp.url is not an address this fixture passes",
                       f"sneaky: {OMITTED}. mcp.headers.X-Key uses ${{HOME}}, but only the entry's own env variable "
                       "(${FIXTURE_A}) may be a placeholder"]}[case]
    return [f"Tico runner: fixture: {line}" for line in lines]


def peer():
    root = Path.cwd()
    assert os.environ.get("TICO_SYNTHETIC") == "1" and root == Path(__file__).resolve().parent
    assert stat.S_IMODE(root.stat().st_mode) == 0o700 and (root / ".synthetic").is_file()
    case = (root / ".mcp-launch").read_text()
    assert case in {"base", "merge"}
    assert {k: v for k, v in os.environ.items() if k.startswith("FIXTURE_")} == {
        "FIXTURE_A": "synthetic-2", "FIXTURE_B": "synthetic-4"}
    assert "discard-me" not in json.dumps([sys.argv, dict(os.environ)])
    host, *args = sys.argv[1:]
    marker = int(os.environ["HUB_TOKEN"].rsplit("/", 1)[1])
    aid = os.pread(marker, 160, 0).decode("ascii")
    assert aid in {"a1", "a2"}
    wanted = expected(host, case) if aid == "a1" or host == "antigravity" else None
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
        assert path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1
        cfg = json.loads(path.read_text())
        assert cfg == {"mcpServers": wanted or {}}
        confirm(cfg["mcpServers"] or None)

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
            confirm(params["mcpServers"])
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


def exercise(host, fallback=False, case="base"):
    import integration
    integration.FAKE = Path(__file__)
    count = 1 if fallback or host == "antigravity" else 2
    with integration.fixture(["check"] * count, mode="resume") as hub:
        root = hub.root
        (root / ".mcp-launch").write_text(case)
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
                    a["fixture_mcp"] = merge_choices() if case == "merge" else choices()
            return status, body

        hub.handle = handle
        result = subprocess.run([integration.RUNNER, "run"], **hub.options, check=True, timeout=35,
                                capture_output=True, text=True)
        assert not hub.errors and hub.heartbeat
        assert len(hub.completions) == count
        for row in hub.completions.values():
            assert row["outcome"] == "completed" and row["text"] == "checked"
        expected_rows = [f"{host} a1"]
        if fallback:
            expected_rows.append("antigravity a1")
        elif count == 2:
            expected_rows.append(f"{host} a2")
        assert (root / "observed").read_text().splitlines() == expected_rows
        said = {aid: [row["payload"]["text"] for _, row in sorted(rows.items())
                      if row["kind"] == "diagnostic" and OMITTED in row["payload"].get("text", "")]
                for aid, rows in hub.events.items()}
        wanted = omissions(host, case) + (omissions("antigravity", case) if fallback else [])
        assert said.get("a1", []) == wanted, said
        # The second turn declares nothing. A fallback does not repeat the log.
        assert not said.get("a2"), said
        logged = [line for line in result.stderr.splitlines() if OMITTED in line]
        assert logged == rejections(case), logged
        assert "discard-me" not in result.stdout + result.stderr + json.dumps(hub.events)
        files = list(root.glob("pi-agents/*/mcp.json"))
        assert len(files) == (2 if host == "pi" else 0)
        if host == "pi":
            assert len(list((root / "pi-agents").iterdir())) == 2
            configs = [json.loads(path.read_text()) for path in files]
            assert {"mcpServers": expected("pi", case)} in configs and {"mcpServers": {}} in configs
    assert not root.exists()


if __name__ == "__main__":
    if Path(__file__).name == "fake-provider":
        peer()
    else:
        for runtime in ("claude-code", "codex", "pi", "antigravity"):
            exercise(runtime)
            exercise(runtime, case="merge")
        exercise("codex", fallback=True)
        exercise("codex", fallback=True, case="merge")
        from pi_tools import exercise_lease
        exercise_lease(False)
        exercise_lease(True)
        print("managed MCP launch, merge, relay, omission, removal, isolation and fallback checks passed")
