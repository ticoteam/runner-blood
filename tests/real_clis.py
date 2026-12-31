#!/usr/bin/python3 -B
"""Whole turns through a runner binary with the providers' real commands.

    ci/offline.sh python3 tests/real_clis.py RUNNER --clis FOLDER [--tico SOURCE] HARNESS...

Claude Code, Codex and Pi are the published programs. The vendors are
tests/vendor_loopback.py, the hub is below, and every key, token and home is made
up. It refuses to start on a computer that can reach anything but itself."""
import argparse
import base64
from collections import defaultdict
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback

sys.dont_write_bytecode = True


def journal(what, **fields):
    """Written by the commands a model asked for, beside the folder they are in."""
    with (Path(sys.argv[0]).resolve().parent.parent / "journal").open("a") as log:
        log.write(json.dumps(dict(what=what, **fields)) + "\n")


def lease():
    """The attempt token as Tico's own tools read it, through the lease file."""
    name = os.environ.get("HUB_TOKEN", "")
    if not name.startswith("tico-file:"):
        return "HUB_TOKEN is " + (name[:9] or "missing")
    with open(name[10:], "rb") as held:
        return os.pread(held.fileno(), 4096, 0).decode()


def credential(path):
    done = subprocess.run(["git", "credential", "fill"], input=f"protocol=https\nhost=github.com\npath={path}\n\n",
                          capture_output=True, text=True, timeout=30)
    fields = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
    return dict(code=done.returncode, password=fields.get("password", ""), said=done.stderr)


def probe():
    """What a tool finds when a real command runs it inside a turn."""
    if sys.argv[1] == "work":
        journal("work", lease=lease(), env=dict(os.environ), cwd=os.getcwd(), git=credential("acme/one.git"),
                denied=credential("acme/hidden.git"))
        done = subprocess.run(["gh", "pr", "list", "-R", "acme/two"], capture_output=True, text=True, timeout=30)
        journal("gh-exit", code=done.returncode, out=done.stdout, said=done.stderr)
        print("probe finished")
        return
    sleep = [sys.executable, "-c", "import time; time.sleep(600)"]
    near = subprocess.Popen(sleep)
    # Out of reach of a signal to the tool's own process group.
    far = subprocess.Popen(sleep, start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
    journal("hang", pids=[os.getpid(), near.pid, far.pid])
    time.sleep(600)


if Path(sys.argv[0]).name == "gh":
    journal("gh", argv=sys.argv[1:], token=os.environ.get("GH_TOKEN", ""))
    print("gh version 2.108.0" if sys.argv[1:] == ["--version"] else "no pull requests")
    raise SystemExit
if Path(sys.argv[0]).name == "probe":
    probe()
    raise SystemExit

from live_program import eventually, gone  # noqa: E402
from vendor_loopback import Vendors  # noqa: E402

RUNNER_TOKEN = "synthetic-runner-token"
GIT_TOKEN, GH_TOKEN = "fixture-git-token-one", "fixture-git-token-two"
CLAUDE_KEY = "sk-ant-oat01-" + "Synthetic_" * 8 + "AA"
ROUTER_KEY = "sk-or-v1-" + "5a" * 32


def signed(name, ends):
    """An access token shaped like a plan's: three parts, readable, never valid."""
    claims = {"exp": int(ends), "iat": int(time.time()), "email": "plan@example.invalid", "jti": name,
              "https://api.openai.com/auth": dict(chatgpt_account_id="acct-synthetic", chatgpt_plan_type="pro",
                                                  chatgpt_user_id="user-synthetic")}
    parts = [json.dumps(dict(alg="RS256", typ="JWT")), json.dumps(claims), "synthetic-signature-" + name]
    return ".".join(base64.urlsafe_b64encode(part.encode()).decode().rstrip("=") for part in parts)


CODEX_KEY = signed("first", time.time() + 86400)
CODEX_NEXT = signed("second", time.time() + 86400)
OPENAI_KEY = "sk-" + "Synthetic" * 4 + "Qv7xZ"
KEYS = {"claude-code": CLAUDE_KEY, "codex": CODEX_KEY, "pi": ROUTER_KEY}
SECRETS = [CLAUDE_KEY, CODEX_KEY, CODEX_NEXT, OPENAI_KEY, ROUTER_KEY, GIT_TOKEN, GH_TOKEN, RUNNER_TOKEN]
MODELS = {"claude-code": "claude-opus-5-6", "codex": "gpt-6.2-sol", "pi": "deepseek-v4.1-flash"}
COMMANDS = {"claude-code": "claude", "codex": "codex", "pi": "pi"}
SAYS = ["The probe ", "ran and the ", "chart names Fixture Team."]


class Hub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        bench = self.server.bench
        token = self.headers.get("Authorization", "").removeprefix("Bearer ")
        with bench.guard:
            status, answer = bench.answer(self.path.removeprefix("/api/v2/"), body, token)
        data = json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_POST = do_PUT = do_PATCH = do_DELETE = do_GET


class Quiet(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if not isinstance(error, OSError):
            self.bench.errors.append("".join(traceback.format_exception(error))[-1500:])


class Bench:
    """One harness with its own home, hub and runner."""

    def __init__(self, options, harness, vendors, root):
        self.options, self.harness, self.vendors, self.root = options, harness, vendors, root
        self.runtime = "claude" if harness == "claude-code" else harness
        self.guard, self.began = threading.Lock(), time.time()
        self.errors, self.turns, self.grants, self.unknown = [], [], {}, set()
        self.events, self.completions, self.stops, self.tool_calls = defaultdict(list), {}, set(), []
        self.renewed, self.serial, self.process = [], 0, None
        self.beats = []
        self.issued_groups = []
        (root / "bin").mkdir()
        (root / "work/bot-demo").mkdir(parents=True)
        for name in ("probe", "gh"):
            shutil.copy(__file__, root / "bin" / name)
            (root / "bin" / name).chmod(0o755)
        (root / "bin" / COMMANDS[harness]).symlink_to(options.clis / COMMANDS[harness])
        (root / "bin/node").symlink_to(shutil.which("node"))
        # Rust puts its interpreter's directory first on the turn PATH.
        # Keep the fixture gh ahead of the VM's system gh for every role.
        (root / "bin/python3").symlink_to("/usr/bin/python3")
        self.server = Quiet(("127.0.0.1", 0), Hub)
        self.server.bench = self
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .05}, daemon=True).start()
        folder = root / "registration"
        folder.mkdir(mode=0o700)
        self.config, self.state = folder / "runner.json", folder / "state-live-1"
        self.config.write_text(json.dumps(dict(runner_id="live-1", token=RUNNER_TOKEN, url=self.url,
                                               projects_dir=str(root / "work"), claim_work=True)))
        self.config.chmod(0o600)

    # The hub.

    def answer(self, path, body, token):
        if token.endswith("-attempt-token"):
            attempt = token.removesuffix("-attempt-token")
            if path.startswith("credential-runtime"):
                return 200, self.grants[attempt]
            self.tool_calls.append((attempt, path))
            if path == "me":
                return 200, dict(kind="bot", tool_packs=["core"])
            if path.startswith("org?team="):
                return 200, dict(name="Fixture Team", members=[])
            return 404, {}
        assert token == RUNNER_TOKEN, path
        if path == "runner-credential-migration":
            return 200, dict(bots=[])
        if path == "runners/assignments":
            return 200, [dict(bot="demo", runner_id="live-1", config=self.setup())]
        if path == "runners/eligible":
            return 200, []
        if path == "runners/heartbeat":
            self.beats.append(body)
            return 200, dict(turns_at_once=2, subscription_accounts=True, subscription_usage_sources=True,
                             subscription_usage_attempts=True)
        if path == "jobs/claim":
            return 200, dict(attempt=self.turns.pop(0) if self.turns else None)
        if path == "github/token":
            ends = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600))
            groups = [dict(token=GIT_TOKEN, repositories=["Acme/One"], expires_at=ends),
                      dict(token=GH_TOKEN, repositories=["acme/two"], expires_at=ends)]
            self.issued_groups.append(groups)
            return 200, dict(configured=True, token=GIT_TOKEN, expires_at=ends, tokens=groups)
        if path == "runner-claude-logins":
            return 200, dict(tokens=self.renewed) if self.renewed and body.get("live") else {}
        parts = path.split("?")[0].split("/")
        if parts[0] == "attempts" and len(parts) == 3:
            attempt, action = parts[1:]
            if action == "events":
                self.events[attempt] += body["events"]
                return 200, dict(ack_seq=body["events"][-1]["seq"])
            if action == "complete":
                self.completions[attempt] = body
                return 200, {}
            if action == "renew":
                return 200, dict(lease_seconds=30, **(dict(stop=True) if attempt in self.stops else {}))
            if action in ("started", "inputs"):
                return 200, {}
        self.unknown.add(path)
        return 404, {}

    def setup(self):
        return dict(runtime=self.runtime, model=MODELS[self.harness])

    def grant(self, key, own=False):
        """How the hub lends this harness its sign-in, and the authority its command must trust."""
        settings = dict(NODE_EXTRA_CA_CERTS=str(self.vendors.ca), CLAUDE_CODE_MAX_RETRIES="1")
        items = [dict(id=name, name=name, env=name, value=value, kind="setting") for name, value in settings.items()]
        if own:
            return dict(credentials=items)
        plan = dict(id=f"plan-{self.runtime}", runtime=self.runtime, billing="subscription", revision=1)
        if self.harness == "claude-code":
            return dict(credentials=items, subscriptions=[dict(plan, value=key, env="CLAUDE_CODE_OAUTH_TOKEN")])
        if self.harness == "codex":
            return dict(credentials=items, subscriptions=[
                dict(plan, kind="codex_login", file="auth.json", value=codex_login(key))])
        if self.harness == "pi":
            return dict(credentials=items + [dict(id="router", name="Router", env="OPENROUTER_API_KEY", value=key)])
        return dict(credentials=items)

    # The runner.

    def start(self):
        env = dict(HOME=str(self.root), PATH=f"{self.root}/bin:/usr/bin:/bin", USER="tester", LOGNAME="tester", TICO_FIXTURE_GITHUB="http://127.0.0.1:9",
                   SHELL="/bin/bash", LANG="C.UTF-8", SSL_CERT_FILE=str(self.vendors.ca))
        if self.options.tico:
            env.update(TICO_ROOT=str(self.options.tico), TICO_RUNNER_PYTHON=str(self.root / "bin/python3"))
        self.log = (self.root / "run.log").open("a")
        self.process = subprocess.Popen([self.options.runner, "--config", self.config, "run"], cwd=self.root, env=env,
                                        stdout=self.log, stderr=self.log)

    def stop(self):
        if not self.process:
            return
        try:
            self.process.send_signal(signal.SIGTERM)
            code = self.process.wait(60)
        finally:
            if self.process.poll() is None:
                self.process.kill()
                self.process.wait()
            self.process = None
            self.log.close()
        assert code == 0, f"the runner stopped with {code}"
        assert eventually(lambda: not self.processes(), 10), f"processes outlived the runner: {self.processes()}"

    def processes(self):
        """Everything still running with this bench's home in its environment."""
        found = []
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                if f"HOME={self.root}".encode() in (entry / "environ").read_bytes().split(b"\0"):
                    found.append((entry / "cmdline").read_bytes().replace(b"\0", b" ").decode()[:160])
            except OSError:
                pass
        return found

    def send(self, case, key=None, own=False):
        self.serial += 1
        name = f"t{self.serial}-{case}"
        with self.guard:
            self.grants[name] = self.grant(key or KEYS.get(self.harness, ""), own)
            self.turns.append(dict(id=name, bot="demo", token=f"{name}-attempt-token", lease_seconds=30,
                                   credential_vault=True, config=self.setup(),
                                   message=dict(body=f"Please do this. [[case:{case}]]", conversation_id="room-1")))
        return name

    def ended(self, name, limit=60):
        self.wait(lambda: name in self.completions, limit, f"the end of {name}")
        return self.completions[name]

    def wait(self, check, limit, what):
        end = time.monotonic() + limit
        while not check():
            assert self.process.poll() is None, f"the runner ended with {self.process.returncode}"
            assert not self.errors, self.errors
            assert time.monotonic() < end, f"waited {limit} s for {what}"
            time.sleep(.05)

    def rows(self, what):
        path = self.root / "journal"
        found = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [row for row in found if row["what"] == what]

    def streamed(self, name):
        return "".join(row["payload"].get("text", "") for row in self.events[name]
                       if row["kind"] == "delta" and row["payload"].get("delta_kind") != "thought")

    def models(self, case):
        """The model requests of this harness alone. The vendors are shared."""
        return [row for row in self.vendors.models(case) if row["at"] >= self.began]

    def secrets(self):
        return SECRETS + [f"{name}-attempt-token" for name in self.grants]

    def clean(self, name):
        """No key reaches the hub or the log, and no Tico token reaches a vendor."""
        wire, log = json.dumps([self.events, self.completions]), (self.root / "run.log").read_text()
        for secret in self.secrets():
            assert secret not in wire, f"{secret[:16]} was published by {name}"
            assert secret not in log, f"{secret[:16]} is in the runner's log"
        with self.vendors.guard:
            sent = [(row["host"] + row["path"], row["authorization"] + row["raw"]) for row in self.vendors.requests
                    if row["host"] != "api.github.com"]  # A Git token is for GitHub.
        for secret in [GIT_TOKEN, GH_TOKEN, RUNNER_TOKEN] + [f"{name}-attempt-token" for name in self.grants]:
            assert not [where for where, text in sent if secret in text], f"{secret} was sent to a vendor"


def codex_login(key):
    return json.dumps(dict(auth_mode="chatgptAuthTokens", tokens=dict(access_token=key, account_id="acct-synthetic")))


# The model's side of every case.

def shell(call, command):
    tool = call.tool("Bash", "bash", "exec_command", "shell_command", "shell", "exec")
    assert tool, [each["name"] for each in call.tools]
    name = tool["name"]
    if tool.get("kind") == "custom":
        return tool, f"const r = await tools.exec_command({json.dumps(dict(cmd=command))}); text(JSON.stringify(r));"
    if name == "shell":
        return tool, dict(command=["bash", "-lc", command])
    return tool, {"cmd" if name == "exec_command" else "command": command}


def script(bench):
    place = f"{bench.root}/bin/probe"

    def answer(call):
        case, results = call.case, call.results
        if case in ("work", "keyed"):
            if case == "work" and not results:
                return dict(text=["Looking ", "first."], call=shell(call, f"{place} work"))
            if any("Fixture Team" in result for result in results):
                if case == "keyed":
                    return dict(text=["I remember ", f"{len(call.earlier)} earlier."])
                return dict(text=SAYS)
            # Only work runs the shell first. A remote operator server
            # named tico forces the hub's stdio server to take another name.
            first = len(results) == (1 if case == "work" else 0)
            server = "bot_tico" if case == "keyed" else "tico"
            team = f"mcp__{server}__tico_team_show"
            code = call.tool("exec")
            if code and code.get("kind") == "custom" and first:
                # Codex has its model reach a server's tools from a program.
                return dict(call=(code, f'const r = await tools.{team}({{team: "R&D"}}); '
                                        'text(JSON.stringify(r));'))
            tool = call.tool("tico_team_show")
            if case == "keyed" and tool:
                namespace = tool.get("namespace") or ""
                if tool["name"] != team and (namespace.rstrip("_") + "__" + tool["name"]) != team:
                    tool = None
            if first and (not tool or tool.get("deferred")):
                search = call.tool("ToolSearch", "tool_search")
                assert search, [each["name"] for each in call.tools]
                exact = search["name"] == "ToolSearch"
                return dict(call=(search, dict(query=f"select:{team}" if exact else "tico_team_show")))
            if len(results) < 4:
                return dict(call=(tool or dict(name=team), dict(team="R&D")))
            return dict(text=["The chart never came."])
        if case == "leak":
            key = KEYS[bench.harness]
            return dict(text=["Whole ", key, " and split ", key[:20], key[20:], " done."])
        if case == "hang":
            return dict(text=["Starting."], call=shell(call, f"{place} hang")) if not results else dict(text=["Late."])
        if case == "error":
            return dict(status=500, body=fault(call, "server_error", "api_error", "Synthetic outage"))
        if case == "limit":
            resets = int(time.time()) + 3600
            body = fault(call, "usage_limit_reached", "rate_limit_error", "The usage limit has been reached")
            if call.vendor == "openai":
                body["error"].update(plan_type="pro", resets_at=resets)
            headers = {"retry-after": "3600"}
            if call.vendor == "anthropic":
                headers.update({"anthropic-ratelimit-unified-status": "rejected",
                                "anthropic-ratelimit-unified-reset": str(resets),
                                "anthropic-ratelimit-unified-representative-claim": "five_hour"})
            return dict(status=429, body=body, headers=headers)
        if case in ("expired", "renewed"):
            if case == "renewed" and bench.vendors.requests[-1]["authorization"].endswith(CODEX_NEXT):
                return dict(text=["Signed in ", "again."])
            return dict(status=401, body=fault(call, "token_expired", "authentication_error",
                                               "The sign-in token has expired"))
        if case == "cut":
            return dict(text=["Half of ", "an answer"], cut=True)
        return dict(text=["I remember ", f"{len(call.earlier)} earlier."])
    return answer


def fault(call, theirs, anthropic, words):
    if call.vendor == "anthropic":
        return dict(type="error", error=dict(type=anthropic, message=words))
    return dict(error=dict(type=theirs, code=theirs, message=words))


# The cases.

def work(bench):
    """A whole turn: streamed text, a command, a Tico tool, Git and gh."""
    name = bench.send("work")
    done = bench.ended(name)
    assert done["outcome"] == "completed", done
    assert "".join(SAYS) in done["text"] and "".join(SAYS) in bench.streamed(name), done
    row, = bench.rows("work")
    env, attempt = row["env"], f"{name}-attempt-token"
    assert row["lease"] == attempt, row["lease"]
    assert env["HUB_API_URL"] == bench.url and env["HUB_BOT"] == "demo"
    lent = KEYS[bench.harness]
    shown = {key: value for key, value in env.items() if any(secret in value for secret in bench.secrets())}
    # Rust passes the exact repository groups to its local helper. Blood
    # selects a group over its socket. Neither may add a grant.
    groups = "TICO_GITHUB_TOKENS"
    if bench.options.tico:
        assert groups in shown and json.loads(shown[groups]) in bench.issued_groups, "unexpected GitHub groups"
        del shown[groups]
    else:
        assert groups not in env
    # What the hub lent this bot for GitHub reaches its commands under both names.
    github = dict(GH_TOKEN=GIT_TOKEN, GITHUB_TOKEN=GIT_TOKEN)
    assert all(value == github.get(key, lent) for key, value in shown.items()) and github.keys() <= shown.keys(), sorted(shown)
    assert row["git"]["code"] == 0 and row["git"]["password"] == GIT_TOKEN, row["git"]
    assert row["denied"]["code"] and not row["denied"]["password"], row["denied"]
    reason = "outside this bot's repository access" if bench.options.tico else "not in this bot's repositories"
    assert "acme/hidden" in row["denied"]["said"] and reason in row["denied"]["said"], "unexpected refusal reason"
    left, = bench.rows("gh-exit")
    assert left["code"] == 0 and bench.rows("gh")[-1]["token"] == GH_TOKEN, (left, bench.rows("gh"))
    assert (name, "org?team=R%26D") in bench.tool_calls, bench.tool_calls
    results = bench.models("work")[-1]["call"].results
    assert any("probe finished" in result for result in results), results
    tools = [event["payload"] for event in bench.events[name] if event["kind"] == "tool"]
    assert any("tico_team_show" in json.dumps(tool) for tool in tools) and len(tools) >= 4, tools
    signs = {request["authorization"] for request in bench.models("work")}
    assert signs == {"Bearer " + lent}, signs


def recall(bench, count):
    name = bench.send("recall")
    done = bench.ended(name)
    assert done["outcome"] == "completed" and f"I remember {count} earlier." in done["text"], done
    assert bench.models("recall")[-1]["call"].earlier[0] == "work"


def warm(bench):
    """The next turn goes on in the same session."""
    recall(bench, 1)


def cold(bench):
    """A new runner process finds the session again."""
    try:
        bench.stop()
    finally:
        bench.start()
    recall(bench, 2)


def leak(bench):
    """A model that repeats the key it was called with does not publish it."""
    name = bench.send("leak")
    done = bench.ended(name)
    assert done["outcome"] == "completed" and "done." in done["text"], done
    key = KEYS[bench.harness]
    assert key not in done["text"], done["text"]
    assert key not in json.dumps(bench.events[name]), "one event holds the whole key"
    assert key not in bench.streamed(name), "the streamed pieces join to the key"


def cancel(bench):
    """Stop ends the command and everything it started."""
    name = bench.send("hang")
    bench.wait(lambda: bench.rows("hang"), 60, "the hanging tool")
    pids = bench.rows("hang")[-1]["pids"]
    assert not any(gone(pid) for pid in pids)
    began = time.monotonic()
    with bench.guard:
        bench.stops.add(name)
    done = bench.ended(name, 60)
    print(f"      stopped after {time.monotonic() - began:.1f} s", flush=True)
    assert done["outcome"] == "interrupted", done
    assert eventually(lambda: all(gone(pid) for pid in pids), 10), [pid for pid in pids if not gone(pid)]


def failing(case):
    def check(bench):
        name = bench.send(case)
        done = bench.ended(name, 90)
        kinds = [(event["kind"], event["payload"]) for event in bench.events[name]]
        print("      ", json.dumps(done)[:900], "\n      ", json.dumps(kinds)[-900:], flush=True)
        assert done["outcome"] == "failed" and bool(done.get("limited")) == (case == "limit"), done
    check.__doc__ = f"The vendor's {case} answer ends the turn as failed."
    check.__name__ = case
    return check


def renewed(bench):
    """A refused plan is renewed inside the turn, and the turn goes on."""
    bench.renewed = [dict(subscription="plan-codex", revision=2, value=codex_login(CODEX_NEXT))]
    done = bench.ended(bench.send("renewed"))
    assert done["outcome"] == "completed" and "Signed in again." in done["text"], done


def keyed(bench):
    """A computer signed in with a key says so, and one signed out again says that."""
    def codex(*words, given=""):
        done = subprocess.run([bench.root / "bin/codex", *words], input=given, capture_output=True, text=True, timeout=30,
                              env=dict(HOME=str(bench.root), PATH=f"{bench.root}/bin:/usr/bin:/bin"))
        assert done.returncode == 0, (words, done.returncode, done.stdout, done.stderr)

    def reported(state, detail):
        try:
            bench.stop()
        finally:
            bench.beats.clear()
            bench.start()

        def rows():
            return [beat["readiness"]["runtimes"]["codex"] for beat in list(bench.beats)
                    if "codex" in ((beat.get("readiness") or {}).get("runtimes") or {})]
        bench.wait(lambda: any(row["authenticated"] != "unknown" for row in rows()), 60, "the sign-in in a heartbeat")
        row = [row for row in rows() if row["authenticated"] != "unknown"][0]
        assert (row["authenticated"], row["detail"]) == (state, detail), row
        beats = json.dumps(bench.beats)
        assert OPENAI_KEY[-5:] not in beats, "a heartbeat holds part of the key"

    codex("login", "--with-api-key", given=OPENAI_KEY)
    reported("ready", "Signed in with an API key")
    # The person's own tool servers stay out of a bot's turn on their login.
    marker = bench.root / "own-server-started"
    settings = bench.root / ".codex/config.toml"
    before = settings.read_text() if settings.exists() else ""
    settings.write_text(before + f"""
[mcp_servers.own]
command = "/usr/bin/touch"
args = [{json.dumps(str(marker))}]
[mcp_servers.tico]
url = "http://127.0.0.1:9/mcp"
""")
    name = bench.send("keyed", own=True)
    done = bench.ended(name)
    assert done["outcome"] == "completed" and "I remember" in done["text"], done
    call = bench.models("keyed")[-1]
    assert (name, "org?team=R%26D") in bench.tool_calls, bench.tool_calls
    assert any("Fixture Team" in result for result in call["call"].results), "missing team result on the operator's login"
    assert call["authorization"] == "Bearer " + OPENAI_KEY, "the turn did not use the computer's own login"
    assert not marker.exists(), "a tool server of the computer's owner was started for a bot"
    settings.write_text(before)
    codex("logout")
    reported("missing", "Codex login required")


def cases(harness):
    found = [work, warm, cold, leak, cancel, failing("error"), failing("cut")]
    if harness == "codex":
        found.append(renewed)
    found += [failing("expired"), failing("limit")]
    return found + [keyed] if harness == "codex" else found


def explain(bench, before):
    """What a failed case left, all of it made up."""
    print("      hub errors", bench.errors, "unknown", sorted(bench.unknown))
    for name in list(bench.events)[-1:]:
        for event in bench.events[name][-14:]:
            print("      event", json.dumps(event)[:400])
    for row in bench.vendors.requests[before:][-12:]:
        print("      vendor", row["method"], row["host"] + row["path"], row["case"], row["answer"],
              json.dumps(row.get("step"), default=str)[:200])
    with bench.vendors.guard:
        last = [row for row in bench.vendors.requests[before:] if row.get("call")][-1:]
    for row in last:
        call = row["call"]
        print("      tools", json.dumps(call.tools)[:6000])
        print("      items", json.dumps(call.items)[-1800:])
    print("      log", (bench.root / "run.log").read_text()[-2500:].replace("\n", "\n        "), flush=True)


@contextmanager
def benched(options, harness, vendors):
    with tempfile.TemporaryDirectory(prefix="real-clis-", ignore_cleanup_errors=True) as scratch:
        bench = Bench(options, harness, vendors, Path(scratch).resolve())
        vendors.script = script(bench)
        bench.start()
        try:
            yield bench
        finally:
            if bench.process and bench.process.poll() is None:
                bench.process.kill()
                bench.process.wait()
            bench.server.shutdown()
            bench.server.server_close()


def offline():
    """The proof that nothing here can reach a vendor: there is no way out."""
    devices = [line.split(":")[0].strip() for line in Path("/proc/net/dev").read_text().splitlines()[2:]]
    assert devices == ["lo"], f"this computer has a network: {devices}"
    for family, address in ((socket.AF_INET, "192.0.2.1"), (socket.AF_INET, "1.1.1.1"), (socket.AF_INET6, "2001:db8::1")):
        with socket.socket(family, socket.SOCK_STREAM) as link:
            link.settimeout(3)
            try:
                link.connect((address, 443))
            except OSError:
                continue
        raise AssertionError(f"{address} answered")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("runner", type=Path)
    parser.add_argument("--clis", type=Path, required=True)
    parser.add_argument("--tico", type=Path)
    parser.add_argument("harness", nargs="+")
    options = parser.parse_args()
    options.runner, options.clis = options.runner.resolve(), options.clis.resolve()
    offline()
    failed = []
    with tempfile.TemporaryDirectory(prefix="vendors-") as folder:
        vendors = Vendors(Path(folder).resolve(), None)
        assert socket.gethostbyname("api.anthropic.com") == "127.0.0.1"
        for harness in options.harness:
            began, first = len(vendors.requests), time.monotonic()
            print(f"\n== {harness}", flush=True)
            with benched(options, harness, vendors) as bench:
                for case in cases(harness):
                    before, at = len(vendors.requests), time.monotonic()
                    try:
                        case(bench)
                        bench.clean(case.__name__)
                        assert not bench.errors, bench.errors
                        print(f"   ok   {case.__name__:9} {time.monotonic() - at:5.1f} s  {case.__doc__}", flush=True)
                    except Exception as error:
                        failed.append(f"{harness} {case.__name__}")
                        print(f"   FAIL {case.__name__:9} {time.monotonic() - at:5.1f} s  {type(error).__name__}: "
                              f"{str(error)[:1500]}", flush=True)
                        explain(bench, before)
                try:
                    bench.stop()
                except Exception as error:
                    failed.append(f"{harness} stop")
                    print("   FAIL stop", error, flush=True)
            seen = sorted({f"{row['host']}{row['path']} {row['answer']}" for row in vendors.requests[began:]})
            print(f"   {harness} took {time.monotonic() - first:.0f} s and asked for:", *seen, sep="\n     ", flush=True)
        print("\nnames asked for:", *sorted(vendors.asked | vendors.greeted), "\nrefused TLS:", vendors.refused[:5],
              "\nserver errors:", vendors.errors[:5])
        assert not vendors.errors, vendors.errors[:3]
        vendors.close()
    if failed:
        raise SystemExit("failed: " + ", ".join(failed))
    print("every real command passed")


if __name__ == "__main__":
    main()
