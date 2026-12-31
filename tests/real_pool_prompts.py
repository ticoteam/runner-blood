#!/usr/bin/python3 -B
"""A synthetic hub and local provider programs exercise the live pool-prompt worker."""
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys

sys.dont_write_bytecode = True


def options(model, effort):
    return [dict(id="model", type="select", currentValue=model,
                 options=[dict(value="gemini-default"), dict(value="gemini-4-neon")]),
            dict(id="thinking_level", type="select", category="thought_level", currentValue=effort,
                 options=[dict(value="high"), dict(value="low")])]


def agy(home):
    assert sys.argv[1:] == ["acp", "--gemini-dir", str(home), "--app-data-dir", "antigravity-cli"]
    for name in ("AGY_CLI_FORCE_FILE_TOKEN_STORAGE", "AGY_ACP_FORCE_FILE_STORAGE"):
        assert os.environ[name] == "1"
    assert os.environ["SSH_CONNECTION"] and os.environ["AGY_CLI_DISABLE_AUTO_UPDATE"] == "true"
    assert not {"HUB_TOKEN", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"} & os.environ.keys()
    app = home / "antigravity-cli"
    settings = app / "settings.json"
    assert settings.is_file() and not settings.is_symlink() and settings.stat().st_mode & 0o777 == 0o600
    policy = json.loads(settings.read_text())
    assert policy["agentMode"] == "plan"
    assert set(policy["permissions"]["deny"]) == {f"{name}(*)" for name in
        ("read_file", "write_file", "command", "read_url", "execute_url", "mcp")}
    token = app / "antigravity-oauth-token"
    if not token.exists():
        token = app / "antigravity-oauth-token-unified"
        assert (app / "antigravity-oauth-token-unified-session").exists()
    case = json.loads(token.read_text())["token"]["access_token"].removeprefix("prompt-fixture-")

    def send(**fields):
        print(json.dumps(dict(jsonrpc="2.0", **fields)), flush=True)

    def update(kind, text, message="answer"):
        send(method="session/update", params=dict(sessionId="s", update=dict(
            sessionUpdate=kind, content=dict(type="text", text=text), messageId=message)))

    model, effort = "gemini-default", "high"
    print("Synthetic ACP startup", flush=True)
    for line in sys.stdin:
        row = json.loads(line)
        method, args = row.get("method"), row.get("params")
        result = {}
        if method == "initialize":
            assert not args["clientCapabilities"]["terminal"]
            result = dict(agentInfo=dict(version="1.6.1"))
        elif method == "authenticate":
            assert args == dict(methodId="oauth-personal")
        elif method == "session/new":
            assert args == dict(cwd=str(Path.cwd()), mcpServers=[])
            result = dict(sessionId="s", configOptions=options(model, effort))
        elif method == "session/set_config_option":
            if args["configId"] == "model":
                model = args["value"]
            else:
                assert args["configId"] == "thinking_level"
                effort = args["value"]
            result = dict(configOptions=options(model, effort))
        elif method == "session/prompt":
            assert model == "gemini-4-neon" and effort == "low"
            assert case in args["prompt"][0]["text"] and args["sessionId"] == "s"
            if case == "permission":
                send(id=91, method="session/request_permission", params=dict(sessionId="s"))
            if case == "tool":
                update("tool_call", "refused")
            if case == "log":
                (app / "conversations").mkdir()
                with sqlite3.connect(app / "conversations/s.db") as db:
                    db.execute("CREATE TABLE steps(idx INTEGER PRIMARY KEY, step_type INTEGER, step_payload BLOB)")
                    db.execute("INSERT INTO steps VALUES(1,17,'error')")
            update("agent_message_chunk", "discarded", "earlier")
            update("agent_message_chunk", json.dumps(dict(ask=case)))
            if case == "quota":
                update("agent_message_chunk", "⚠ Quota limit reached")
            result = dict(stopReason="end_turn")
        else:
            return
        send(id=row["id"], result=result)
        if method == "session/prompt":
            return


def codex(home):
    assert not (home / "auth.json").exists()
    assert "OPENAI_API_KEY" not in os.environ
    assert "features.shell_tool=false" in sys.argv and "web_search=\"disabled\"" in sys.argv
    for line in sys.stdin:
        row = json.loads(line)
        if "id" not in row:
            continue
        method, args = row["method"], row["params"]
        reply = {}
        if method == "account/login/start":
            assert args["accessToken"] == "prompt-fixture-codex"
            reply = dict(type="chatgptAuthTokens")
        elif method == "thread/start":
            assert args["ephemeral"] and args["sandbox"] == "read-only"
            assert not args["config"]["features.shell_tool"]
            reply = dict(thread=dict(id="thread"), model=args["model"], modelProvider="openai",
                         sandbox=dict(type="readOnly", networkAccess=False), approvalPolicy="untrusted",
                         approvalsReviewer="user")
        elif method == "turn/start":
            assert args["effort"] == "low" and not args["sandboxPolicy"]["networkAccess"]
            reply = dict(turn=dict(id="turn"))
        print(json.dumps(dict(jsonrpc="2.0", id=row["id"], result=reply)), flush=True)
        if method == "turn/start":
            item = dict(type="agentMessage", text=json.dumps(dict(ask="codex")), phase="final_answer")
            print(json.dumps(dict(method="item/completed", params=dict(item=item))), flush=True)
            print(json.dumps(dict(method="turn/completed", params=dict(threadId="thread",
                                  turn=dict(id="turn", status="completed")))), flush=True)
            return


def claude(home):
    source = json.loads(sys.stdin.read())
    credentials = home / ".credentials.json"
    if source == dict(task="claude-login"):
        root = Path(sys.argv[0]).resolve().parent.parent
        assert home.is_absolute() and root in credentials.resolve().parents
        assert "CLAUDE_CODE_OAUTH_TOKEN" not in os.environ
        assert "ANTHROPIC_BASE_URL" not in os.environ
        assert json.loads(credentials.read_text()) == dict(claudeAiOauth=dict(accessToken="prompt-fixture-claude-login"))
        (root / "prompt-login-home").write_text(str(home))
    else:
        assert source == dict(task="claude")
        assert not credentials.exists()
        assert os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") == "prompt-fixture-claude"
    assert "ANTHROPIC_API_KEY" not in os.environ
    assert sys.argv[sys.argv.index("--tools") + 1] == ""
    print(json.dumps(dict(type="result", subtype="success", result=json.dumps(dict(ask=source["task"])))))


commands = {"agy": ("GEMINI_HOME", agy), "codex": ("CODEX_HOME", codex), "claude": ("CLAUDE_CONFIG_DIR", claude)}
name = Path(sys.argv[0]).name
if name in commands:
    variable, command = commands[name]
    folder = Path(os.environ.get(variable, ""))
    # Rust gives file-based Claude logins a separate subscription config directory.
    if folder.parent.parent.name == "pool-prompts" or (name == "claude" and Path.home().parent.parent.name == "pool-prompts"):
        command(folder)
    else:
        plain = Path(sys.argv[0]).resolve().parent.parent / "plain/bin" / name
        os.execv(plain, [str(plain), *sys.argv[1:]])
    raise SystemExit


from full_real_scheduler import base, fixture  # noqa: E402


def run(legacy):
    with fixture() as hub:
        for program in commands:
            exe = hub.root / "bin" / program
            shutil.copy(__file__, exe)
            exe.chmod(0o700)
        cases = ["claude", "claude-login", "codex", "legacy", "unified", "tool", "permission", "log", "quota", "missing"] if not legacy else ["legacy"]
        queue, answers = list(cases), {}
        original = hub.answer
        route = "runner-inbox-rewrites" if legacy else "runner-pool-prompts"

        def answer(path, body, token, key):
            if legacy and path == "runner-pool-prompts/claim":
                return 404, {}
            if path == route + "/claim":
                assert token == base.RUNNER_TOKEN
                if not queue:
                    return 200, {}
                name = queue.pop(0)
                login = dict(token=dict(access_token="prompt-fixture-" + name), unified=name == "unified")
                plan = dict(id="fixture-1", runtime="antigravity", kind="antigravity_login", billing="subscription",
                            name="Fixture", revision=1, file="antigravity-cli/antigravity-oauth-token", value=json.dumps(login))
                model = "gemini-missing" if name == "missing" else "gemini-4-neon"
                if name == "codex":
                    model = "gpt-demo"
                    login = dict(auth_mode="chatgptAuthTokens", tokens=dict(access_token="prompt-fixture-codex", account_id="demo"))
                    plan.update(runtime=name, kind="codex_login", file="auth.json", value=json.dumps(login))
                elif name == "claude":
                    model = "claude-haiku-5-5"
                    del plan["file"]
                    plan.update(runtime=name, kind="claude_token", env="CLAUDE_CODE_OAUTH_TOKEN", value="prompt-fixture-claude")
                elif name == "claude-login":
                    model = "claude-haiku-5-5"
                    login = dict(claudeAiOauth=dict(accessToken="prompt-fixture-claude-login"))
                    plan.update(runtime="claude", kind="claude_login", file=".credentials.json",
                                home_env="CLAUDE_CONFIG_DIR", value=json.dumps(login))
                return 200, dict(job=dict(id=name, model=model, subscription=plan, system="Return JSON",
                                          source=json.dumps(dict(task=name))))
            if path == route + "/complete":
                assert token == base.RUNNER_TOKEN and body["id"] not in answers and "result" in body
                answers[body["id"]] = body["result"]
                return 200, {}
            status, reply = original(path, body, token, key)
            if path == "runner-claude-logins":
                reply["inbox_rewrites" if legacy else "pool_prompts"] = True
            return status, reply

        hub.answer = answer
        log = base.runs(hub, lambda: len(answers) == len(cases), seconds=65)
        assert "pool_prompt_v1" in hub.offered and list(answers) == cases
        for case in cases:
            expected = json.dumps(dict(ask=case)) if case in {"claude", "claude-login", "codex", "legacy", "unified"} else None
            assert answers[case] == expected, (case, answers[case])
        if not legacy:
            assert not Path((hub.root / "prompt-login-home").read_text()).exists()
        assert not (hub.state / "pool-prompts").exists()
        base.absent(hub, log, "prompt-fixture-")


if __name__ == "__main__":
    run(False)
    run(True)
    print("ACP pool prompts use isolated homes, enforce model selection and refuse tools, quota and logged failures")
