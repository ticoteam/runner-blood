#!/usr/bin/python3 -B
"""Real-mode provider launches, plan jobs, sign-ins and credential imports.

Every provider here is a copy of this file on a private PATH. The hub, homes,
plans and tokens are synthetic. No installed provider or vendor host is used."""
import json
import os
from pathlib import Path
import sys
import time

sys.dont_write_bytecode = True
VERSIONS = {"claude": "2.1.200 (Claude Code)", "codex": "codex-cli 0.154.0", "pi": "0.80.1", "agy": "1.5.22"}
NAME = Path(sys.argv[0]).name


def send(**fields):
    print(json.dumps(fields), flush=True)


def journal(**fields):
    """Written beside the fake commands. It holds synthetic values only."""
    path = Path(sys.argv[0]).resolve().parent.parent / "journal"
    row = dict(command=NAME, argv=sys.argv[1:], cwd=os.getcwd(), env=dict(os.environ), **fields)
    with path.open("a") as log:
        log.write(json.dumps(row) + "\n")


def marker():
    """The attempt token as Tico's own tools read it: through a descriptor."""
    name = os.environ["HUB_TOKEN"]
    assert name.startswith("tico-file:/dev/fd/")
    with open(name[10:], "rb") as lease:
        return os.pread(lease.fileno(), 4096, 0).decode()


def pi():
    journal(marker=marker())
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


def claude():
    if sys.argv[1:3] == ["auth", "status"]:
        return claude_status()
    journal(marker=marker())
    flags = sys.argv[1:]
    session = flags[flags.index("--session-id") + 1] if "--session-id" in flags else "synthetic-session"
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
    allowed = Path(sys.argv[0]).resolve().parent.parent / "approved"
    deadline = time.monotonic() + 30
    while not allowed.exists():
        assert time.monotonic() < deadline
        time.sleep(.02)
    (home / "auth.json").write_text(json.dumps(dict(tokens=dict(
        access_token="connected-access", refresh_token="connected-refresh", account_id="acct"))))


def codex():
    if sys.argv[1] == "login":
        return codex_login()
    assert sys.argv[1] == "app-server", sys.argv
    methods, thread = [], "th-real"
    home = Path(os.environ["CODEX_HOME"])
    for line in sys.stdin:
        frame = json.loads(line)
        method, params = frame.get("method"), frame.get("params", {})
        methods.append(method)
        if "id" not in frame or method is None:
            continue
        result = {}
        if method == "account/login/start":
            assert params["type"] == "chatgptAuthTokens"
            journal(login=params, marker=marker() if "HUB_TOKEN" in os.environ else "")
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
            result = dict(thread=dict(id=thread))
        elif method == "turn/start":
            result = dict(turn=dict(id="turn-real"))
        send(id=frame["id"], result=result)
        if method == "turn/start":
            send(method="turn/started", params=dict(threadId=thread, turn=dict(id="turn-real")))
            item = dict(type="agentMessage", phase="final_answer", id="answer", text="codex said hello")
            send(method="item/completed", params=dict(threadId=thread, turnId="turn-real", item=item))
            send(method="turn/completed", params=dict(threadId=thread, turn=dict(id="turn-real", status="completed")))


def agy():
    if "usage" in sys.argv:
        login = Path(os.environ["HOME"]) / ".gemini/antigravity-cli/antigravity-oauth-token"
        reset = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600))
        journal(login=login.read_text(), private=login.stat().st_mode & 0o077 == 0)
        bucket = dict(id="gemini-weekly", window="weekly", remaining_fraction=.25, reset_time=reset, disabled=False)
        group = dict(name="Gemini Models", buckets=[bucket])
        send(status="SUCCESS", command=dict(name="usage", data=dict(groups=[group])))
        return
    journal(marker=marker())
    thread = "00000000-0000-4000-8000-000000000001"
    for line in sys.stdin:
        row = json.loads(line)
        if "id" not in row or "method" not in row:
            continue
        method, result = row["method"], {}
        if method == "initialize":
            result = dict(agentInfo=dict(version="1.5.22"),
                          agentCapabilities=dict(sessionCapabilities=dict(resume={})))
        elif method in ("session/new", "session/resume"):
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
        with hub.guard:
            status, answer = hub.answer(self.path[8:], body, token, self.headers.get("Idempotency-Key"))
        data = json.dumps(answer).encode()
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
        self.logins = []
        self.imports = []
        self.lost = set()      # paths whose next report fails once
        self.beats = []
        self.events = defaultdict(list)
        self.completions = {}
        self.reports = defaultdict(list)
        self.readers = set()   # tokens that asked for a turn's credentials

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if not isinstance(error, (ConnectionResetError, BrokenPipeError)):
            self.errors.append(repr(error))

    def answer(self, path, body, token, key):
        if path.startswith("credential-runtime"):
            self.readers.add(token)
            return (200, self.grants[token]) if token in self.grants else (403, {})
        assert token == RUNNER_TOKEN, path
        if path == "runners/assignments":
            return 200, [dict(bot="demo", runner_id="live-1", config=dict(runtime="pi", harness="pi"))]
        if path == "runners/eligible":
            return 200, []
        if path == "runners/heartbeat":
            self.beats.append(json.dumps(body))
            return 200, dict(turns_at_once=2, subscription_accounts=True, subscription_usage_sources=True,
                             subscription_usage_attempts=True)
        if path == "jobs/claim":
            return 200, dict(attempt=self.turns.pop(0) if self.turns else None)
        if path == "runner-claude-logins":
            assert body == dict(live=[])
            reply, self.plans = self.plans, {}
            return 200, reply
        if path == "runner-logins":
            return 200, dict(logins=self.logins)
        if path == "runner-credential-imports":
            return 200, dict(imports=self.imports)
        if path.startswith(("runner-claude-logins/", "runner-logins/", "runner-credential-imports/")):
            return self.report(path, body, key)
        if not path.startswith("attempts/"):
            return 404, {}
        _, attempt_id, action = path.split("/", 2)
        if action == "events":
            self.events[attempt_id] += body["events"]
            return 200, dict(ack_seq=body["events"][-1]["seq"])
        if action == "complete":
            self.completions[attempt_id] = body
            return 200, {}
        return (200, {}) if action in ("started", "inputs", "renew") else (404, {})

    def report(self, path, body, key):
        if path in self.lost:
            self.lost.remove(path)
            return 503, {}
        self.reports[path].append((key, body))
        group, item = path.split("/")[:2]
        if group == "runner-credential-imports":
            self.imports = [row for row in self.imports if row["id"] != item]
        ended = path.endswith("/subscription") or body.get("state") == "failed"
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
            "projects_dir": str(root / "work"), "claim_work": True, **registration}))
        hub.config.chmod(0o600)
        hub.root, hub.state = root, folder / "state-live-1"
        thread = threading.Thread(target=hub.serve_forever, kwargs={"poll_interval": .05})
        thread.start()
        try:
            yield hub
            assert not hub.errors, hub.errors
            for path in OWN:
                assert (root / path).read_text() == "operator-login", path
        finally:
            hub.shutdown()
            thread.join()
            hub.server_close()


def runs(hub, done, seconds=45):
    """Run until the hub has what a case waits for, then stop in the normal way."""
    env = dict(HOME=str(hub.root), PATH=f"{hub.root}/bin:/usr/bin:/bin", USER="tester", LOGNAME="tester",
               LANG="C.UTF-8", **OPERATOR)
    output = hub.root / "run.log"
    with output.open("w") as log:
        process = subprocess.Popen([RUNNER, "--config", hub.config, "run"], cwd=hub.root, env=env,
                                   stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + seconds
            while not done():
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
    assert Path(row["cwd"]) != hub.state, "a provider must not work in the state folder"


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
        assert "agy-access-token" not in log and "agy-refresh-token" not in log


def refusals():
    """An old or missing command, and refused credentials, fail in plain words."""
    with fixture() as hub:
        (hub.root / "old-claude").write_text("2.0.0 (Claude Code)")
        (hub.root / "bin/codex").unlink()
        hub.turns = [attempt("old", "claude-code"), attempt("gone", "codex"), attempt("refused", "pi")]
        hub.grants = {"old-attempt-token": {}, "gone-attempt-token": {}}
        runs(hub, lambda: len(hub.completions) == 3)
        assert {row["outcome"] for row in hub.completions.values()} == {"failed"}, hub.completions
        words = {name: json.dumps(row) for name, row in hub.completions.items()}
        assert "is older than" in words["old"] and "Codex is not installed" in words["gone"], words
        assert "HTTP 403" in words["refused"], words
        for name in ("old", "gone"):
            assert hub.completions[name].get("fallback_reason") == "unavailable", words
        assert not (hub.root / "journal").exists()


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
        log = runs(hub, lambda: all(hub.reports.get(path) for path in [*paths.values(), usage]))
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


def sign_ins():
    """A Connect signs in privately, shows its code and hands the login over once."""
    with fixture() as hub:
        hub.logins = [dict(id="login-1", kind="connect", runtime="codex"),
                      dict(id="login-2", kind="sign_in", runtime="claude-code")]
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
        assert answer["state"] == "failed" and "terminal" in answer["message"]
        row, = journal_rows(hub, "codex")
        home = Path(row["env"]["CODEX_HOME"])
        assert home.is_relative_to(hub.state) and not home.exists()
        absent(hub, log, "connected-refresh", "connected-access")


def imports():
    """One named variable leaves the secrets file, or a plain reason does."""
    with fixture() as hub:
        hub.imports = [dict(id="i1", bot="demo", env="PLAIN"), dict(id="i2", bot="demo", env="VAULT"),
                       dict(id="i3", bot="demo", env="ABSENT"), dict(id="i4", bot="../demo", env="PLAIN")]
        log = runs(hub, lambda: not hub.imports)
        said = {path.split("/")[1]: rows[0][1] for path, rows in hub.reports.items()}
        assert said["i1"] == dict(value="plain-value") and said["i2"] == dict(value="resolved-field"), said
        assert "ABSENT is not in that bot's secrets file" in said["i3"]["error"], said
        assert "can read" in said["i4"]["error"], said
        absent(hub, log, "plain-value", "resolved-field", "vault-key")


def quiet():
    """Without permission to take work, nothing is asked for or handed over."""
    with fixture(claim_work=False, idle_exit_ms=1500) as hub:
        hub.imports = [dict(id="i1", bot="demo", env="PLAIN")]
        env = dict(HOME=str(hub.root), PATH=f"{hub.root}/bin:/usr/bin:/bin")
        subprocess.run([RUNNER, "--config", hub.config, "run"], cwd=hub.root, env=env, check=True, timeout=40)
        assert not hub.reports and hub.imports and not (hub.root / "journal").exists()


if __name__ == "__main__":
    for case in (launches, antigravity, refusals, plan_jobs, sign_ins, imports, quiet):
        case()
        print("PASS", case.__name__, flush=True)
