#!/usr/bin/python3 -B
"""Real-mode provider launches, plan jobs, sign-ins and credential imports.

Every provider here is a copy of this file on a private PATH. The hub, homes,
plans and tokens are synthetic. No installed provider or vendor host is used."""
import hashlib
import json
import os
from pathlib import Path
import sys
import termios
import time
import tty

sys.dont_write_bytecode = True
VERSIONS = {"claude": "2.1.200 (Claude Code)", "codex": "codex-cli 0.154.0", "pi": "0.80.1", "agy": "1.5.22"}
NAME = Path(sys.argv[0]).name
HOME = Path(sys.argv[0]).resolve().parent.parent
CLAUDE_TOKEN = "sk-ant-oat01-" + "A1b2_" * 20
PASTED = "pasted-code#state"


def signed_token(name):
    """A plan's access token has three parts, as a real one does."""
    return "eyJ" + ".".join(name + "x" * 30 for _ in range(3))


def send(**fields):
    print(json.dumps(fields), flush=True)


def journal(**fields):
    """Written beside the fake commands. It holds synthetic values only."""
    path = HOME / "journal"
    row = dict(command=NAME, argv=sys.argv[1:], cwd=os.getcwd(), env=dict(os.environ), **fields)
    with path.open("a") as log:
        log.write(json.dumps(row) + "\n")


def remember(resumes, transcript):
    """Whether the command found the conversation it was asked to go on with, before it saves its own."""
    with (HOME / "memory").open("a") as log:
        log.write(json.dumps(dict(command=NAME, resumes=resumes, found=transcript.exists())) + "\n")
    transcript.parent.mkdir(parents=True, exist_ok=True)
    if not resumes:
        transcript.touch()


def marker():
    """The attempt token as Tico's own tools read it: through its lease file."""
    name = os.environ["HUB_TOKEN"]
    assert name.startswith("tico-file:")
    with open(name[10:], "rb") as lease:
        return os.pread(lease.fileno(), 4096, 0).decode()


def tico_server(row, literal):
    """Tico's own tools are offered with the lease named and never its token."""
    env = row["env"]
    if isinstance(env, list):
        env = {item["name"]: item["value"] for item in env}
    lease = os.environ["HUB_TOKEN"] if literal else "${HUB_TOKEN}"
    assert row["args"] == ["fixture-tools", lease] and env["HUB_TOKEN"] == lease, row
    assert os.access(row["command"], os.X_OK), row
    assert env["HUB_BOT"] == (os.environ["HUB_BOT"] if literal else "${HUB_BOT}"), row
    assert marker() not in json.dumps(row)


def paste_code(link):
    """Show a link on a real terminal and wait for the code and then Enter."""
    assert sys.stdin.isatty() and sys.stdout.isatty()
    before = termios.tcgetattr(0)
    tty.setraw(0)
    print(f"Open this link to sign in:\r\n\r\n{link}\r\n\r\nPaste code here: ", end="", flush=True)
    assert os.read(0, 4096).decode() == PASTED
    assert os.read(0, 4096) == b"\r", "Enter must follow the code and not come with it"
    termios.tcsetattr(0, termios.TCSANOW, before)


def signed_in(name):
    """Whether this computer's own command is signed in. The files a person has stay as they are."""
    return HOME / f"{name}-signed-in"


def pi():
    journal(marker=marker())
    servers = json.loads((Path(os.environ["PI_CODING_AGENT_DIR"]) / "mcp.json").read_text())["mcpServers"]
    tico_server(servers["tico"], False)
    for line in sys.stdin:
        frame = json.loads(line)
        action = frame["type"]
        if action == "abort":
            send(type="agent_settled", aborted=True)
            return
        send(type="response", id=frame["id"], success=True, command=action)
        if action != "prompt":
            continue
        # A command that repeats its own key must not publish it.
        text = "pi said " + os.environ.get("OPENROUTER_API_KEY", "nothing")
        send(type="message_update", assistantMessageEvent={"type": "text_delta", "delta": text})
        send(type="message_end", message={"role": "assistant", "content": [{"type": "text", "text": text}],
                                          "usage": {"input": 10, "output": 4, "totalTokens": 14}})
        send(type="agent_settled")


def claude_status():
    """The status command renews an expired sign-in and saves it."""
    home = Path(os.environ["CLAUDE_CONFIG_DIR"])
    path = home / ".credentials.json"
    login = json.loads(path.read_text())
    oauth = login["claudeAiOauth"]
    assert oauth["expiresAt"] == 1000 and path.stat().st_mode & 0o077 == 0
    journal()
    if oauth["refreshToken"] == "claude-revoked":
        path.unlink()
        send(loggedIn=False)
        raise SystemExit(1)
    oauth.update(accessToken="claude-access-2", refreshToken="claude-refresh-2", expiresAt=9999)
    path.write_text(json.dumps(login))
    send(loggedIn=True)


def claude_sign_in():
    home, private = Path(os.environ["HOME"]), os.environ["HOME"] != str(HOME)
    journal(private=private)
    if sys.argv[1] == "setup-token":
        paste_code("https://claude.example.invalid/oauth?kind=token")
        print(f"\x1b[32mYour token (valid for 1 year):\x1b[0m\r\n\r\n{CLAUDE_TOKEN}\r\n\r\nStore it safely.")
        return
    assert sys.argv[1:] == ["auth", "login", "--claudeai"]
    paste_code("https://claude.example.invalid/oauth?kind=login")
    if not private:
        signed_in("claude").touch()
        return
    (home / ".claude/.credentials.json").write_text(json.dumps(dict(
        claudeAiOauth=dict(accessToken="full-access", refreshToken="full-refresh", expiresAt=9))))
    (home / ".claude.json").write_text(json.dumps(dict(oauthAccount=dict(emailAddress="full@example.invalid"))))


def claude():
    if sys.argv[1:3] == ["auth", "status"]:
        if "CLAUDE_CONFIG_DIR" in os.environ:
            return claude_status()
        send(loggedIn=signed_in("claude").exists())
        raise SystemExit(0 if signed_in("claude").exists() else 1)
    if sys.argv[1:3] == ["auth", "logout"]:
        return signed_in("claude").unlink()
    if sys.argv[1] in ("auth", "setup-token"):
        return claude_sign_in()
    flags = sys.argv[1:]
    resumes = "--resume" in flags
    session = flags[flags.index("--resume" if resumes else "--session-id") + 1]
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or HOME / ".claude")
    transcript = config / "projects/work" / f"{session}.jsonl"
    journal(marker=marker())
    remember(resumes, transcript)
    tico_server(json.loads(flags[flags.index("--mcp-config") + 1])["mcpServers"]["tico"], False)
    if resumes and not transcript.exists():
        send(type="result", subtype="error_during_execution", is_error=True, num_turns=0,
             errors=[f"No conversation found with session ID: {session}"])
        raise SystemExit(1)
    if "CLAUDE_CONFIG_DIR" in os.environ and not (config / "elsewhere").is_symlink():
        # A command may link to anything. Removing its home must not follow that.
        (config / "elsewhere").symlink_to(HOME / "bin")
    for line in sys.stdin:
        frame = json.loads(line)
        if frame["type"] == "control_request":
            send(type="control_response",
                 response=dict(subtype="success", request_id=frame["request_id"], response={}))
            continue
        if frame["type"] != "user":
            continue
        text = "claude said hello"
        send(type="system", subtype="init", session_id=session)
        send(type="user", uuid=frame.get("uuid"), message=frame["message"], isReplay=True, session_id=session)
        send(type="assistant", message=dict(id="m", model="claude-opus-5-6", content=[dict(type="text", text=text)]))
        send(type="result", subtype="success", stop_reason="end_turn", result=text,
             usage=dict(input_tokens=2, output_tokens=1))


def codex_login():
    home = Path(os.environ["CODEX_HOME"])
    assert (home / "config.toml").read_text() == 'cli_auth_credentials_store = "file"\n'
    journal(login=True)
    print("Open this link\n  \x1b[94mhttps://auth.example.invalid/device\x1b[0m")
    print("Enter this code\n  \x1b[94mAB12-CDE34\x1b[0m", flush=True)
    allowed = HOME / "approved"
    deadline = time.monotonic() + 30
    while not allowed.exists():
        assert time.monotonic() < deadline
        time.sleep(.02)
    (home / "auth.json").write_text(json.dumps(dict(tokens=dict(
        access_token="connected-access", refresh_token="connected-refresh", account_id="acct"))))


def codex_status():
    """The real command answers on its error stream."""
    private = "CODEX_HOME" in os.environ
    home = Path(os.environ["CODEX_HOME"]) if private else Path(os.environ["HOME"]) / ".codex"
    works = "connected-refresh" in (home / "auth.json").read_text()
    if not private and (HOME / "switch-refused").exists():
        works = False
    print("Logged in using ChatGPT" if works else "Not logged in", file=sys.stderr)
    raise SystemExit(0 if works else 1)


def codex_answer(thread, text):
    item = dict(type="agentMessage", phase="final_answer", id="answer", text=text)
    send(method="item/completed", params=dict(threadId=thread, turnId="turn-real", item=item))
    send(method="turn/completed", params=dict(threadId=thread, turn=dict(id="turn-real", status="completed")))


def codex():
    if sys.argv[1:] == ["login", "status"]:
        return codex_status()
    if sys.argv[1] == "login":
        return codex_login()
    assert sys.argv[1] == "app-server", sys.argv
    if sys.argv[2:3] == ["generate-json-schema"]:
        assert sys.argv[3:5] == ["--experimental", "--out"], sys.argv
        parts = Path(sys.argv[5]) / "v2"
        parts.mkdir(exist_ok=True)
        for name in ("ThreadGoalSetParams", "ReviewStartParams"):
            (parts / f"{name}.json").write_text("{}")
        return
    methods, thread, access = [], "th-real", ""
    home = Path(os.environ["CODEX_HOME"])
    for line in sys.stdin:
        frame = json.loads(line)
        method, params = frame.get("method"), frame.get("params", {})
        methods.append(method)
        if frame.get("id") == "renew-1":
            # The refused request is sent again with what came. The turn never ended.
            journal(renewed=frame.get("result"))
            codex_answer(thread, "codex went on with " + frame["result"]["accessToken"])
            continue
        if "id" not in frame or method is None:
            continue
        result = {}
        if method == "account/login/start":
            assert params["type"] == "chatgptAuthTokens"
            journal(login=params, marker=marker() if "HUB_TOKEN" in os.environ else "")
            access = params["accessToken"]
            result = dict(type="chatgptAuthTokens")
        elif method == "account/read":
            assert params == {"refreshToken": True}
            saved = json.loads((home / "auth.json").read_text())
            saved["tokens"].update(access_token="codex-access-2", refresh_token="codex-refresh-2")
            (home / "auth.json").write_text(json.dumps(saved))
            result = dict(account=dict(type="chatgpt"))
        elif method == "account/rateLimits/read":
            assert methods[:3] == ["initialize", "initialized", "account/login/start"], methods
            reset = int(time.time()) + 3600
            result = dict(rateLimits=dict(
                primary=dict(usedPercent=12, windowDurationMins=300, resetsAt=reset),
                secondary=dict(usedPercent=34, windowDurationMins=10080, resetsAt=reset)))
        elif method == "model/list":
            page = params.get("cursor")
            result = dict(data=[dict(id="model-two" if page else "model-one", displayName="Model")])
            if not page:
                result["nextCursor"] = "more"
        elif method in ("thread/start", "thread/resume"):
            tico_server(params["config"]["mcp_servers"]["tico"], True)
            remember(method == "thread/resume", home / "sessions" / f"{thread}.jsonl")
            result = dict(thread=dict(id=thread))
        elif method == "turn/start":
            result = dict(turn=dict(id="turn-real"))
        send(id=frame["id"], result=result)
        if method == "turn/start":
            send(method="turn/started", params=dict(threadId=thread, turn=dict(id="turn-real")))
            if access == signed_token("stale"):
                send(jsonrpc="2.0", id="renew-1", method="account/chatgptAuthTokens/refresh",
                     params=dict(reason="unauthorized"))
            else:
                codex_answer(thread, "codex said hello")


def agy_sign_in():
    home = Path(os.environ["HOME"])
    private = home != HOME
    journal(private=private)
    paste_code("https://accounts.example.invalid/o/oauth2?client=agy")
    if not private:
        signed_in("agy").touch()
        return
    folder = home / ".gemini/antigravity-cli"
    folder.mkdir(parents=True)
    (folder / "antigravity-oauth-token-unified").write_text(
        json.dumps(dict(access_token="google-access", refresh_token="google-refresh")))
    (folder / "antigravity-oauth-token-unified-session").touch()


def agy():
    if sys.argv[1] == "login":
        assert sys.argv[1:] == ["login", "--no-browser"]
        return agy_sign_in()
    if sys.argv[1] == "models":
        if not signed_in("agy").exists():
            print("Please sign in first", file=sys.stderr)
            raise SystemExit(1)
        return print("gemini-4-neon")
    if "usage" in sys.argv:
        login = Path(os.environ["HOME"]) / ".gemini/antigravity-cli/antigravity-oauth-token"
        if login.with_name(login.name + "-unified-session").exists():
            login = login.with_name(login.name + "-unified")
        reset = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600))
        journal(login=login.read_text(), private=login.stat().st_mode & 0o077 == 0)
        bucket = dict(id="gemini-weekly", window="weekly", remaining_fraction=.25, reset_time=reset, disabled=False)
        group = dict(name="Gemini Models", buckets=[bucket])
        send(status="SUCCESS", command=dict(name="usage", data=dict(groups=[group])))
        return
    turn = "HUB_TOKEN" in os.environ
    journal(marker=marker() if turn else "")
    thread = "00000000-0000-4000-8000-000000000001"
    for line in sys.stdin:
        row = json.loads(line)
        if "id" not in row or "method" not in row:
            continue
        method, result = row["method"], {}
        if method == "initialize":
            result = dict(agentInfo=dict(version="1.5.22"),
                          agentCapabilities=dict(sessionCapabilities=dict(resume={}), auth=dict(logout={})))
        elif method == "authenticate":
            folder = Path(sys.argv[sys.argv.index("--gemini-dir") + 1]) / "antigravity-cli"
            if not turn:
                assert "google-refresh" in (folder / "antigravity-oauth-token-unified").read_text()
            elif (HOME / "inspect-agy").exists():
                auth = row["params"]["methodId"]
                plan = ""
                if folder.parent != HOME / ".gemini":
                    assert folder.parent == Path(os.environ["GEMINI_HOME"])
                    assert (folder.parent / "GEMINI.md").read_text() == "synthetic rules"
                    assert not (folder / "settings.json").exists()
                    assert (folder / "conversation_summaries.db").is_symlink()
                    token = folder / "antigravity-oauth-token"
                    unified = token.with_name(token.name + "-unified-session").exists()
                    if unified:
                        assert not token.exists()
                        token = token.with_name(token.name + "-unified")
                    login = json.loads(token.read_text())
                    assert login["unified"] == unified and token.stat().st_mode & 0o077 == 0
                    plan = login["label"]
                with (HOME / "agy-auth").open("a") as out:
                    out.write(json.dumps(dict(auth=auth, plan=plan, home=str(folder.parent))) + "\n")
                if marker().startswith("browser-"):
                    print("Open the following link to authenticate the ACP server: https://invalid.test/private-link", flush=True)
                    continue
                if marker().startswith("unsupported-"):
                    send(jsonrpc="2.0", id=row["id"], error=dict(code=-32603, message="Unsupported method"))
                    continue
        elif method == "logout":
            assert not turn
            signed_in("agy").unlink()
        elif method in ("session/new", "session/resume"):
            servers = row["params"]["mcpServers"]
            if turn:
                folder = Path(sys.argv[sys.argv.index("--gemini-dir") + 1]) / "antigravity-cli/conversations"
                remember(method == "session/resume", folder / f"{thread}.db")
                server, = servers
                assert server["name"] == "tico"
                tico_server(server, True)
            else:
                assert servers == []
            result = dict(sessionId=thread, configOptions=[
                dict(id="model", currentValue="gemini-4-neon", options=[dict(value="gemini-4-neon")]),
                dict(id="thinking_level", category="thought_level", currentValue="high")])
        elif method == "session/prompt":
            update = dict(sessionUpdate="agent_message_chunk", messageId="m-1",
                          content=dict(type="text", text="agy said hello"))
            send(jsonrpc="2.0", method="session/update", params=dict(sessionId=thread, update=update))
            result = dict(stopReason="end_turn", usage=dict(inputTokens=8, outputTokens=2))
        send(jsonrpc="2.0", id=row["id"], result=result)


def op():
    assert sys.argv[1:3] == ["read", "--no-newline"] and os.environ["OP_SERVICE_ACCOUNT_TOKEN"] == "vault-key"
    sys.stdout.write("resolved-" + sys.argv[3].rsplit("/", 1)[1])


if NAME in VERSIONS or NAME == "op":
    if sys.argv[1:] == ["--version"]:
        old = Path(sys.argv[0]).resolve().parent.parent / f"old-{NAME}"
        print(old.read_text() if old.exists() else VERSIONS[NAME])
    else:
        dict(pi=pi, claude=claude, codex=codex, agy=agy, op=op)[NAME]()
    raise SystemExit

from collections import defaultdict  # noqa: E402
from contextlib import contextmanager  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402

RUNNER = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
RUNNER_TOKEN = "synthetic-runner-token"
OPERATOR = dict(OPENROUTER_API_KEY="operator-router", ANTHROPIC_API_KEY="operator-anthropic",
                OPENAI_API_KEY="operator-openai", HUB_INGEST_TOKEN="operator-ingest", UNRELATED="operator-unrelated")
# What the runner may offer in this fixture, in the order it is sent. The hub
# acts on every name, so one more name here is a promise somebody has to keep.
OFFERED = """task_lanes_v2 session_roots_v1 task_goals_v1 capacity_continue_v1 source_continue_v1
    model_sign_out_v1 model_remove_v1 model_connect_v1 claude_login_v1 turns_at_once_v1 private_lanes_v1 model_subscriptions_v1
    inbox_rewrites_v1 inbox_rewrites_v2 pool_prompt_v1 attempt_credentials_v1 model_subscription_activation_v1 browser_exit_v1 threads_v1 harness_allocation_v1 make_page
    fork_session_v1 fresh_session_v1 plan_switch_resume_v1 voice_sessions_v1 push_hints_v1 voice_session_resume_v1
    voice_inputs_v1 relay_hints_v1 renew_hints_v1 model_exit_v1 antigravity_plan_v1 model_exit_claude_v1 model_exit_codex_v1 burst_preparation_v1 antigravity_acp_v1 compute_jobs_v1
    plan_usage_v1""".split()
if sys.platform == "darwin":
    OFFERED.remove("compute_jobs_v1")  # jobs of the Pool run on Linux only
# Jobs, prompts and accounts are left alone until the registration takes work.
WITH_WORK = {"model_sign_out_v1", "model_remove_v1", "model_connect_v1", "claude_login_v1", "model_subscriptions_v1", "plan_usage_v1",
             "attempt_credentials_v1", "model_subscription_activation_v1", "antigravity_plan_v1", "burst_preparation_v1", "antigravity_acp_v1", "compute_jobs_v1",
             "inbox_rewrites_v1", "inbox_rewrites_v2", "pool_prompt_v1", "push_hints_v1", "model_exit_claude_v1", "model_exit_codex_v1",
             "voice_sessions_v1", "voice_session_resume_v1", "voice_inputs_v1"}
# An older hub answers these with 404. Without push the runner asks on a timer,
# and without the wanted release it leaves out a result's optional fields. Other
# drivers serve them. Any other route this hub does not know is a fault.
# Check health also tries the GitHub App and names what keeps the computer busy.
UNSERVED = re.compile(r"runner-harness-actions|runners/(me/events|desired)\?kind=(mac|linux)|github/token|runners/idle-load")
# The person's own sign-ins. No case may read or change them.
OWN = (".codex/auth.json", ".claude/.credentials.json", ".gemini/antigravity-cli/antigravity-oauth-token")


class API(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        hub = self.server
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        assert self.path.startswith("/api/v2/"), self.path
        token = self.headers.get("Authorization", "").removeprefix("Bearer ")
        path = self.path[8:]
        with hub.guard:
            garbled = path in hub.garbled
            hub.garbled.discard(path)
            status, answer = (200, None) if garbled else hub.answer(
                path, body, token, self.headers.get("Idempotency-Key"))
        data = b"<html>Sign in to this network</html>" if garbled else json.dumps(answer).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    do_POST = do_GET


class Hub(ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), API)
        self.guard = threading.Lock()
        self.errors = []
        self.turns = []        # attempts still to be claimed
        self.grants = {}       # attempt token -> credential-runtime reply
        self.plans = {}        # one runner-claude-logins reply
        self.live = []         # the plans each poll said are in use
        self.newer = []        # sign-ins handed over once a waiting turn asked twice
        self.logins = []
        self.imports = []
        self.lost = set()      # paths whose next report fails once
        self.garbled = set()   # paths a page from another server answers once, in place of the hub
        self.beats = []
        self.events = defaultdict(list)
        self.completions = {}
        self.reports = defaultdict(list)
        self.readers = set()   # tokens that asked for a turn's credentials
        self.replaced = set()  # the person's sign-ins a case may replace
        self.offered = None    # the capabilities of the last heartbeat
        self.strange = set()   # routes this hub does not know

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if not isinstance(error, (ConnectionResetError, BrokenPipeError)):
            self.errors.append(repr(error))

    def offers(self, *names):
        """A hub sends work only to a runner that said it can do it."""
        return self.offered is not None and set(names) <= set(self.offered)

    def claimed(self, body):
        """The next turn for a bot that is free, in the words of the claim."""
        busy, lanes = body["busy_bots"], body.get("busy_lanes")
        if self.offered is None or not self.turns or self.turns[0]["bot"] in busy:
            return None
        if "|".join((self.turns[0]["bot"], self.turns[0].get("lane") or "main")) in (lanes or []):
            return None
        return self.turns.pop(0)

    def answer(self, path, body, token, key):
        if path.startswith("credential-runtime"):
            self.readers.add(token)
            if token not in self.grants:
                return 403, dict(error=dict(code="forbidden", detail="Tico keeps this one"))
            grant = self.grants[token]
            if "subscriptions" in grant and not self.offers("model_subscriptions_v1", "attempt_credentials_v1"):
                grant = {name: value for name, value in grant.items() if name != "subscriptions"}
            return 200, grant
        assert token == RUNNER_TOKEN, path
        if path == "runner-credential-migration":
            return 200, dict(bots=[])
        if path == "runners/assignments":
            return 200, [dict(bot="demo", runner_id="live-1", config=dict(runtime="pi", harness="pi"))]
        if path == "runners/eligible":
            return 200, []
        if path == "runners/me/repositories":
            return 200, dict(repositories=[])
        if path == "config":
            return 200, dict(company_name="Acme", app_name="Tico", assistant_name="Assistant", assistant_bot="assistant")
        if path == "runners/heartbeat":
            self.beats.append(json.dumps(body))
            self.offered = body["capabilities"]
            return 200, dict(turns_at_once=2, subscription_accounts=True, subscription_usage_sources=True,
                             subscription_usage_attempts=True)
        if path == "jobs/claim":
            return 200, dict(attempt=self.claimed(body))
        if path == "runner-claude-logins":
            assert set(body) == {"live"} and all(set(row) == {"subscription", "revision"} for row in body["live"])
            self.live += [body["live"]] if body["live"] else []
            if not self.offers("claude_login_v1", "plan_usage_v1"):
                return 200, {}
            reply, self.plans = self.plans, {}
            if len(self.live) > 1 and self.newer:
                reply = dict(reply, tokens=self.newer)
            return 200, reply
        if path == "runner-logins":
            return 200, dict(logins=self.logins if self.offers("model_connect_v1", "model_sign_out_v1") else [])
        if path in ("runner-model-credentials?runtime=codex", "runner-model-credentials?runtime=claude"):
            return 200, dict(credentials=[])
        if path == "runner-subscription-refreshes":
            return 200, dict(refreshes=[])
        if path == "runner-credential-grants":
            return 200, dict(bots=dict(demo=["OPENROUTER_API_KEY"]))
        if path == "runner-credential-imports":
            return 200, dict(imports=self.imports)
        if path.startswith(("runner-claude-logins/", "runner-logins/", "runner-credential-imports/")):
            return self.report(path, body, key)
        if not path.startswith("attempts/"):
            return self.unknown(path)
        _, attempt_id, action = path.split("/", 2)
        if action == "events":
            self.events[attempt_id] += body["events"]
            return 200, dict(ack_seq=body["events"][-1]["seq"])
        if action == "complete":
            self.completions[attempt_id] = body
            return 200, {}
        if action == "skills":
            return 200, dict(skills=[])
        return (200, {}) if action in ("started", "thread", "inputs", "renew") else self.unknown(path)

    def unknown(self, path):
        if not UNSERVED.fullmatch(path):
            self.strange.add(path)
        return 404, {}

    def report(self, path, body, key):
        if path in self.lost:
            self.lost.remove(path)
            return 503, {}
        self.reports[path].append((key, body))
        group, item = path.split("/")[:2]
        if group == "runner-credential-imports":
            self.imports = [row for row in self.imports if row["id"] != item]
        if body.get("code_taken"):
            for row in self.logins:
                if row["id"] == item:
                    row.pop("code", None)
        ended = path.endswith("/subscription") or body.get("state") in ("failed", "signed_in", "signed_out")
        if group == "runner-logins" and ended:
            self.logins = [row for row in self.logins if row["id"] != item]
        return 200, dict(state="done" if path.endswith("/subscription") else body.get("state", ""))


@contextmanager
def fixture(**registration):
    with tempfile.TemporaryDirectory(prefix="runner-providers-") as scratch:
        root = Path(scratch).resolve()
        (root / "bin").mkdir()
        for name in [*VERSIONS, "op"]:
            shutil.copy(__file__, root / "bin" / name)
            (root / "bin" / name).chmod(0o700)
        secrets = root / "work/secrets"
        secrets.mkdir(parents=True)
        (root / "work/bot-demo").mkdir()
        (root / "work/bot-demo/AGENTS.md").write_text("# Demo\n")
        (secrets / "_shared.env").write_text("OP_SERVICE_ACCOUNT_TOKEN=vault-key\n")
        (secrets / "demo.env").write_text("# synthetic\nPLAIN=plain-value\nVAULT=op://synthetic/item/field\n")
        for path in OWN:
            (root / path).parent.mkdir(parents=True, exist_ok=True)
            (root / path).write_text("operator-login")
        hub = Hub()
        folder = root / "registration"
        folder.mkdir(mode=0o700)
        hub.config = folder / "runner.json"
        hub.config.write_text(json.dumps({
            "runner_id": "live-1", "token": RUNNER_TOKEN, "url": f"http://127.0.0.1:{hub.server_port}",
            "projects_dir": str(root / "work"), "claim_work": True,
            # The computer running this may have a browser of its own.
            "browser": False, **registration}))
        hub.config.chmod(0o600)
        hub.root, hub.state = root, folder / "state-live-1"
        thread = threading.Thread(target=hub.serve_forever, kwargs={"poll_interval": .05})
        thread.start()
        try:
            yield hub
            assert not hub.errors, hub.errors
            assert not hub.strange, sorted(hub.strange)
            working = json.loads(hub.config.read_text())["claim_work"]
            assert hub.offered == [name for name in OFFERED if working or name not in WITH_WORK], hub.offered
            for path in OWN:
                assert path in hub.replaced or (root / path).read_text() == "operator-login", path
        finally:
            hub.shutdown()
            thread.join()
            hub.server_close()


def runs(hub, done, seconds=45):
    """Run until the hub has what a case waits for, then stop in the normal way.

    The fixture checks what the runner offered, so the first report must be in
    too. Work that needs no turn can end before it.
    """
    env = dict(HOME=str(hub.root), PATH=f"{hub.root}/bin:/usr/bin:/bin", USER="tester", LOGNAME="tester",
               LANG="C.UTF-8", **OPERATOR)
    output = hub.root / "run.log"
    with output.open("w") as log:
        process = subprocess.Popen([RUNNER, "--config", hub.config, "run"], cwd=hub.root, env=env,
                                   stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + seconds
            while hub.offered is None or not done():
                state = (output.read_text()[-2000:], hub.errors, sorted(hub.reports), hub.completions)
                assert process.poll() is None, (process.returncode, state)
                assert time.monotonic() < deadline, state
                time.sleep(.05)
            process.send_signal(signal.SIGTERM)
            assert process.wait(30) == 0, output.read_text()[-2000:]
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
    return output.read_text()


def journal_rows(hub, command):
    path = hub.root / "journal"
    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return [row for row in rows if row["command"] == command]


def absent(hub, log, *secrets):
    """No value is in the log or in any file below the state folder."""
    text = log.encode() + b"\n".join(path.read_bytes() for path in hub.state.rglob("*") if path.is_file())
    for secret in secrets:
        assert secret.encode() not in text, secret


def attempt(name, harness):
    runtime = "claude" if harness == "claude-code" else harness
    return dict(id=name, bot="demo", token=f"{name}-attempt-token", lease_seconds=60, credential_vault=True,
                config=dict(runtime=runtime, harness=harness), message=dict(body="hello", conversation_id=name))


def plan(runtime, value, **more):
    return dict(id=f"plan-{runtime}", runtime=runtime, billing="subscription", revision=2, value=value, **more)


def check_child(hub, row, name):
    env = row["env"]
    assert row["marker"] == f"{name}-attempt-token"
    assert f"{name}-attempt-token" not in json.dumps([env, row["argv"]])
    assert env["HUB_BOT"] == "demo" and env["HUB_API_URL"] == f"http://127.0.0.1:{hub.server_port}"
    assert f"{hub.root}/bin" in env["PATH"].split(":")
    assert not {"TICO_SYNTHETIC", "UNRELATED", "HUB_INGEST_TOKEN"} & env.keys()
    assert not set(OPERATOR.values()) & set(env.values()) and RUNNER_TOKEN not in json.dumps(row)
    assert Path(row["cwd"]) == hub.root / "work/bot-demo", "a turn works in its bot's own folder"


def readiness(hub):
    """The newest report about this computer: each runtime and each bot."""
    report = json.loads(hub.beats[-1])["readiness"]
    signed = {name: (row["installed"], row["authenticated"]) for name, row in report["runtimes"].items()}
    return signed, report["bots"]["demo"], report


def configured_checkout():
    """Only the registration may override a bot's working directory."""
    for relative in (True, False):
        with fixture() as hub:
            checkout = hub.root / "custom checkout"
            (hub.root / "work/bot-demo").rename(checkout)
            config = json.loads(hub.config.read_text())
            config["repos"] = {"demo": checkout.name if relative else str(checkout)}
            hub.config.write_text(json.dumps(config))
            turn = attempt("custom", "pi")
            turn["config"].update(folder="old", repos={"demo": str(hub.root / "unexpected")})
            hub.turns = [turn]
            hub.grants = {turn["token"]: dict(credentials=[
                dict(id=1, name="Router", env="OPENROUTER_API_KEY", value="granted-router")])}
            log = runs(hub, lambda: len(hub.completions) == 1 and hub.beats)
            assert hub.completions["custom"]["outcome"] == "completed", log[-2000:]
            row, = journal_rows(hub, "pi")
            assert Path(row["cwd"]) == checkout, row["cwd"]
            assert readiness(hub)[1]["repository_present"]
            assert not (hub.root / "work/bot-demo").exists()
            assert not (hub.root / "unexpected").exists()
            assert json.loads(hub.config.read_text())["repos"] == config["repos"]


def launches():
    """Installed commands start with their own arguments, homes and grants."""
    with fixture() as hub:
        hub.turns = [attempt("t1", "pi"), attempt("t2", "claude-code"), attempt("t3", "codex")]
        tokens = dict(auth_mode="chatgptAuthTokens", tokens=dict(access_token="lent-access", account_id="acct"))
        hub.grants = {
            "t1-attempt-token": dict(credentials=[
                dict(id=1, name="Router", env="OPENROUTER_API_KEY", value="granted-router"),
                dict(id=2, name="Vault", env="VAULTED", value="op://synthetic/item/word"),
                dict(id=3, name="Loader", env="LD_PRELOAD", value="never"),
                dict(id=4, name="Key file", env="KEY_FILE", kind="file", value="line one\nline two")]),
            "t2-attempt-token": dict(credentials=[], subscriptions=[
                plan("claude", "granted-claude-token", env="CLAUDE_CODE_OAUTH_TOKEN")]),
            "t3-attempt-token": dict(credentials=[], subscriptions=[plan("codex", json.dumps(tokens))])}
        log = runs(hub, lambda: len(hub.completions) == 3)
        assert {row["outcome"] for row in hub.completions.values()} == {"completed"}, (hub.completions, log[-2000:])
        assert hub.readers == set(hub.grants)
        wire = json.dumps([hub.events, hub.completions])

        row, = journal_rows(hub, "pi")
        check_child(hub, row, "t1")
        env = row["env"]
        assert row["argv"][:2] == ["--mode", "rpc"] and "LD_PRELOAD" not in env
        assert env["OPENROUTER_API_KEY"] == "granted-router" and env["VAULTED"] == "resolved-word"
        assert env["KEY_FILE"].startswith(str(hub.state)) and not Path(env["KEY_FILE"]).exists()
        assert "pi said" in wire and "granted-router" not in wire

        row, = journal_rows(hub, "claude")
        check_child(hub, row, "t2")
        assert row["argv"][0] == "-p" and "stream-json" in row["argv"]
        assert row["env"]["CLAUDE_CODE_OAUTH_TOKEN"] == "granted-claude-token"
        assert "ANTHROPIC_API_KEY" not in row["env"] and "claude said hello" in wire

        row, = journal_rows(hub, "codex")
        check_child(hub, row, "t3")
        assert row["login"]["accessToken"] == "lent-access" and row["login"]["chatgptAccountId"] == "acct"
        assert "OPENAI_API_KEY" not in row["env"] and row["env"]["CODEX_HOME"].startswith(str(hub.state))
        assert "codex said hello" in wire

        # The person at this computer is not signed in, and the report says so. A key in the runner's own environment
        # signs Claude in, as with the Rust runner, and the report has only its name. Codex stores its login instead.
        signed, bot, report = readiness(hub)
        assert signed == {name: (True, "ready" if name in ("pi", "claude") else "missing") for name in signed}, signed
        assert report["runtimes"]["claude"]["key"] == dict(name="ANTHROPIC_API_KEY", source="terminal"), report
        assert not any(value in beat for value in OPERATOR.values() for beat in hub.beats)
        assert len(signed) == 4 and report["runtimes"]["claude"]["version"] == VERSIONS["claude"], report
        # What a chat may ask of each, by what is installed here.
        codex, claude = report["runtimes"]["codex"], report["runtimes"]["claude"]
        assert codex["goals"] and [row["name"] for row in codex["commands"]] == ["review"], codex
        assert not claude["goals"] and claude["commands"] == [], claude
        assert bot["ready"] and bot["repository_present"] and bot["problems"] == [], bot
        assert report["worktrees"] and report["worktree_waits"] and report["worktree_recovery"], report
        assert not report["isolated"], report
        absent(hub, log, "granted-router", "resolved-word", "line two", "granted-claude-token", "lent-access",
               "vault-key", "-attempt-token")


def antigravity():
    """An Antigravity turn uses its plan's own home. Its usage read gets a copy."""
    login = json.dumps(dict(access_token="agy-access-token", refresh_token="agy-refresh-token"))
    with fixture() as hub:
        hub.turns = [attempt("t1", "antigravity")]
        hub.grants = {"t1-attempt-token": dict(credentials=[], subscriptions=[plan("antigravity", login)])}
        measured = re.compile(r'"used_percent": 75(\.0)?\b')
        log = runs(hub, lambda: hub.completions and any(measured.search(beat) for beat in hub.beats), 90)
        assert hub.completions["t1"]["outcome"] == "completed", hub.completions
        assert "agy said hello" in json.dumps([hub.events, hub.completions])
        turn, usage = journal_rows(hub, "agy")
        check_child(hub, turn, "t1")
        assert Path(turn["env"]["GEMINI_HOME"]).is_relative_to(hub.state)
        home = Path(usage["env"]["HOME"])
        assert usage["argv"] == ["--log-file", f"{home}/usage.log", "usage", "--json"]
        assert usage["login"] == login and usage["private"] and "HUB_TOKEN" not in usage["env"]
        assert home.parent == hub.state and not home.exists()
        # The plan's sign-in goes with the last command that could use it.
        absent(hub, log, "agy-access-token", "agy-refresh-token")


def leftovers():
    """A killed runner's sign-ins and leases go at the next start. Sessions stay, and a link is not followed."""
    with fixture() as hub:
        runs(hub, lambda: hub.beats)
        def planted(refresh):
            return json.dumps(dict(tokens=dict(access_token="old-access", refresh_token=refresh)))
        homes = hub.state / "subscriptions/plan-codex/demo"
        for home, held in ((homes / "codex", "left-behind"), (homes.with_name("other") / "codex", "older")):
            home.mkdir(parents=True)
            (home / "auth.json").write_text(planted("left-behind"))
            (home / "history").write_text("session")
            (home / ".tico-login").write_text(hashlib.sha256(held.encode()).hexdigest())
        own = hub.root / "own"
        own.mkdir()
        (own / "auth.json").write_text("mine")
        (homes.with_name("linked")).mkdir()
        (homes.with_name("linked") / "codex").symlink_to(own)
        (hub.state / "real-turns/dead").mkdir(parents=True)
        (hub.state / "real-turns/dead/KEY").write_text("granted-key")
        (hub.state / ".turn-aB3xYz").write_text("dead-attempt-token")
        before = len(hub.beats)
        log = runs(hub, lambda: len(hub.beats) > before)
        absent(hub, log, "granted-key", "dead-attempt-token")
        assert not (homes / "codex/auth.json").exists() and (homes / "codex/history").read_text() == "session"
        # The hub never got this one, so it is the only copy that works.
        assert (homes.with_name("other") / "codex/auth.json").read_text() == planted("left-behind")
        assert (own / "auth.json").read_text() == "mine"


def lent_plans():
    """A plan lent to one attempt leaves no sign-in behind, and the next turn still finds its conversation."""
    logins = {
        "claude-code": ("claude_login", dict(claudeAiOauth=dict(accessToken="lent-claude-access", expiresAt=9))),
        "codex": ("codex_login", dict(auth_mode="apikey", OPENAI_API_KEY="lent-codex-key")),
        "antigravity": ("antigravity_login", dict(access_token="lent-agy-access"))}
    for harness, (kind, login) in logins.items():
        with fixture() as hub:
            runtime = "claude" if harness == "claude-code" else harness

            def lend(name):
                row = attempt(name, harness)
                offer = dict(id=f"plan-{runtime}", runtime=runtime, kind=kind, revision=2)
                row.update(attempt_credential_required=True, subscriptions=[dict(offer, source="agent")],
                           attempt_credential=dict(offer, value=json.dumps(login)))
                hub.grants[f"{name}-attempt-token"] = dict(credentials=[])
                hub.turns.append(row)

            def second():
                if "t1" in hub.completions and len(hub.grants) == 1:
                    lend("t2")
                return "t2" in hub.completions

            lend("t1")
            log = runs(hub, second)
            # A restart keeps it too.
            lend("t3")
            log += runs(hub, lambda: "t3" in hub.completions)
            assert {row["outcome"] for row in hub.completions.values()} == {"completed"}, (hub.completions, log[-2000:])
            rows = [json.loads(line) for line in (hub.root / "memory").read_text().splitlines()]
            assert [(row["resumes"], row["found"]) for row in rows] == [
                (False, False), (True, True), (True, True)], (harness, rows)
            assert not list((hub.state / "real-turns").glob("*")), "a lent home must not stay"
            assert (hub.root / "bin/claude").exists(), "removing a home followed a link out of it"
            absent(hub, log, "lent-claude-access", "lent-codex-key", "lent-agy-access")


def refusals():
    """An old or missing command fails in plain words. Refused credentials give the turn back with the reason."""
    with fixture() as hub:
        (hub.root / "old-claude").write_text("2.0.0 (Claude Code)")
        (hub.root / "bin/codex").unlink()
        hub.turns = [attempt("old", "claude-code"), attempt("gone", "codex"), attempt("refused", "pi")]
        hub.grants = {"old-attempt-token": {}, "gone-attempt-token": {}}
        runs(hub, lambda: len(hub.completions) == 3)
        ends = {name: row["outcome"] for name, row in hub.completions.items()}
        assert ends == dict(old="failed", gone="failed", refused="interrupted"), hub.completions
        words = {name: json.dumps([row, hub.events[name]]) for name, row in hub.completions.items()}
        assert "is older than" in words["old"] and "Codex is not installed" in words["gone"], words
        assert "HTTP 403 (Tico keeps this one)" in words["refused"], words
        signed, _, _ = readiness(hub)
        assert signed["claude"] == (True, "failed") and signed["codex"] == (False, "missing"), signed
        assert not (hub.root / "journal").exists()


def unprepared():
    """A bot without its command, its key or its repository is not called ready."""
    with fixture() as hub:
        (hub.root / "bin/pi").unlink()
        (hub.root / "work/bot-demo/AGENTS.md").unlink()
        (hub.root / "claude-signed-in").touch()
        runs(hub, lambda: hub.beats)
        signed, bot, _ = readiness(hub)
        assert signed["pi"] == (False, "missing") and signed["claude"] == (True, "ready"), signed
        assert not bot["ready"] and not bot["repository_present"], bot
        # Tico tries to bring the command. There is no npm here, so the report names the attempt or its end.
        for beat in hub.beats:
            told = json.loads(beat)["readiness"]["bots"]["demo"]
            assert told.pop("problems") in [["Missing bot repository or AGENTS.md", why] for why in
                ("Runtime executable is not on PATH", "pi (multi-provider) is installing")], beat
            assert told == {name: value for name, value in bot.items() if name != "problems"}, "the first report"


def plan_jobs():
    """Leased refreshes survive a lost reply. A quota read signs in for itself."""
    signed = dict(claudeAiOauth=dict(accessToken="claude-access-1", refreshToken="claude-refresh-1", expiresAt=5),
                  oauthAccount=dict(emailAddress="plan@example.invalid"))
    revoked = dict(claudeAiOauth=dict(accessToken="claude-access-9", refreshToken="claude-revoked", expiresAt=5))
    tokens = dict(tokens=dict(access_token="codex-access-1", refresh_token="codex-refresh-1", account_id="acct"))

    def job(name, provider, value):
        return dict(lease=f"lease-{name}", subscription=name, provider=provider, revision=3, value=json.dumps(value))

    with fixture() as hub:
        # Claude usage is never queued here: that read has one fixed vendor URL.
        hub.plans = dict(
            refreshes=[job("one", "claude", signed), job("two", "codex", tokens), job("three", "claude", revoked)],
            usage=[dict(id="usage-1", subscription="two", provider="codex", token="usage-access",
                        account_id="acct", models=True)])
        paths = {name: f"runner-claude-logins/{name}/refreshed" for name in ("one", "two", "three")}
        usage = "runner-claude-logins/two/usage"
        hub.lost = {paths["one"], usage}
        # The runner first asks before its first heartbeat, when the hub cannot
        # know what it takes. It asks again after a minute.
        log = runs(hub, lambda: all(hub.reports.get(path) for path in [*paths.values(), usage]), 120)
        reports = {}
        for name, path in paths.items():
            (_, reports[name]), = hub.reports[path]
        first = reports["one"]
        assert (first["state"], first["lease"], first["revision"]) == ("succeeded", "lease-one", 3)
        value = json.loads(first["value"])
        assert value["claudeAiOauth"]["refreshToken"] == "claude-refresh-2"
        assert value["oauthAccount"]["emailAddress"] == "plan@example.invalid"
        second = json.loads(reports["two"]["value"])["tokens"]
        assert second["refresh_token"] == "codex-refresh-2" and second["account_id"] == "acct"
        assert reports["three"]["state"] == "rejected" and "value" not in reports["three"]
        (_, answer), = hub.reports[usage]
        assert answer["state"] == "succeeded" and answer["five_hour"]["used_percent"] == 12
        assert [row["slug"] for row in answer["codex_models"]] == ["model-one", "model-two"]
        for row in journal_rows(hub, "claude"):
            assert Path(row["env"]["HOME"]).is_relative_to(hub.state) and "ANTHROPIC_API_KEY" not in row["env"]
        absent(hub, log, "claude-refresh", "codex-refresh", "codex-access", "usage-access")


def garbled_logins():
    """A login is kept until the hub has it. A 200 from something else is not the hub's word."""
    signed = dict(claudeAiOauth=dict(accessToken="claude-access-1", refreshToken="claude-refresh-1", expiresAt=5))
    with fixture() as hub:
        renewed, saved = "runner-claude-logins/one/refreshed", "runner-logins/login-1/subscription"
        hub.plans = dict(refreshes=[
            dict(lease="lease-one", subscription="one", provider="claude", revision=3, value=json.dumps(signed))])
        hub.logins = [dict(id="login-1", kind="connect", runtime="codex")]
        hub.garbled = {renewed, saved}
        (hub.root / "approved").touch()

        def settled():
            # A runner stopped before it read the answer keeps its receipt, to send it again.
            return hub.reports.get(renewed) and hub.reports.get(saved) and not list(
                hub.state.glob("claude-logins/one/pending-*"))

        # As in plan_jobs, the plan work comes with the second question.
        log = runs(hub, settled, 120)
        assert not hub.garbled
        (_, answer), = hub.reports[renewed]
        assert answer["state"] == "succeeded"
        assert json.loads(answer["value"])["claudeAiOauth"]["refreshToken"] == "claude-refresh-2"
        (key, body), = hub.reports[saved]
        assert key == "connect:login-1"
        assert json.loads(body["value"])["tokens"]["refresh_token"] == "connected-refresh"
        absent(hub, log, "claude-refresh", "connected-refresh")


def garbled_result():
    """A finished turn is sent again when a 200 did not come from the hub."""
    with fixture() as hub:
        hub.turns = [attempt("t1", "pi")]
        hub.grants = {"t1-attempt-token": dict(credentials=[])}
        hub.garbled = {"attempts/t1/complete"}
        log = runs(hub, lambda: hub.completions)
        assert not hub.garbled and hub.completions["t1"]["outcome"] == "completed", (hub.completions, log[-2000:])
        assert "refused and kept locally" not in log


def sign_ins():
    """A Connect signs in privately, shows its code and hands the login over once."""
    with fixture() as hub:
        hub.logins = [dict(id="login-1", kind="connect", runtime="codex"),
                      dict(id="login-2", kind="switch", runtime="antigravity")]
        report, saved = "runner-logins/login-1/report", "runner-logins/login-1/subscription"
        refused = "runner-logins/login-2/report"
        hub.lost = {saved}

        def waiting():
            return [row for _, row in hub.reports.get(report, []) if row["state"] == "waiting"]

        def finished():
            if waiting():
                (hub.root / "approved").touch()
            return hub.reports.get(saved) and hub.reports.get(refused)

        log = runs(hub, finished)
        assert waiting()[0]["url"] == "https://auth.example.invalid/device" and waiting()[0]["code"] == "AB12-CDE34"
        (key, body), = hub.reports[saved]
        assert key == "connect:login-1"
        assert json.loads(body["value"])["tokens"]["refresh_token"] == "connected-refresh"
        assert "connected-refresh" not in json.dumps(hub.reports[report])
        _, answer = hub.reports[refused][-1]
        assert answer["state"] == "failed" and "sign out, then sign in" in answer["message"]
        row, = journal_rows(hub, "codex")
        home = Path(row["env"]["CODEX_HOME"])
        assert home.is_relative_to(hub.state) and not home.exists()
        absent(hub, log, "connected-refresh", "connected-access")


def renewal():
    """A plan's access token runs out in the middle of a turn and the turn goes on."""
    def login(name):
        return json.dumps(dict(auth_mode="chatgptAuthTokens", tokens=dict(
            access_token=signed_token(name), account_id="acct")))

    with fixture() as hub:
        hub.turns = [attempt("t1", "codex")]
        hub.grants = {"t1-attempt-token": dict(credentials=[], subscriptions=[plan("codex", login("stale"))])}
        hub.newer = [dict(subscription="plan-codex", revision=3, value=login("fresh"))]
        log = runs(hub, lambda: hub.completions)
        assert hub.completions["t1"]["outcome"] == "completed", (hub.completions, log[-2000:])
        first, second = journal_rows(hub, "codex")
        assert first["login"]["accessToken"] == signed_token("stale")
        assert second["renewed"] == dict(
            accessToken=signed_token("fresh"), chatgptAccountId="acct", chatgptPlanType=None)
        assert hub.live[0] == [dict(subscription="plan-codex", revision=2)]
        wire = json.dumps([hub.events, hub.completions])
        assert "codex went on with" in wire and signed_token("fresh") not in wire
        absent(hub, log, signed_token("stale"), signed_token("fresh"))


def in_turn(hub, batches):
    """Hand over one group of sign-ins after another and paste a code wherever a link is shown."""
    pasted = set()

    def done():
        with hub.guard:
            for row in hub.logins:
                sent = [body for _, body in hub.reports[f"runner-logins/{row['id']}/report"]]
                if row["runtime"] == "codex" and any(body.get("code") for body in sent):
                    (hub.root / "approved").touch()
                elif row["id"] not in pasted and any(body.get("url") for body in sent):
                    pasted.add(row["id"])
                    row["code"] = PASTED
            if not hub.logins and batches:
                hub.logins = batches.pop(0)
                return False
            return not hub.logins
    return done


def last(hub, name):
    return hub.reports[f"runner-logins/{name}/report"][-1][1]


def handed_over(hub, name):
    (key, body), = hub.reports[f"runner-logins/{name}/subscription"]
    assert key == f"connect:{name}"
    return body["value"]


def terminals():
    """Claude and Antigravity sign in on a terminal of their own, and a switch replaces a login at once."""
    with fixture() as hub:
        hub.replaced = {".codex/auth.json"}
        log = runs(hub, in_turn(hub, [
            [dict(id="token", kind="connect", runtime="claude-code"),
             dict(id="google", kind="connect", runtime="antigravity"),
             dict(id="switch", kind="switch", runtime="codex")],
            [dict(id="full", kind="connect", runtime="claude-code", subscription_kind="claude_login")]]), 100)
        assert handed_over(hub, "token") == CLAUDE_TOKEN
        assert json.loads(handed_over(hub, "google"))["refresh_token"] == "google-refresh"
        full = json.loads(handed_over(hub, "full"))
        assert full["claudeAiOauth"]["refreshToken"] == "full-refresh"
        assert full["oauthAccount"]["emailAddress"] == "full@example.invalid"
        assert last(hub, "switch")["state"] == "signed_in", hub.reports
        assert "connected-refresh" in (hub.root / ".codex/auth.json").read_text()
        links = {name: [body["url"] for _, body in hub.reports[f"runner-logins/{name}/report"] if body.get("url")]
                 for name in ("token", "google", "full")}
        assert links["token"][0] == "https://claude.example.invalid/oauth?kind=token", links
        assert links["full"][0] == "https://claude.example.invalid/oauth?kind=login", links
        assert links["google"][0] == "https://accounts.example.invalid/o/oauth2?client=agy", links
        token, whole = journal_rows(hub, "claude")
        assert not token["private"] and whole["private"] and "ANTHROPIC_API_KEY" not in token["env"]
        reports = json.dumps([rows for path, rows in hub.reports.items() if path.endswith("/report")])
        for secret in (PASTED, CLAUDE_TOKEN, "google-refresh", "full-refresh", "connected-refresh"):
            assert secret not in reports, secret
        absent(hub, log, PASTED, CLAUDE_TOKEN, "google-refresh", "full-refresh", "connected-refresh")
        assert not list((hub.state / "login-homes").glob("*")), "a private home must not stay"


def own_accounts():
    """This computer's commands sign in and out, and a switch that fails puts the old login back."""
    with fixture() as hub:
        (hub.root / "switch-refused").touch()
        log = runs(hub, in_turn(hub, [
            [dict(id="claude-in", kind="sign_in", runtime="claude-code"),
             dict(id="agy-in", kind="sign_in", runtime="antigravity"),
             dict(id="switch", kind="switch", runtime="codex")],
            [dict(id="claude-out", kind="sign_out", runtime="claude-code"),
             dict(id="agy-out", kind="sign_out", runtime="antigravity")]]), 100)
        states = {name: last(hub, name)["state"] for name in ("claude-in", "agy-in", "claude-out", "agy-out", "switch")}
        assert states == {"claude-in": "signed_in", "agy-in": "signed_in", "claude-out": "signed_out",
                          "agy-out": "signed_out", "switch": "failed"}, hub.reports
        assert "the old one is back" in last(hub, "switch")["message"], hub.reports
        assert not (hub.root / "claude-signed-in").exists() and not (hub.root / "agy-signed-in").exists()
        assert not list((hub.state / "login-kept").glob("*"))
        absent(hub, log, PASTED, "connected-refresh")


def imports():
    """One named variable leaves the secrets file, or a plain reason does."""
    with fixture() as hub:
        hub.imports = [dict(id="i1", bot="demo", env="PLAIN"), dict(id="i2", bot="demo", env="VAULT"),
                       dict(id="i3", bot="demo", env="ABSENT"), dict(id="i4", bot="../demo", env="PLAIN")]
        # The imports can be over before the first heartbeat, which the fixture looks at too.
        log = runs(hub, lambda: not hub.imports and hub.offered is not None)
        said = {path.split("/")[1]: rows[0][1] for path, rows in hub.reports.items()}
        assert said["i1"] == dict(value="plain-value") and said["i2"] == dict(value="resolved-field"), said
        assert "ABSENT is not in that bot's secrets file" in said["i3"]["error"], said
        assert "can read" in said["i4"]["error"], said
        absent(hub, log, "plain-value", "resolved-field", "vault-key")


def quiet():
    """Without permission to take work, nothing is asked for or handed over."""
    with fixture(claim_work=False) as hub:
        hub.imports = [dict(id="i1", bot="demo", env="PLAIN")]
        env = dict(HOME=str(hub.root), PATH=f"{hub.root}/bin:/usr/bin:/bin", TICO_IDLE_EXIT_SECS="2")
        subprocess.run([RUNNER, "--config", hub.config, "run"], cwd=hub.root, env=env, check=True, timeout=40)
        assert not hub.reports and hub.imports and not (hub.root / "journal").exists()


if __name__ == "__main__":
    for case in (launches, configured_checkout, antigravity, leftovers, lent_plans, refusals, unprepared, plan_jobs, garbled_logins,
                 garbled_result, sign_ins, renewal, terminals, own_accounts, imports, quiet):
        case()
        print("PASS", case.__name__, flush=True)
