#!/usr/bin/python3 -B
"""Claude Code on a computer whose organization limits it, with a scripted command only.

    python3 tests/real_managed_claude.py RUNNER [--computer]

The project's settings and the ones a plan brings are in the fixture's own
folders. `--computer` also writes this machine's folder for managed settings, so
it is for a hosted machine that is thrown away and refuses to run anywhere else."""
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
MANAGED = Path("/Library/Application Support/ClaudeCode" if sys.platform == "darwin" else "/etc/claude-code")
NO_BYPASS = {"permissions": {"disableBypassPermissionsMode": "disable"}}
NO_AUTO = {"disableAutoMode": "disable"}


def send(**fields):
    print(json.dumps(fields), flush=True)


def peer(root):
    """One Claude process. Like the real one, it takes no servers but the organization's where that has a list."""
    flags = sys.argv[1:]
    if (MANAGED / "managed-mcp.json").exists() and {"--strict-mcp-config", "--mcp-config"} & set(flags):
        print("You cannot dynamically configure MCP servers when an enterprise MCP config is present", file=sys.stderr)
        raise SystemExit(1)
    if "--resume" in flags and "--fork-session" not in flags:
        assert "--name" not in flags, flags
    else:
        assert flags.count("--name") == 1 and flags[flags.index("--name") + 1] == "Tico demo", flags
    assert flags.count("--permission-mode") == 1, flags
    mode = flags[flags.index("--permission-mode") + 1]
    with (root / "starts").open("a") as log:
        log.write(json.dumps(dict(pid=os.getpid(), mode=mode, flags=flags)) + "\n")
    session = flags[flags.index("--resume" if "--resume" in flags else "--session-id") + 1]
    for line in sys.stdin:
        frame = json.loads(line)
        if frame["type"] == "control_request":
            send(type="control_response", response=dict(subtype="success", request_id=frame["request_id"], response={}))
        if frame["type"] != "user":
            continue
        if (root / "organization-login").exists():
            # The organization's settings arrive with the plan's own sign-in.
            (Path(os.environ["CLAUDE_CONFIG_DIR"]) / "remote-settings.json").write_text(json.dumps(NO_BYPASS))
        text = f"ran in {mode}"
        send(type="system", subtype="init", session_id=session)
        send(type="user", uuid=frame.get("uuid"), message=frame["message"], isReplay=True, session_id=session)
        send(type="assistant", message=dict(id="m", model="claude-opus-5-6", content=[dict(type="text", text=text)]))
        send(type="result", subtype="success", stop_reason="end_turn", result=text,
             usage=dict(input_tokens=2, output_tokens=1))


command = Path(sys.argv[0])
if command.name == "claude":
    home = command.resolve().parent.parent
    if "HUB_TOKEN" in os.environ and sys.argv[1:] != ["--version"]:
        peer(home)
        raise SystemExit(0)
    probe = home / "probe.py"
    exec(compile(probe.read_bytes(), str(probe), "exec"))
    raise SystemExit(0)

import full_providers_login as live  # noqa: E402

TOKEN = dict(value="synthetic-plan-token", env="CLAUDE_CODE_OAUTH_TOKEN")
LOGIN = dict(value=json.dumps(dict(claudeAiOauth=dict(
    accessToken="synthetic-access", refreshToken="synthetic-refresh", expiresAt=99999999999999))))


def turns(sign_in, *steps):
    """One turn after each step, all in one conversation. Gives each answer, every start and the log."""
    with live.fixture() as hub:
        executable = hub.root / "bin/claude"
        executable.rename(hub.root / "probe.py")
        shutil.copyfile(__file__, executable)
        executable.chmod(0o700)
        waiting = list(enumerate(steps))

        def done():
            with hub.guard:
                given = len(steps) - len(waiting)
                if len(hub.completions) < given:
                    return False
                if not waiting:
                    return True
                i, step = waiting.pop(0)
                step(hub.root)
                row = live.attempt(f"m{i}", "claude-code")
                row["message"]["conversation_id"] = "one-conversation"
                hub.grants[row["token"]] = dict(credentials=[], subscriptions=[live.plan("claude", **sign_in)])
                hub.turns.append(row)
                return False

        log = live.runs(hub, done, 90)
        said = []
        for i in range(len(steps)):
            assert hub.completions[f"m{i}"]["outcome"] == "completed", (hub.completions, log[-2000:])
            wire = json.dumps([hub.events[f"m{i}"], hub.completions[f"m{i}"]])
            found = [mode for mode in ("bypassPermissions", "auto", "default") if f"ran in {mode}" in wire]
            assert len(found) == 1, wire
            said += found
        starts = [json.loads(line) for line in (hub.root / "starts").read_text().splitlines()]
        return said, starts, log


def rules(path, content):
    def step(root):
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(content))
    return step


def nothing(root):
    pass


def usual(starts):
    for row in starts:
        assert "--strict-mcp-config" in row["flags"] and row["flags"].count("--mcp-config") == 1, row
        servers = json.loads(row["flags"][row["flags"].index("--mcp-config") + 1])["mcpServers"]
        assert "tico" in servers, servers


def project():
    """A rule that comes between two turns replaces the process that was kept."""
    settings = "work/bot-demo/.claude/settings"
    said, starts, _ = turns(TOKEN, nothing, rules(settings + ".json", NO_BYPASS), rules(settings + ".local.json", NO_AUTO))
    assert said == ["bypassPermissions", "auto", "default"], said
    assert [row["mode"] for row in starts] == said and len({row["pid"] for row in starts}) == 3, starts
    usual(starts)
    print("PASS a project's settings take away bypass and then auto between turns", flush=True)


def organization():
    """The settings an organization sends are beside the sign-in that a turn uses."""
    said, starts, _ = turns(TOKEN, nothing, rules(".claude/settings.json", NO_BYPASS),
                            rules(".claude/remote-settings.json", NO_BYPASS))
    assert said == ["bypassPermissions", "bypassPermissions", "auto"], said
    usual(starts)
    said, starts, log = turns(LOGIN, lambda root: (root / "organization-login").touch(), nothing)
    assert said == ["bypassPermissions", "auto"], said
    usual(starts)
    assert "synthetic-access" not in log and "synthetic-refresh" not in log
    print("PASS an organization's remote settings count for a computer's and a plan's sign-in", flush=True)


def computer():
    """This machine's own managed folder: no servers from the runner, and one line that says so."""
    from real_os import hosted
    hosted()
    sudo = ["sudo", "-n"]

    def write(name, content):
        cleanup.callback(subprocess.run, [*sudo, "rm", "-f", str(MANAGED / name)], check=True)
        subprocess.run([*sudo, "tee", str(MANAGED / name)], input=json.dumps(content), text=True, check=True,
                       stdout=subprocess.DEVNULL)

    with ExitStack() as cleanup:
        for folder in (MANAGED, MANAGED / "managed-settings.d"):
            subprocess.run([*sudo, "mkdir", "-m", "755", str(folder)], check=True)
            cleanup.callback(subprocess.run, [*sudo, "rmdir", str(folder)], check=True)
        write("managed-mcp.json", {"mcpServers": {}})
        said, starts, log = turns(TOKEN, nothing, lambda root: write("managed-settings.json", NO_BYPASS),
                                  lambda root: write("managed-settings.d/50-acme.json", NO_AUTO))
        assert said == ["bypassPermissions", "auto", "default"], said
        for row in starts:
            assert not {"--strict-mcp-config", "--mcp-config"} & set(row["flags"]), row
        assert "managed-mcp.json decides the MCP servers; the turn runs without its own (tico)" in log, log[-2000:]
    print("PASS a managed computer's servers and modes are respected", flush=True)


if __name__ == "__main__":
    project()
    organization()
    if "--computer" in sys.argv[2:]:
        computer()
