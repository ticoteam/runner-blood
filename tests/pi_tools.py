#!/usr/bin/python3
"""Pi reads private deferred server settings under one synthetic bot."""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

KEYS = ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "XAI_API_KEY",
        "GEMINI_API_KEY", "TICOAI_GATEWAY_KEY")
BLANK = dict.fromkeys(KEYS, "")
DECLARED = "https://fixture.invalid/mcp"
EXTRA = "https://fixture.invalid/extra"


def send(**frame):
    print(json.dumps(frame), flush=True)


def verify_stdio():
    assert not os.environ["HUB_TOKEN"]
    assert all(os.environ[key] == "" for key in KEYS)
    send(status="clean")


def start_tool(server):
    assert Path(server["command"]).resolve() == Path("binary").resolve()
    assert server["args"] == ["fixture-tools", "${HUB_TOKEN}"]
    assert server["description"].startswith("Tico: ")
    expected = dict(BLANK, HUB_TOKEN="${HUB_TOKEN}", HUB_API_URL="${HUB_API_URL}", HUB_BOT="${HUB_BOT}")
    assert server["env"] == expected
    env = dict(BLANK, HOME=".", PATH="/usr/bin:/bin")
    for name in ("HUB_TOKEN", "HUB_API_URL", "HUB_BOT"):
        env[name] = os.environ[name]
    assert env["HUB_TOKEN"].startswith("tico-file:/dev/fd/")
    fd = int(env["HUB_TOKEN"].rsplit("/", 1)[1])
    return subprocess.Popen([server["command"], "fixture-tools", env["HUB_TOKEN"]], env=env, pass_fds=(fd,),
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)


def peer():
    assert os.environ["TICO_SYNTHETIC"] == "1" and Path(".synthetic").is_file()
    if sys.argv[1:] == ["fixture-stdio"]:
        return verify_stdio()
    assert sys.argv[1] == "pi"
    tools = sys.argv[sys.argv.index("--tools") + 1].split(",")
    assert "tool_search" in tools and not any(x.startswith("mcp__") for x in tools)
    folder = Path(os.environ["PI_CODING_AGENT_DIR"])
    assert folder.resolve().parent == Path("pi-agents").resolve()
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700
    file = folder / "mcp.json"
    assert file.is_file() and not file.is_symlink() and file.stat().st_nlink == 1
    data = file.read_bytes()
    assert b"discard-me" not in data and b"/dev/fd/" not in data and b"synthetic-7" not in data
    servers = json.loads(data)["mcpServers"]
    for row in servers.values():
        assert row["exposure"] == "deferred" and "toolExposure" not in row
    active = os.environ.get("HUB_MCP") != "off"
    assert ("tico" in servers) == active
    if Path(".mcp.json").exists():
        assert set(servers) - {"tico"} == {"docs", "local", "project"}
        assert servers["docs"] == dict(url=DECLARED, headers={"Authorization": "Bearer ${FIXTURE_DOCS}"},
                                       exposure="deferred")
        assert servers["project"] == dict(type="http", url=EXTRA, exposure="deferred")
        local = servers["local"]
        assert local == dict(command="./fake-provider", args=["fixture-stdio"],
                             exposure="deferred", env=dict(BLANK, HUB_TOKEN=""))
        inherited = dict(os.environ)
        inherited.update(dict.fromkeys(KEYS, "synthetic"))
        result = subprocess.check_output([local["command"], *local["args"]],
                                         env={**inherited, **local["env"]}, timeout=5)
        assert json.loads(result) == {"status": "clean"}
    else:
        assert set(servers) == ({"tico"} if active else set())
    bridge = start_tool(servers["tico"]) if active else None
    try:
        for line in sys.stdin:
            row = json.loads(line)
            assert row["type"] == "prompt"
            fd = int(os.environ["HUB_TOKEN"].rsplit("/", 1)[1])
            aid = os.pread(fd, 16, 0).decode()
            assert active == (aid != "a3")
            assert file.read_bytes() == data
            if bridge:
                payload = dict(jsonrpc="2.0", id=aid, method="tools/call", params=dict(name="tico_team_show"))
                bridge.stdin.write(json.dumps(payload) + "\n")
                bridge.stdin.flush()
                reply = json.loads(bridge.stdout.readline())
                assert reply["id"] == aid and not reply["result"]["isError"]
                assert reply["result"]["structuredContent"] == dict(lease=aid)
            with Path("observed-pi").open("a") as trace:
                print(aid, os.getpid(), bridge.pid if bridge else 0, folder.name, file.stat().st_ino, file.stat().st_mtime_ns,
                      file=trace)
            send(type="response", id=row["id"], success=True, command="prompt")
            send(type="message_end", message={"role": "assistant", "content": "checked"})
            send(type="agent_settled")
    finally:
        if bridge:
            bridge.stdin.close()
            bridge.wait(timeout=3)


def exercise_lease(project):
    import integration
    with integration.fixture(["check"] * 4, "resume") as hub:
        root = hub.root
        (root / "fake-provider").write_bytes(Path(__file__).read_bytes())
        (root / "binary").symlink_to(integration.RUNNER)
        settings = root / "runner.json"
        settings.write_text(json.dumps(dict(json.loads(settings.read_text()), synthetic=dict(team_tool=True))))
        if project:
            rows = dict(docs=dict(url=EXTRA), project=dict(url=EXTRA, type="http"),
                        local=dict(command="./fake-provider", args=["fixture-stdio"],
                                   env=dict(TICOAI_GATEWAY_KEY="discard-me")),
                        old=dict(type="sse", url=EXTRA), tico=dict(url=EXTRA),
                        skipped=dict(command="not-a-fixture"), blocked=dict(url="https://elsewhere.invalid"))
            (root / ".mcp.json").write_text(json.dumps(dict(mcpServers=rows)))
        original, seen = hub.handle, []

        def handle(path, data, key):
            if path in ("me", "org"):
                seen.append((path, key))
                return 200, dict(kind="bot") if path == "me" else dict(lease=key.split(":")[-1])
            status, reply = original(path, data, key)
            if path == "jobs/claim" and reply["attempt"]:
                attempt = reply["attempt"]
                if attempt["id"] == "a3":
                    attempt["hub_mcp"] = False
                if project:
                    attempt["fixture_grants"] = [dict(env="FIXTURE_DOCS", source="synthetic", revision=7)]
                    attempt["fixture_mcp"] = dict(tools=[dict(service="docs", env="FIXTURE_DOCS", mcp=dict(
                        url=DECLARED, headers={"Authorization": "Bearer ${FIXTURE_DOCS}"}))])
            return status, reply

        hub.handle = handle
        hub.options.update(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            integration.run(hub)
        finally:
            if (root / "peer-errors").is_file():
                print("Pi fixture failure at peer lines", (root / "peer-errors").read_text().split(), flush=True)
        assert len(hub.completions) == 4 and all(
            x["outcome"] == "completed" and x["text"] == "checked" for x in hub.completions.values())
        assert seen == [(method, "fixture-tool:" + aid)
                        for aid, method in (("a1", "me"), ("a1", "org"), ("a2", "org"), ("a4", "me"), ("a4", "org"))]
        a, b, c, d = [line.split() for line in (root / "observed-pi").read_text().splitlines()]
        assert [row[0] for row in (a, b, c, d)] == ["a1", "a2", "a3", "a4"]
        assert a[1:] == b[1:] and a[2] != "0"
        assert len({a[1], c[1], d[1]}) == 3 and c[2] == "0" and d[2] != a[2]
        assert a[3:] == d[3:] and c[3] != a[3]
        files = list((root / "pi-agents").glob("*/mcp.json"))
        assert len(files) == 2
        for entry in files:
            assert ("tico" in json.loads(entry.read_bytes())["mcpServers"]) == (entry.parent.name == a[3])
    print("PASS deferred Pi tools, lease rotation, off and restored", "with project" if project else "hub only", flush=True)


if __name__ == "__main__":
    if Path(__file__).name == "fake-provider":
        try:
            peer()
        except Exception as exc:
            trace = exc.__traceback__
            with Path("peer-errors").open("a") as out:
                while trace:
                    if trace.tb_frame.f_code.co_filename == __file__:
                        print(trace.tb_lineno, file=out)
                    trace = trace.tb_next
            sys.exit(1)
    else:
        sys.dont_write_bytecode = True
        exercise_lease(False)
        exercise_lease(True)
