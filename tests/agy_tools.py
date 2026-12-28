"""Exercise Tico's synthetic team tool through a real fake ACP child and stdio grandchild."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time


def protocol_checks(rpc):
    for wanted, expected in (("1900-01-01", "2025-11-25"), ("2025-06-18", "2025-06-18"),
                             ("2025-03-26", "2025-03-26")):
        info = rpc("initialize", {"protocolVersion": wanted})["result"]
        assert info["protocolVersion"] == expected and info["serverInfo"]["name"] == "tico"
    assert rpc("ping", {})["result"] == {}
    tool, = rpc("tools/list", {})["result"]["tools"]
    assert tool["name"] == "tico_team_show"
    schema = tool["inputSchema"]
    assert schema["type"] == "object" and not schema.get("required")
    assert {k: v["type"] for k, v in schema["properties"].items()} == {"person": "string", "team": "string"}
    assert rpc("tico/unknown", {})["error"]["code"] == -32601
    assert rpc("tools/call", {"name": "unknown"})["error"]["code"] == -32602
    for bad in ({"person": 7}, {"team": ["Design"]}, "Alice", {"team": "x&y"}, {"unknown": 1}):
        assert rpc("tools/call", dict(name="tico_team_show", arguments=bad))["error"]["code"] == -32602


def peer():
    assert os.environ["TICO_SYNTHETIC"] == "1" and Path(".synthetic").is_file()
    assert sys.argv[1] == "antigravity"
    active = Path("enabled").exists()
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
            elif method == "session/new":
                assert pipe is None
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
                    protocol_checks(rpc)
                else:
                    assert params["mcpServers"] == []
                send(id=msg["id"], result=dict(sessionId=session, configOptions=[
                    dict(id="model", currentValue="gemini-4-neon"),
                    dict(id="thinking_level", category="thought_level", currentValue="high")]))
            elif method == "session/prompt":
                prompts += 1
                assert params["sessionId"] == session
                if active:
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
                if active and prompts == 1:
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


def exercise(enabled):
    import integration
    config = dict(harness="antigravity", runtime="antigravity", model="gemini-4-neon", fallback=dict(off=True))
    with integration.fixture(["first"], mode="resume") as hub:
        root = hub.root
        (root / "fake-provider").write_text("#!/usr/bin/python3\n" + Path(__file__).read_text())
        (root / "binary").symlink_to(integration.RUNNER)
        if enabled:
            (root / "enabled").touch()
        settings = root / "runner.json"
        options = json.loads(settings.read_text())
        options.update(synthetic=dict(team_tool=enabled), idle_exit_ms=2400)
        settings.write_text(json.dumps(options))
        hub.options.update(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        original, seen = hub.handle, []

        def answer(path, data, key):
            if path == "runners/assignments":
                return 200, [dict(bot="fixture", runner_id="test", config=config)]
            if path == "org" or path.startswith("org?"):
                seen.append((path, key))
                return 200, dict(name="Fixture Team", members=[])
            if path == "jobs/claim" and (root / "refused").exists() and hub.claims == 1 and not hub.pending:
                hub.pending.append("second")
            status, body = original(path, data, key)
            if path == "jobs/claim" and body["attempt"]:
                body["attempt"]["config"] = config
            if path == "attempts/a1/complete":
                (root / "park").touch()
            return status, body

        hub.handle = answer
        integration.run(hub)
        assert seen == ([("org?person=Alice&team=Design", "fixture-tool:a1"),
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
