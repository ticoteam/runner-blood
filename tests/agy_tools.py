"""Exercise Tico's synthetic team tool through a real fake ACP child and stdio grandchild."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def protocol_checks(rpc, *, restricted=False, transient=False):
    for wanted, expected in (("1900-01-01", "2025-11-25"), ("2025-06-18", "2025-06-18"),
                             ("2025-03-26", "2025-03-26")):
        info = rpc("initialize", {"protocolVersion": wanted})["result"]
        assert info["protocolVersion"] == expected and info["serverInfo"]["name"] == "tico"
    assert rpc("ping", {})["result"] == {}
    tools = rpc("tools/list", {})["result"]["tools"]
    if restricted:
        assert tools == []
        return
    assert [tool["name"] for tool in tools] == ["tico_call", "tico_mention_search", "tico_team_show"]
    lookup = tools[1]["inputSchema"]
    assert lookup["properties"]["limit"] == dict(type="integer", minimum=1, maximum=50)
    schema = tools[2]["inputSchema"]
    assert schema["type"] == "object" and not schema.get("required")
    assert {k: v["type"] for k, v in schema["properties"].items()} == {"person": "string", "team": "string"}
    if transient:
        failed = rpc("tools/call", dict(name="tico_call", arguments={"tool": "tico_team_show"}))["result"]
        assert failed["isError"] and failed["structuredContent"]["error"] == "unavailable"
        assert rpc("tools/list", {})["result"]["tools"] == tools
    assert rpc("tico/unknown", {})["error"]["code"] == -32601
    assert rpc("tools/call", {"name": "unknown"})["error"]["code"] == -32602
    assert rpc("tools/call", dict(name="tico_team_show", arguments="Alice"))["error"]["code"] == -32602

    def refused(name, arguments, error):
        result = rpc("tools/call", dict(name=name, arguments=arguments))["result"]
        assert result["isError"] and result["structuredContent"]["error"] == error
        assert not result["structuredContent"]["retryable"]
        assert json.loads(result["content"][0]["text"]) == result["structuredContent"]

    for bad in ({"person": 7}, {"team": ["Design"]}, {"unknown": 1}, {"team": "x" * 1024}):
        refused("tico_team_show", bad, "validation")
    for limit in (True, 0, 2.5, 51, "3"):
        refused("tico_mention_search", {"limit": limit}, "validation")
    for bad in ({}, {"tool": "tico_call"}, {"tool": "tico_find"}, {"tool": "tico_team_show", "path": "org"},
                {"method": "POST", "path": "org"}, {"method": "GET", "path": "me"},
                {"method": "GET", "path": "org?team=Other"}):
        refused("tico_call", bad, "usage")
    refused("tico_call", {"tool": "tico_team_show", "arguments": {"bogus": True}}, "validation")


def tool_reads(rpc):
    for name, args in [
        ("tico_mention_search", dict(q="Zoë & Lee", task="#9", thread="chat/a", limit=50.0)),
        ("tico_call", dict(tool="tico_mention_search", arguments=dict(q="", limit=1))),
        ("tico_call", dict(method="GET", path="/api/v2/mentions", query=dict(q="Ops"))),
    ]:
        result = rpc("tools/call", dict(name=name, arguments=args))["result"]
        expected = [dict(handle="bot:synthetic", on_task=True)]
        assert not result["isError"] and result["structuredContent"] == {"result": expected}
        assert json.loads(result["content"][0]["text"]) == expected
    chart = rpc("tools/call", dict(name="tico_call", arguments=dict(
        tool="tico_team_show", arguments=dict(team="R&D", person="human:Ops"))))["result"]
    assert not chart["isError"] and chart["structuredContent"]["name"] == "Fixture Team"


def peer():
    assert os.environ["TICO_SYNTHETIC"] == "1" and Path(".synthetic").is_file()
    assert sys.argv[1] == "antigravity"
    switching = Path("switching").exists()
    switch = os.environ.get("HUB_MCP")
    assert switch in (None, "off")
    active = Path("enabled").exists() and switch is None
    session = "a9000000-0000-4000-8000-000000000001"
    pipe, serial, prompts = None, 0, 0

    def send(**fields):
        print(json.dumps(dict(jsonrpc="2.0", **fields)), flush=True)

    def rpc(method, params):
        nonlocal serial
        serial += 1
        pipe.stdin.write(json.dumps(dict(jsonrpc="2.0", id=serial, method=method, params=params)) + "\n")
        pipe.stdin.flush()
        reply = json.loads(pipe.stdout.readline())
        assert reply["id"] == serial and reply["jsonrpc"] == "2.0"
        return reply

    try:
        for line in sys.stdin:
            msg = json.loads(line)
            if "id" not in msg:
                continue
            method, params = msg["method"], msg["params"]
            if method == "initialize":
                send(id=msg["id"], result=dict(agentInfo=dict(version="1.5.16"),
                                               agentCapabilities=dict(sessionCapabilities=dict(resume={}))))
            elif method == "authenticate":
                send(id=msg["id"], result={})
            elif method in ("session/new", "session/resume"):
                if method == "session/resume":
                    assert switching and params["sessionId"] == session
                assert pipe is None
                if switching:
                    with open("openings", "a") as log:
                        print(method, switch or "unset", file=log)
                if active:
                    server, = params["mcpServers"]
                    env = {item["name"]: item["value"] for item in server["env"]}
                    assert server["name"] == "tico" and Path(server["command"]).resolve() == Path("binary").resolve()
                    assert env["HUB_BOT"] == "fixture" and env["HUB_TOKEN"] == os.environ["HUB_TOKEN"]
                    assert env["HUB_API_URL"] == json.loads(Path("runner.json").read_text())["url"]
                    assert env["HUB_TOKEN"].startswith("tico-file:/dev/fd/")
                    fd = int(env["HUB_TOKEN"].rsplit("/", 1)[1])
                    assert server["args"] == ["fixture-tools", str(fd)]
                    assert '"a1"' not in line and "Bearer" not in line
                    pipe = subprocess.Popen([server["command"], *server["args"]], pass_fds=(fd,),
                                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                            env=dict(env, HOME=".", PATH="/usr/bin:/bin"))
                    pipe.stdin.write('invalid\n{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
                    pipe.stdin.flush()
                    assert json.loads(pipe.stdout.readline())["error"]["code"] == -32700
                    protocol_checks(rpc, restricted=switching and method == "session/resume",
                                    transient=switching and method == "session/new")
                else:
                    assert params["mcpServers"] == []
                send(id=msg["id"], result=dict(sessionId=session, configOptions=[
                    dict(id="model", currentValue="gemini-4-neon"),
                    dict(id="thinking_level", category="thought_level", currentValue="high")]))
            elif method == "session/prompt":
                prompts += 1
                assert params["sessionId"] == session
                if active:
                    if not switching and prompts == 1:
                        tool_reads(rpc)
                    args = dict(person="Alice", team="Design") if prompts == 1 else {}
                    result = rpc("tools/call", dict(name="tico_team_show", arguments=args))["result"]
                    expected = dict(name="Fixture Team", members=[])
                    assert not result["isError"] and result["structuredContent"] == expected
                    assert json.loads(result["content"][0]["text"]) == expected
                with open("observed", "a") as log:
                    print(os.getpid(), pipe.pid if pipe else 0, prompts, file=log)
                send(method="session/update", params=dict(sessionId=session, update=dict(
                    sessionUpdate="agent_message_chunk", content=dict(type="text", text=f"answer {prompts}"))))
                send(id=msg["id"], result=dict(stopReason="end_turn"))
                if active and prompts == 1 and not switching:
                    until = time.monotonic() + 6
                    while not Path("park").exists():
                        assert time.monotonic() < until
                        time.sleep(0.005)
                    result = rpc("tools/call", dict(name="tico_team_show"))["result"]
                    assert result["isError"] and result["structuredContent"] == {"error": "no_active_turn"}
                    Path("refused").touch()
            else:
                raise AssertionError("unexpected peer request")
    finally:
        if pipe:
            pipe.stdin.close()
            assert pipe.wait(timeout=3) == 0


def exercise(enabled, switching=False):
    import integration
    config = dict(harness="antigravity", runtime="antigravity", model="gemini-4-neon", fallback=dict(off=True))
    # A legacy claim, null and true all keep the same host. Switching off
    # retires that host and its tool subprocess. Re-enabling must resume.
    flags = [{}, {"hub_mcp": None}, {"hub_mcp": True}, {"hub_mcp": False},
             {"hub_mcp": False}, {"hub_mcp": True}, {}] if switching else [{}]
    with integration.fixture(["first"] * len(flags), mode="resume") as hub:
        root = hub.root
        (root / "fake-provider").write_text("#!/usr/bin/python3\n" + Path(__file__).read_text())
        (root / "binary").symlink_to(integration.RUNNER)
        if enabled:
            (root / "enabled").touch()
        if switching:
            (root / "switching").touch()
            hub.options["env"]["HUB_MCP"] = "off"
        settings = root / "runner.json"
        options = json.loads(settings.read_text())
        options.update(synthetic=dict(team_tool=enabled), idle_exit_ms=2400)
        settings.write_text(json.dumps(options))
        hub.options.update(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        original, seen, identities = hub.handle, [], []

        def answer(path, data, key):
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=config)]
            if path == "me":
                identities.append(key)
                if switching and len(identities) <= 2:
                    return 503, {}
                packs = [] if switching and hub.claims == 6 else ["core"]
                return 200, dict(kind="bot", tool_packs=packs)
            if path == "mentions" or path.startswith("mentions?"):
                seen.append((path, key))
                return 200, [dict(handle="bot:synthetic", on_task=True)]
            if path == "org" or path.startswith("org?"):
                seen.append((path, key))
                return 200, dict(name="Fixture Team", members=[])
            if path == "jobs/claim" and (root / "refused").exists() and hub.claims == 1 and not hub.pending:
                hub.pending.append("second")
            status, body = original(path, data, key)
            if path == "jobs/claim" and body["attempt"]:
                body["attempt"]["config"] = config
                if switching:
                    body["attempt"].update(flags[hub.claims - 1])
            if path == "attempts/a1/complete":
                (root / "park").touch()
            return status, body

        hub.handle = answer
        integration.run(hub)
        if switching:
            assert identities == ["fixture-tool:a1"] * 3 + ["fixture-tool:a6"]
            assert hub.claims == len(hub.completions) == len(hub.starts) == len(flags)
            assert len(set(hub.starts.values())) == 1
            assert (root / "openings").read_text().splitlines() == [
                "session/new unset", "session/resume off", "session/resume unset"]
            assert seen == [("org?person=Alice&team=Design", "fixture-tool:a1"),
                            ("org", "fixture-tool:a2"), ("org", "fixture-tool:a3"),
                            ("org?person=Alice&team=Design", "fixture-tool:a6"), ("org", "fixture-tool:a7")]
            records = [tuple(map(int, line.split())) for line in (root / "observed").read_text().splitlines()]
            hosts, tools, prompts = zip(*records)
            assert len(set(hosts)) == 3 and hosts[0] == hosts[1] == hosts[2]
            assert hosts[3] == hosts[4] and hosts[5] == hosts[6]
            assert tools[0] == tools[1] == tools[2] and tools[3] == tools[4] == 0
            assert tools[5] == tools[6] and len(set(tools)) == 3
            assert prompts == (1, 2, 3, 1, 2, 1, 2)
            for n, prompt in enumerate(prompts, 1):
                result = hub.completions[f"a{n}"]
                assert result["outcome"] == "completed" and result["text"] == f"answer {prompt}"
            return
        assert identities == (["fixture-tool:a1"] if enabled else [])
        assert seen == ([("mentions?q=Zo%C3%AB+%26+Lee&task=%239&thread=chat%2Fa&limit=50", "fixture-tool:a1"),
                         ("mentions?limit=1", "fixture-tool:a1"), ("mentions?q=Ops", "fixture-tool:a1"),
                         ("org?person=human%3AOps&team=R%26D", "fixture-tool:a1"),
                         ("org?person=Alice&team=Design", "fixture-tool:a1"),
                         ("org", "fixture-tool:a2")] if enabled else []), (
                             enabled, len(seen), hub.claims, len(hub.completions),
                             (root / "peer-error").read_text() if (root / "peer-error").is_file() else "no peer error")
        records = (root / "observed").read_text().splitlines()
        assert len({line.rsplit(" ", 1)[0] for line in records}) == 1
        assert len(records) == len(hub.completions) == (2 if enabled else 1)
        for n in range(1, len(records) + 1):
            aid = f"a{n}"
            result = hub.completions[aid]
            assert result["outcome"] == "completed" and result["text"] == f"answer {n}"
            assert [row["payload"]["text"] for row in hub.events[aid].values()
                    if row["kind"] == "message" and row["payload"].get("final")] == [f"answer {n}"]


if __name__ == "__main__":
    if os.environ.get("TICO_SYNTHETIC") == "1":
        try:
            peer()
        except Exception as error:
            import traceback
            failure = traceback.extract_tb(error.__traceback__)
            line = next((row.lineno for row in reversed(failure) if row.filename == __file__), 0)
            Path("peer-error").write_text(f"{type(error).__name__} line={line}")
            raise
    else:
        sys.dont_write_bytecode = True
        for enabled in (False, True):
            exercise(enabled)
            print("PASS synthetic ACP team tool", "active, parked, rotated" if enabled else "disabled", flush=True)
        exercise(True, switching=True)
        print("PASS synthetic ACP team tool signal across seven claims", flush=True)
