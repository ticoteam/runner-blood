#!/usr/bin/python3 -B
"""One runner binary in real mode, from enrollment to a clean stop.

The hub speaks TLS under a private authority on loopback. The provider and gh are
copies of this file on a private PATH and the browser is the synthetic DevTools
peer. Every home, token and page is made up, and nothing leaves this computer."""
import base64
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
NAME = Path(sys.argv[0]).name
ATTEMPT, MODEL_KEY = "t1-attempt-token", "fixture-real-model-key"
GIT_TOKEN, GH_TOKEN = "fixture-git-token-one", "fixture-git-token-two"
COPIED = "fixture-copied-login"
ASKS = 6
MAPS_PATH = "/api/v2/tool-proxy/maps"


def maps_grant(attempt):
    """The hub's attempt-bound proxy credential, with a synthetic signature."""
    claims = json.dumps(dict(a=attempt, s="bot:demo", t="maps"), separators=(",", ":")).encode()
    token = "tpx1." + base64.urlsafe_b64encode(claims).rstrip(b"=").decode() + ".fixture-" + attempt
    return dict(id=3, name="Maps key", tool="Maps", kind="env", env="MAPS_KEY", value=token,
                url_env="TICO_TOOL_MAPS_URL", proxy_url="https://public.test" + MAPS_PATH)


def maps_call(url, key, label):
    """Use only the loopback address supplied to Pi. Never follow redirects."""
    target = urlsplit(url)
    assert target.scheme == "http" and target.hostname == "127.0.0.1" and target.port
    assert target.path == MAPS_PATH
    link = http.client.HTTPConnection("127.0.0.1", target.port, timeout=10)
    try:
        link.request("POST", MAPS_PATH + "/lookup", json.dumps(dict(label=label)),
                     {"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        reply = link.getresponse()
        data = reply.read()
        return reply.status, json.loads(data) if reply.status == 200 else None
    finally:
        link.close()


def maps_work(label):
    url, key = os.environ["TICO_TOOL_MAPS_URL"], os.environ["MAPS_KEY"]
    assert key.startswith("tpx1.")
    for attempt in ("t1", "t2", "t3"):
        assert maps_grant(attempt)["value"] not in json.dumps(dict(os.environ)), "hub grant reached Pi"
    status, body = maps_call(url, key, label)
    assert status == 200 and body == dict(found=label), (status, body)
    journal("maps", pid=os.getpid(), url=url, key=key, label=label)
    return "found " + label


def place():
    """The fixture's folder, seen from a fake command in its bin folder."""
    return Path(sys.argv[0]).resolve().parent.parent


def send(**fields):
    print(json.dumps(fields), flush=True)


def journal(what, **fields):
    with (place() / "journal").open("a") as log:
        log.write(json.dumps(dict(what=what, **fields)) + "\n")


def until(check, seconds, what):
    end = time.monotonic() + seconds
    while not (found := check()):
        assert time.monotonic() < end, what
        time.sleep(.05)
    return found


def credential(path):
    """Ask Git for a password the way a fetch would, and time the answer."""
    began = time.monotonic()
    done = subprocess.run(["git", "credential", "fill"], input=f"protocol=https\nhost=github.com\npath={path}\n\n",
                          capture_output=True, text=True, timeout=30)
    fields = dict(line.split("=", 1) for line in done.stdout.splitlines() if "=" in line)
    return dict(code=done.returncode, password=fields.get("password", ""), said=done.stderr,
                seconds=time.monotonic() - began)


def hub_tools():
    """Tico's own tools, started as a provider starts them and spoken to in MCP."""
    lease = os.environ["HUB_TOKEN"]
    settings = json.loads((Path(os.environ["PI_CODING_AGENT_DIR"]) / "mcp.json").read_text())
    process = subprocess.Popen([settings["mcpServers"]["tico"]["command"], "fixture-tools", lease],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def rpc(number, method, params):
        process.stdin.write(json.dumps(dict(jsonrpc="2.0", id=number, method=method, params=params)) + "\n")
        process.stdin.flush()
        answer = json.loads(process.stdout.readline())
        assert answer["id"] == number, answer
        return answer["result"]

    hello = rpc(1, "initialize", dict(protocolVersion="2025-06-18"))
    tools = [tool["name"] for tool in rpc(2, "tools/list", {})["tools"]]
    chart = rpc(3, "tools/call", dict(name="tico_team_show", arguments=dict(team="R&D")))
    process.stdin.close()
    return dict(server=hello["serverInfo"]["name"], tools=tools, chart=chart, code=process.wait(20))


def model_call():
    """One completion through the address and key this turn was given."""
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(os.environ["TICOAI_GATEWAY_URL"] + "/chat/completions", b'{"model":"synthetic"}',
                                     {"Authorization": "Bearer " + os.environ["TICOAI_GATEWAY_KEY"],
                                      "Content-Type": "application/json"})
    with opener.open(request, timeout=20) as answer:
        return dict(status=answer.status, body=json.loads(answer.read()))


def turn_work():
    with open(os.environ["HUB_TOKEN"].removeprefix("tico-file:"), "rb") as lease:
        marker = os.pread(lease.fileno(), 4096, 0).decode()
    journal("start", marker=marker, env=dict(os.environ), argv=sys.argv[1:], cwd=os.getcwd())
    # Something a tool might leave behind, out of reach of its process group.
    stray = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"], start_new_session=True,
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    journal("stray", pid=stray.pid)
    journal("git", **credential("acme/one.git"))
    journal("denied", **credential("acme/hidden.git"))
    # One command is about one repository, so it gets that repository's token.
    done = subprocess.run(["gh", "pr", "list", "-R", "acme/two"], capture_output=True, text=True, timeout=30)
    journal("gh-exit", code=done.returncode, out=done.stdout, said=done.stderr)
    if sys.platform == "darwin":
        found = subprocess.run(["/bin/zsh", "-lc", 'command -v gh; echo "$OWN_SETTING"'], capture_output=True, text=True, timeout=30)
        journal("login-shell", out=found.stdout.splitlines(), said=found.stderr)
    journal("tools", **hub_tools())
    journal("model", **model_call())
    # From here on the hub accepts connections and says nothing. An answer the
    # runner already holds must still arrive, so its loop cannot be waiting.
    (place() / "ready").touch()
    until((place() / "silent").exists, 60, "the hub never went silent")
    for _ in range(ASKS):
        journal("quiet-git", **credential("acme/one.git"))
        time.sleep(1)
    (place() / "measured").touch()
    until((place() / "speaking").exists, 60, "the hub never came back")
    # A command that prints its own key must not publish it.
    return " ".join(["the turn is over", os.environ["TICOAI_GATEWAY_KEY"], os.environ["GITHUB_TOKEN"], COPIED])


def pi():
    for line in sys.stdin:
        frame = json.loads(line)
        action = frame["type"]
        if action == "abort":
            send(type="agent_settled", aborted=True)
            return
        send(type="response", id=frame["id"], success=True, command=action)
        if action != "prompt":
            continue
        try:
            label = next((a for a in ("t3", "t2") if "lookup-" + a in frame["message"]), None)
            text = maps_work(label) if label else turn_work()
        except BaseException as error:
            journal("broken", error=repr(error))
            raise
        send(type="message_update", assistantMessageEvent={"type": "text_delta", "delta": text})
        send(type="message_end", message={"role": "assistant", "content": [{"type": "text", "text": text}],
                                          "usage": {"input": 10, "output": 4, "totalTokens": 14}})
        send(type="agent_settled")


def gh():
    journal("gh", argv=sys.argv[1:], token=os.environ.get("GH_TOKEN", ""))
    print("no pull requests")


def clipboard():
    """A clipboard that is a file, under the names both systems know."""
    held = place() / "clipboard"
    reads = NAME == "pbpaste" or "-o" in sys.argv
    if reads:
        sys.stdout.write(held.read_text())
    else:
        held.write_text(sys.stdin.read())
    journal("clipboard", reads=reads)


if NAME in ("pbcopy", "pbpaste", "xclip"):
    clipboard()
    raise SystemExit

if NAME in ("pi", "gh"):
    if sys.argv[1:] == ["--version"]:
        print("0.80.1")
    else:
        dict(pi=pi, gh=gh)[NAME]()
    raise SystemExit

from collections import defaultdict  # noqa: E402
from contextlib import contextmanager  # noqa: E402
import gzip  # noqa: E402
import hashlib  # noqa: E402
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402
import platform  # noqa: E402
import re  # noqa: E402
import resource  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import socket  # noqa: E402
import ssl  # noqa: E402
import tempfile  # noqa: E402
import threading  # noqa: E402
from urllib.parse import parse_qs  # noqa: E402

from live_program import Live, eventually, gone  # noqa: E402

RUNNER = Path(sys.argv[1]).resolve()
BROWSER = Path(__file__).resolve().parent / "fake-browser-cdp"
RUNNER_TOKEN = "synthetic-runner-token"
PASSWORD = "fixture-site-password"
SITES = ["example.test"]
# What the runner offers here, in the order it is sent. The hub acts on every
# name. There is no Antigravity on the fixture's PATH, and there is a browser.
OFFERED = """task_lanes_v2 session_roots_v1 task_goals_v1 capacity_continue_v1 source_continue_v1
    model_sign_out_v1 model_remove_v1 model_connect_v1 claude_login_v1 turns_at_once_v1 private_lanes_v1 model_subscriptions_v1
    inbox_rewrites_v1 inbox_rewrites_v2 pool_prompt_v1 attempt_credentials_v1 model_subscription_activation_v1 browser_exit_v1 threads_v1 harness_allocation_v1 make_page
    fork_session_v1 fresh_session_v1 plan_switch_resume_v1 voice_sessions_v1 push_hints_v1 voice_session_resume_v1
    voice_inputs_v1 relay_hints_v1 renew_hints_v1 model_exit_v1 model_exit_claude_v1 model_exit_codex_v1 burst_preparation_v1 compute_jobs_v1 browser_v1 plan_usage_v1""".split()
if sys.platform == "darwin":
    OFFERED.remove("compute_jobs_v1")  # jobs of the Pool run on Linux only
# An older hub answers these with 404. Without push the runner asks on a timer,
# and without the wanted release it leaves out a result's optional fields. Other
# drivers serve them. Any other route this hub does not know is a fault.
UNSERVED = re.compile(r"runner-harness-actions|runners/(me/events|desired)\?kind=(mac|linux)|runners/idle-load")


class API(BaseHTTPRequestHandler):
    def setup(self):
        # The TLS handshake waits here too, so a silent hub is silent at once.
        self.server.speaking.wait(60)
        super().setup()

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if "/file?name=" in self.path:
            assert self.headers["Content-Type"] == "application/octet-stream", self.headers["Content-Type"]
        else:
            body = json.loads(body or b"{}")
        assert self.path.startswith("/api/v2/"), self.path
        token = self.headers.get("Authorization", "").removeprefix("Bearer ")
        status, answer = self.server.answer(self.path[8:], body, token, self.headers.get("Idempotency-Key"))
        data = json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_POST = do_GET


class Quiet(ThreadingHTTPServer):
    """Keeps what a handler got wrong. A peer that left early is no fault."""

    def __init__(self, handler):
        super().__init__(("127.0.0.1", 0), handler)
        self.errors = []

    def handle_error(self, request, client_address):
        error = sys.exc_info()[1]
        if not isinstance(error, OSError):
            self.errors.append(repr(error))


class Hub(Quiet):
    def __init__(self, tls):
        super().__init__(API)
        self.socket = tls.wrap_socket(self.socket, server_side=True, do_handshake_on_connect=False)
        self.url = f"https://127.0.0.1:{self.server_port}"
        self.guard = threading.Lock()
        self.speaking = threading.Event()
        self.speaking.set()
        self.enrolled = []
        self.turns, self.grant = [], {}
        self.commands, self.pages = [], {}
        self.files, self.sent, self.refusals = {}, [], {}  # downloads, every try at one, and what a try is answered
        self.beats, self.git_asks, self.tool_calls = [], [], []
        self.maps_calls = []
        self.events, self.completions = defaultdict(list), {}
        self.offered = None  # the capabilities of the last heartbeat
        self.strange = set()  # routes this hub does not know

    def claimed(self, body):
        """The next turn, once the runner has said what it can do and for a bot that is free."""
        if self.offered is None or not self.turns or self.turns[0]["bot"] in body["busy_bots"]:
            return None
        return self.turns.pop(0)

    def unknown(self, path):
        if not UNSERVED.fullmatch(path):
            self.strange.add(path)
        return 404, {}

    def answer(self, path, body, token, key):
        if path == "runners/enroll":
            assert not token and body["code"] == "one-time"
            self.enrolled.append(body)
            return 200, dict(runner_id="live-1", token=RUNNER_TOKEN, operator="Fixture Person")
        if path == "runner-browser-commands?wait=25":
            assert token == RUNNER_TOKEN
            return 200, dict(commands=self.next_commands())
        with self.guard:
            if path == "tool-proxy/maps/lookup":
                label = body["label"]
                self.maps_calls.append((label, token))
                if label not in ("t2", "t3") or token != maps_grant(label)["value"]:
                    return 401, {}
                return 200, dict(found=label)
            if token in ("t2-attempt-token", "t3-attempt-token") and path.startswith("credential-runtime"):
                return 200, dict(credentials=[
                    dict(id=4, name="Router", env="OPENROUTER_API_KEY", value="fixture-pi-model"),
                    maps_grant(token.split("-")[0])])
            if token == ATTEMPT:
                return self.turn_answer(path)
            assert token == RUNNER_TOKEN, path
            return self.runner_answer(path, body, key)

    def next_commands(self):
        """Hold the poll for a while, as the hub does, and hand over what came."""
        end = time.monotonic() + 3
        while time.monotonic() < end:
            with self.guard:
                if self.commands:
                    ready, self.commands = self.commands, []
                    return ready
            time.sleep(.05)
        return []

    def turn_answer(self, path):
        """What only the bearer of this attempt may read."""
        if path.startswith("credential-runtime"):
            return 200, self.grant
        self.tool_calls.append(path)
        if path == "me":
            return 200, dict(kind="bot", tool_packs=["core"])
        return (200, dict(name="Fixture Team", members=[])) if path == "org?team=R%26D" else self.unknown(path)

    def runner_answer(self, path, body, key):
        if path == "runner-credential-migration":
            return 200, dict(bots=[])
        if path == "runners/assignments":
            return 200, [dict(bot="demo", runner_id="live-1", config=dict(runtime="pi", harness="pi"))]
        if path == "runners/eligible":
            return 200, []
        if path == "runners/me/repositories":
            return 200, dict(repositories=[])
        if path == "config":
            return 200, dict(readiness_browser=True)
        if path == "runners/heartbeat":
            self.beats.append(json.dumps(body))
            self.offered = body["capabilities"]
            return 200, dict(turns_at_once=2)
        if path == "jobs/claim":
            return 200, dict(attempt=self.claimed(body))
        if path == "runner-claude-logins":
            return 200, {}
        if path == "runner-logins":
            return 200, dict(logins=[])
        if path in ("runner-model-credentials?runtime=codex", "runner-model-credentials?runtime=claude"):
            return 200, dict(credentials=[])
        if path == "runner-subscription-refreshes":
            return 200, dict(refreshes=[])
        if path == "runner-credential-imports":
            return 200, dict(imports=[])
        if path == "runner-credential-grants":
            return 200, dict(bots=dict(demo=["OPENROUTER_API_KEY"]))
        if path == "github/token":
            self.git_asks.append(body)
            ends = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600))
            groups = [dict(token=GIT_TOKEN, repositories=["Acme/One"], expires_at=ends),
                      dict(token=GH_TOKEN, repositories=["acme/two"], expires_at=ends)]
            return 200, dict(configured=True, token=GIT_TOKEN, expires_at=ends, tokens=groups,
                             repository="Acme/One")
        if path.startswith("runner-browser-commands/"):
            name = path.split("/")[1]
            if "/file?" in path:
                assert key == f"browser-file-{name}" and name not in self.pages, (path, key)
                self.sent.append(name)
                if self.refusals.get(name):
                    return self.refusals[name].pop(0), {}
                self.files[name] = parse_qs(path.partition("?")[2], strict_parsing=True)["name"], body
                return 200, {}
            assert path == f"runner-browser-commands/{name}/report" and key == f"browser-report-{name}"
            assert name not in self.pages, "a browser command ran twice"
            self.pages[name] = body
            return 200, {}
        if not path.startswith("attempts/"):
            return self.unknown(path)
        _, attempt, action = path.split("/", 2)
        if action == "events":
            self.events[attempt] += body["events"]
            return 200, dict(ack_seq=body["events"][-1]["seq"])
        if action == "complete":
            self.completions[attempt] = body
            return 200, {}
        if action == "skills":
            return 200, dict(skills=[])
        return (200, {}) if action in ("started", "inputs", "renew") else self.unknown(path)

    def browse(self, name, verb, **more):
        with self.guard:
            self.commands.append(dict(id=name, profile="demo", verb=verb, expires_in=30, **more))


class Models(BaseHTTPRequestHandler):
    """The company's model gateway. Only the runner's relay may reach it."""

    def log_message(self, *args):
        pass

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self.server.seen.append((self.path, self.headers.get("Authorization"), self.headers.get("x-tico-bot")))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", "15")
        self.end_headers()
        self.wfile.write(b'{"model":"yes"}')


@contextmanager
def serving(server):
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .05})
    thread.start()
    try:
        yield server
        assert not server.errors, server.errors
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def authority(root):
    """A certificate that is its own authority, marked as one for every TLS library."""
    cert, key = root / "hub.pem", root / "hub.key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    # LibreSSL would otherwise spell the curve out, which TLS clients refuse.
                    "-pkeyopt", "ec_param_enc:named_curve", "-nodes", "-days", "1", "-subj", "/CN=synthetic.invalid",
                    "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "subjectAltName=IP:127.0.0.1",
                    "-keyout", key, "-out", cert],
                   env={"HOME": str(root), "PATH": "/usr/bin:/bin"}, check=True, capture_output=True, timeout=10)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    return context, cert


def environment(root, **extra):
    return dict(HOME=str(root), PATH=f"{root}/bin:/usr/bin:/bin", USER="tester", LOGNAME="tester", TICO_FIXTURE_GITHUB="http://127.0.0.1:9", LANG="C.UTF-8",
                GH_TOKEN="operator-gh-token", **extra)


def enroll(root, hub, trusted):
    (root / "code.json").write_text(json.dumps(dict(code="one-time")))
    args = [RUNNER, "enroll", "--url", hub.url, "--code-file", root / "code.json", "--label", "Test computer",
            "--projects", root / "work"]
    refused = subprocess.run(args, cwd=root, env=environment(root), capture_output=True, text=True, timeout=60)
    assert refused.returncode == 1 and not hub.enrolled, "an unknown authority must not be trusted"
    done = subprocess.run(args, cwd=root, env=environment(root, TICO_CA_BUNDLE=str(trusted)), capture_output=True,
                          text=True, timeout=60)
    assert done.returncode == 0 and len(hub.enrolled) == 1, done.stderr
    assert RUNNER_TOKEN not in done.stdout + done.stderr
    path = Path(json.loads(done.stdout)["config"])
    assert path == root / ".config/tico/runner.json" and path.stat().st_mode & 0o777 == 0o600
    saved = json.loads(path.read_text())
    assert saved["url"] == hub.url and "claim_work" not in saved
    path.write_text(json.dumps({**saved, "claim_work": True}))
    return path


def check_live_commands(root, models):
    """Both live services answer from the runner's own binary, outside a fixture."""
    real = dict(command=["live"], TICO_SYNTHETIC="0")
    folder = root / "live"
    folder.mkdir(mode=0o700)
    browser = Live(RUNNER, "browser", folder, TICO_BROWSER_PATH=str(BROWSER), **real)
    try:
        started = browser.good("launch", root=str(folder / "browsers"), profile="alone")
        browser.good("open", profile="alone", url="https://example.test/in", sites=SITES)
        assert 'button "Go"' in browser.good("read", profile="alone")["text"]
        browser.finish()
        assert eventually(lambda: gone(started["pid"])), "the browser outlived its program"
    finally:
        browser.kill()

    relay = Live(RUNNER, "relay", folder, **real)
    try:
        lent = "fixture-standalone-token"
        fields = dict(attempt="alone", token=lent, key=MODEL_KEY, bot="demo", ttl_ms=60000, local=True)
        base = relay.good("gateway", upstream=f"http://127.0.0.1:{models.server_port}/v1", **fields)["base"]
        assert gateway(base, lent) == 200 and gateway(base, "another-token-altogether") == 401
        assert models.seen == [("/v1/chat/completions", "Bearer " + MODEL_KEY, "demo")]
        relay.good("revoke", attempt="alone")
        assert gateway(base, lent) != 200
        assert MODEL_KEY.encode() not in relay.finish()
    finally:
        relay.kill()
    check_full_relay(folder, models, real)
    models.seen.clear()


def check_full_relay(folder, models, real):
    """A relay without a free descriptor waits for one without using the processor."""
    limited = ["-c", 'ulimit -n 40; exec "$0" live "$1"', str(RUNNER)]
    spent = resource.getrusage(resource.RUSAGE_CHILDREN)
    relay = Live("/bin/sh", "relay", folder, **{**real, "command": limited})
    silent = socket.create_server(("127.0.0.1", 0))
    silent.settimeout(.5)
    held, upstream = [], None
    try:
        lent = "fixture-crowded-token"
        fields = dict(token=lent, key=MODEL_KEY, bot="demo", ttl_ms=60000, local=True)
        base = relay.good("gateway", upstream=f"http://127.0.0.1:{models.server_port}/v1", attempt="crowd", **fields)["base"]
        stuck = relay.good("gateway", upstream=f"http://127.0.0.1:{silent.getsockname()[1]}/v1", attempt="stuck", **fields)["base"]
        door = ("127.0.0.1", int(stuck.split(":")[2].split("/")[0]))
        # Idle callers take what is free until the relay hangs up on one.
        for _ in range(60):
            link = socket.create_connection(door, timeout=10)
            link.settimeout(.1)
            try:
                link.recv(1)
            except TimeoutError:
                held.append(link)
                continue
            except ConnectionError:
                pass
            link.close()
            break
        else:
            raise AssertionError("the relay never ran out of descriptors")
        # A call that finds too few for its upstream ends and leaves one more.
        # The first that gets through therefore takes the last.
        ask = (f"POST /{stuck.split('/', 3)[3]}/chat/completions HTTP/1.1\r\nHost: relay\r\n"
               f"Authorization: Bearer {lent}\r\nContent-Length: 2\r\n\r\n{{}}")
        while upstream is None:
            assert len(held) > 1, "no call reached the upstream"
            held[0].sendall(ask.encode())
            try:
                upstream = silent.accept()[0]
            except TimeoutError:
                held.pop(0).close()
        held.append(socket.create_connection(door, timeout=10))
        time.sleep(5)
        for link in held:
            link.close()
        assert eventually(lambda: gateway(base, lent) == 200), "the relay did not recover"
        relay.finish()
    finally:
        relay.kill()
        for link in [*held, silent, *([upstream] if upstream else [])]:
            link.close()
    now = resource.getrusage(resource.RUSAGE_CHILDREN)
    used = now.ru_utime + now.ru_stime - spent.ru_utime - spent.ru_stime
    assert used < 2, f"a relay without descriptors used {used:.1f} seconds of processor time in 5"


def gateway(base, token):
    """The status of one model call, or nothing when no one listens."""
    port, path = int(base.split(":")[2].split("/")[0]), "/" + base.split("/", 3)[3]
    link = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        link.request("POST", path + "/chat/completions", b"{}", {"Authorization": "Bearer " + token})
        return link.getresponse().status
    except (ConnectionError, http.client.HTTPException):
        return None
    finally:
        link.close()


def rows(root, what):
    path = root / "journal"
    found = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return [row for row in found if row["what"] == what]


def one(root, what):
    found = rows(root, what)
    assert len(found) == 1, (what, found, rows(root, "broken"))
    return found[0]


def pages(state, kind):
    path = state / "browsers/demo.log"
    found = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return [row for row in found if row["kind"] == kind]


def check_browsing(hub, state, wait):
    """The hub's browser commands reach a live browser and come back once each."""
    hub.browse("open", "open", args=dict(url="https://example.test/in"), sites=SITES)
    hub.browse("fill", "fill", args=dict(field="password"), value=PASSWORD, sites=SITES)
    hub.browse("read", "read", args={})
    # A login form that sends its password in the address shows it on the next page.
    hub.browse("next", "open", args=dict(url=f"https://example.test/in?word={PASSWORD}"), sites=SITES)
    # A person clicks on the picture of the page, so there is a point and no element.
    hub.browse("point", "input_click", args=dict(x=40, y=60.5))
    wait(lambda: len(hub.pages) == 5, 40, "browser reports")
    assert all(report["ok"] for report in hub.pages.values()), hub.pages
    assert hub.pages["open"]["url"] == "https://example.test/in" and 'button "Go"' in hub.pages["read"]["text"]
    assert [row["text"] for row in pages(state, "typed")] == [PASSWORD]
    assert [(row["type"], row["x"], row["y"]) for row in pages(state, "mouse")] == [
        (kind, 40, 60) for kind in ("mouseMoved", "mousePressed", "mouseReleased")]
    assert PASSWORD not in json.dumps(hub.pages)
    assert hub.pages["next"]["url"] == "https://example.test/[filled]"
    wait(lambda: any('"chrome": true' in beat and '"open": 1' in beat for beat in hub.beats), 40, "browser readiness")


def check_handover(root, hub, state, wait):
    """A file reaches a page's file field, and a login value this computer's clipboard."""
    data = bytes(range(256)) * 9000  # More than one line of the browser's own program may hold.
    known = len(hub.pages)
    hub.browse("attach", "upload", args=dict(ref="e4", name="../../etc/passwd", data=base64.b64encode(data).decode()))
    hub.browse("no-file", "upload", args=dict(ref="e2", name="a.txt", data="YWJj"))
    hub.browse("copy", "copy", args=dict(field="password"), value=COPIED)
    hub.browse("copy-none", "copy", args=dict(field="username"))
    wait(lambda: len(hub.pages) == known + 4, 60, "uploads and copies")
    assert hub.pages["attach"]["ok"] and hub.pages["copy"]["ok"], hub.pages
    assert (hub.pages["no-file"]["error"], hub.pages["copy-none"]["error"]) == ("no_field", "no_value"), hub.pages
    (path, digest), = pages(state, "attached")[0]["files"]
    assert Path(path).parent.parent == state / "browsers/demo/uploads" and Path(path).name == "passwd", path
    assert digest == hashlib.sha256(data).hexdigest()
    assert (root / "clipboard").read_text() == COPIED
    # What a person copies after it is theirs, and is not cleared.
    (root / "clipboard").write_text("a person's own")


def check_downloads(hub, wait):
    """A file the browser downloaded reaches the hub before the report that names it."""
    def ask(name, size, file=None):
        if file:
            hub.browse(name + "-page", "open", args=dict(url=f"https://example.test/files?name={file}&size={size}"), sites=SITES)
            hub.browse(name + "-click", "click", args=dict(ref="e2"))
        hub.browse(name, "download", args={})

    data = bytes(range(256)) * 4096
    known = set(hub.pages)
    hub.refusals.update(got=[503], unwanted=[413], broken=[400])
    ask("early", 0)
    ask("got", 700000, "report.csv")
    ask("again", 0)
    ask("empty", 0, f"{PASSWORD}.txt")
    ask("big", 50000001, "big.bin")
    ask("unwanted", 9, "nine.bin")
    ask("broken", 9, "nine.bin")
    wait(lambda: len(hub.pages) == len(known) + 17, 60, "download reports")
    refused = {name: row.get("error") for name, row in hub.pages.items() if name not in known and not row["ok"]}
    assert refused == dict(early="no_download", big="too_large", unwanted="too_large", broken="upload_failed"), hub.pages
    assert hub.files == dict(got=(["report.csv"], data[:700000]), again=(["report.csv"], data[:700000]),
                             empty=(["[redacted].txt"], b"")), {name: (row[0], len(row[1])) for name, row in hub.files.items()}
    assert hub.sent == ["got", "got", "again", "empty", "unwanted", "broken"], hub.sent
    assert hub.pages["got"]["text"] == "report.csv" and hub.pages["got"]["url"].startswith("https://example.test/files?")
    assert PASSWORD not in json.dumps(hub.pages) and "fetched-" not in json.dumps(hub.pages), hub.pages


def check_turn(root, hub, models, state, wait):
    wait(lambda: (root / "ready").exists() or rows(root, "broken"), 60, "the turn's own work")
    assert not rows(root, "broken"), rows(root, "broken")
    hub.speaking.clear()
    (root / "silent").touch()
    wait(lambda: (root / "measured").exists(), 90, "answers while the hub is silent")
    hub.speaking.set()
    (root / "speaking").touch()
    wait(lambda: hub.completions, 60, "the completion")

    start = one(root, "start")
    env = start["env"]
    assert start["marker"] == ATTEMPT and env["HUB_API_URL"] == hub.url
    assert Path(start["cwd"]) == root / "work/bot-demo", "a turn works in its bot's own folder"
    # Tools that ask nobody find what this bot was lent, and never the owner's own token.
    assert env.pop("GH_TOKEN") == env.pop("GITHUB_TOKEN") == GIT_TOKEN
    assert env["TICO_GITHUB_BOT"] == "demo" and env["TICO_TURN_PATH"] == env["PATH"]
    assert env["TICO_GITHUB_REPOSITORY"] == "Acme/One" and "TICO_GITHUB_OTHER_TOKEN" not in env, env
    # The turn starts with no other secret it can ask for.
    shown = json.dumps(start | {"marker": ""})
    for secret in (ATTEMPT, RUNNER_TOKEN, MODEL_KEY, GIT_TOKEN, GH_TOKEN, "operator-gh-token", PASSWORD):
        assert secret not in shown, secret

    git = one(root, "git")
    assert git["code"] == 0 and git["password"] == GIT_TOKEN, git
    denied = one(root, "denied")
    assert denied["code"] and not denied["password"] and "not in this bot's repositories" in denied["said"], denied
    command, left = one(root, "gh"), one(root, "gh-exit")
    assert command["argv"] == ["pr", "list", "-R", "acme/two"] and command["token"] == GH_TOKEN
    assert left["code"] == 0 and left["out"] == "no pull requests\n", left
    if sys.platform == "darwin":
        # A login shell reads the person's settings, which put their own gh first, and still finds the turn's.
        shim = Path(env["TICO_CRED_SOCKET"]).parent / "bin/gh"
        assert one(root, "login-shell")["out"] == [str(shim), "read"], one(root, "login-shell")

    tools = one(root, "tools")
    assert tools["server"] == "tico" and "tico_team_show" in tools["tools"] and tools["code"] == 0, tools
    assert tools["chart"]["structuredContent"]["name"] == "Fixture Team" and not tools["chart"]["isError"]
    assert set(hub.tool_calls) == {"me", "org?team=R%26D"}

    # The turn's model key is its own, and the real one is added on the way.
    lent, base = env["TICOAI_GATEWAY_KEY"], env["TICOAI_GATEWAY_URL"]
    assert base.startswith("http://127.0.0.1:") and base.endswith("/gateway")
    assert one(root, "model")["body"] == {"model": "yes"}
    assert models.seen == [("/v1/chat/completions", "Bearer " + MODEL_KEY, "demo")]

    # A silent hub may cost one connection's wait. It never stops the loop.
    quiet = rows(root, "quiet-git")
    assert len(quiet) == ASKS and all(row["password"] == GIT_TOKEN for row in quiet), quiet
    times = sorted(row["seconds"] for row in quiet)
    assert times[ASKS // 2] < 2 and times[-1] < 10, times
    # A turn asks without a purpose, and so does check health, once, whenever it is due.
    plain = [ask for ask in hub.git_asks if ask == dict(bot="demo")]
    named = [ask for ask in hub.git_asks if ask != dict(bot="demo")]
    assert named == [dict(bot="demo", purpose="git")] and 1 <= len(plain) <= 2, f"one answer serves every question: {hub.git_asks}"

    assert hub.completions["t1"]["outcome"] == "completed", hub.completions
    wire = json.dumps([hub.events, hub.completions])
    assert "the turn is over" in wire and lent not in wire and MODEL_KEY not in wire and GIT_TOKEN not in wire

    # The end of the turn ends what it was lent, while the runner goes on.
    wait(lambda: gateway(base, lent) != 200, 20, "the end of the model lease")
    asked = subprocess.run([RUNNER, "git-credential", "--socket", env["TICO_CRED_SOCKET"], "--bot", "demo", "get"],
                           input="protocol=https\nhost=github.com\npath=acme/one.git\n\n", capture_output=True, text=True,
                           env=environment(root, HUB_TOKEN=ATTEMPT) | {"GH_TOKEN": ""}, timeout=30)
    assert GIT_TOKEN not in asked.stdout and "quit=true" in asked.stdout, asked
    return lent


def check_maps(root, hub, wait):
    """Two ordinary turns share a warm process. Only the hub grant changes."""
    for attempt in ("t2", "t3"):
        with hub.guard:
            hub.turns.append(dict(id=attempt, bot="demo", token=attempt + "-attempt-token",
                                  lease_seconds=120, credential_vault=True,
                                  config=dict(runtime="pi", harness="pi"),
                                  conversation=dict(id="maps-room", root_id="maps-room", kind="chat"),
                                  message=dict(id="m-" + attempt, conversation_id="maps-room",
                                               from_actor="human:fixture", body="lookup-" + attempt)))
        wait(lambda: attempt in hub.completions or rows(root, "broken"), 60, "maps " + attempt)
        assert not rows(root, "broken"), rows(root, "broken")
        result = hub.completions[attempt]
        assert result["outcome"] == "completed" and result["text"] == "found " + attempt, result
        if attempt == "t2":
            first = one(root, "maps")
            # Revoking a per-tool lease closes its listener entirely.
            try:
                status, _ = maps_call(first["url"], first["key"], "between")
            except ConnectionRefusedError:
                pass
            else:
                assert status in (401, 503), status
            assert hub.maps_calls == [("t2", maps_grant("t2")["value"])], "idle request reached the hub"
    first, second = rows(root, "maps")
    assert [first["label"], second["label"]] == ["t2", "t3"]
    for field in ("pid", "url", "key"):
        assert first[field] == second[field], "warm tool changed " + field
    assert hub.maps_calls == [(a, maps_grant(a)["value"]) for a in ("t2", "t3")], "wrong grant or duplicate call"


class Release(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        data = self.server.files[self.path]
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def update(root, config, installed):
    """Replace the installed binary with a release of the same version."""
    version = subprocess.run([RUNNER, "--version"], cwd=root, env=environment(root), capture_output=True, text=True,
                             check=True, timeout=20).stdout.split()[1]
    system = "macos" if sys.platform == "darwin" else "linux"
    asset = f"tico-runner-{system}-{'arm64' if platform.machine() in ('arm64', 'aarch64') else 'x86_64'}.gz"
    packed = gzip.compress(RUNNER.read_bytes(), 1)
    before = installed.stat().st_ino
    source = Quiet(Release)
    source.files = {f"/download/v{version}/{asset}": packed, f"/download/v{version}/tico-runner-SHA256SUMS":
                    f"{hashlib.sha256(packed).hexdigest()}  {asset}\n".encode()}
    with serving(source):
        done = subprocess.run([installed, "--config", config, "update", "--target", version, "--apply", "--releases",
                               f"http://127.0.0.1:{source.server_port}"], cwd=root, env=environment(root),
                              capture_output=True, text=True, timeout=120)
    assert done.returncode == 0 and json.loads(done.stdout)["applied"] is True, done.stderr
    # It waits for the next start, which tries it. What a kept one does to a runner that still works is done here.
    assert installed.stat().st_ino == before
    staged, = (entry for entry in installed.parent.iterdir() if entry != installed)
    shutil.copy2(staged, root / "kept")
    os.replace(root / "kept", installed)
    assert installed.stat().st_ino != before


# Some service managers and shells start their programs with this signal ignored.
IGNORING = ("import os, signal, sys; signal.signal(signal.SIGCHLD, signal.SIG_IGN); "
            "os.execv(sys.argv[1], sys.argv[1:])")


def check_run(root, hub, models, config, trusted):
    state = config.parent / "state-live-1"
    output = root / "run.log"
    env = environment(root, TICO_CA_BUNDLE=str(trusted), TICO_BROWSER_PATH=str(BROWSER))
    installed = root / "app/tico-runner"
    installed.parent.mkdir()
    shutil.copy(RUNNER, installed)
    stray = []
    with output.open("w") as log:
        process = subprocess.Popen([sys.executable, "-c", IGNORING, installed, "--config", config, "run"],
                                   cwd=root, env=env, stdout=log, stderr=log)

    def wait(check, seconds, what):
        end = time.monotonic() + seconds
        while not check():
            seen = (what, output.read_text()[-2000:], hub.errors, rows(root, "broken"), hub.completions)
            assert process.poll() is None, (process.returncode, seen)
            assert time.monotonic() < end, seen
            time.sleep(.05)

    try:
        wait(lambda: (state / "disk-space.json").exists(), 40, "the disk probe")
        space = json.loads((state / "disk-space.json").read_text())
        assert 0 < space["free"] <= space["total"] and space["level"] != "unknown" and space["cleaning"] is True
        # Nobody restarts this runner after the update, so it goes on without
        # the file it was started from. All that follows still has to work.
        update(root, config, installed)
        check_browsing(hub, state, wait)
        check_handover(root, hub, state, wait)
        check_downloads(hub, wait)

        hub.grant = dict(credentials=[
            dict(id=1, name="Models", env="TICOAI_GATEWAY_KEY", value=MODEL_KEY),
            dict(id=2, name="Models address", env="TICOAI_GATEWAY_URL",
                 value=f"http://127.0.0.1:{models.server_port}/v1"),
            maps_grant("t1")])
        with hub.guard:
            hub.turns.append(dict(id="t1", bot="demo", token=ATTEMPT, lease_seconds=120, credential_vault=True,
                                  config=dict(runtime="pi", harness="pi"),
                                  message=dict(body="hello", conversation_id="t1")))
        lent = check_turn(root, hub, models, state, wait)

        stray = [one(root, "stray")["pid"]]
        if sys.platform == "linux":
            # macOS hides the environment of its own programs, and with it the mark.
            wait(lambda: gone(stray[0]), 40, "the sweep after the turn")
            wait(lambda: "that a finished turn left running" in output.read_text(), 10, "the note about the sweep")
        else:
            print("NOT CHECKED here: the sweep of a program a turn left behind", flush=True)

        check_maps(root, hub, wait)
        wait(lambda: any(row["reads"] for row in rows(root, "clipboard")), 60, "a look at the clipboard after thirty seconds")
        assert (root / "clipboard").read_text() == "a person's own"
        hub.browse("copy-again", "copy", args=dict(field="password"), value=COPIED)
        wait(lambda: "copy-again" in hub.pages, 40, "the second copy")
        assert (root / "clipboard").read_text() == COPIED

        # The browser is still open, so stopping has to end it too.
        browser = pages(state, "start")[-1]["pid"]
        assert not gone(browser)
        process.send_signal(signal.SIGTERM)
        assert process.wait(40) == 0, output.read_text()[-2000:]
        assert eventually(lambda: gone(browser)), "a browser outlived the runner"
        assert pages(state, "closed"), "the browser was not asked to close"
        assert not (root / "clipboard").read_text(), "a login value was left on the clipboard"
        assert not (state / "browsers/demo/uploads").exists(), "an uploaded file outlived its session"
        said = output.read_text()
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
        for pid in stray or [row["pid"] for row in rows(root, "stray")]:
            if not gone(pid):
                os.kill(pid, signal.SIGKILL)

    assert hub.offered == OFFERED, hub.offered
    ready = json.loads(hub.beats[-1])["readiness"]
    assert {name: row["installed"] for name, row in ready["runtimes"].items() if row["installed"]} == {"pi": True}, ready
    told = [json.loads(beat).get("agent_instructions", {}).get("demo") for beat in hub.beats]
    assert (root / "work/bot-demo/AGENTS.md").read_text() in told and "" not in told, told
    initial = one(root, "start")["env"]
    assert re.fullmatch(r"http://127\.0\.0\.1:\d+" + MAPS_PATH, initial["TICO_TOOL_MAPS_URL"])
    assert maps_grant("t1")["value"] not in json.dumps(initial)
    assert ready["bots"]["demo"]["ready"] and ready["bots"]["demo"]["repository_present"], ready
    assert not hub.strange, sorted(hub.strange)
    kept = said.encode() + b"\n".join(path.read_bytes() for path in state.rglob("*") if path.is_file())
    for secret in (ATTEMPT, RUNNER_TOKEN, MODEL_KEY, GIT_TOKEN, GH_TOKEN, lent,
                   *(maps_grant(a)["value"] for a in ("t1", "t2", "t3"))):
        assert secret.encode() not in kept, secret
    assert PASSWORD not in said
    assert not Path(one(root, "start")["env"]["TICO_CRED_SOCKET"]).exists(), "the credential socket was left behind"
    assert not Path(one(root, "start")["env"]["TICO_CRED_SOCKET"]).parent.exists(), "the desk's folder was left behind"


def main():
    with tempfile.TemporaryDirectory(prefix="runner-e2e-") as scratch:
        root = Path(scratch).resolve()
        for name in ("bin", "work/secrets", "work/bot-demo"):
            (root / name).mkdir(parents=True)
        (root / "work/bot-demo/AGENTS.md").write_text("# Demo\n")
        for name in ("pi", "gh", "pbcopy", "pbpaste", "xclip"):
            shutil.copy(__file__, root / "bin" / name)
            (root / "bin" / name).chmod(0o700)
        (root / "own").mkdir()
        shutil.copy(root / "bin/gh", root / "own/gh")
        (root / ".zprofile").write_text(f'export OWN_SETTING=read PATH="{root}/own:$PATH"\n')
        context, trusted = authority(root)
        models = Quiet(Models)
        models.seen = []
        with serving(models), serving(Hub(context)) as hub:
            config = enroll(root, hub, trusted)
            print("PASS enrollment under a private authority", flush=True)
            check_live_commands(root, models)
            print("PASS live browser and live relay from the runner binary", flush=True)
            check_run(root, hub, models, config, trusted)
            print("PASS real turns after an update with Git, gh, model, warm tool relay, browser, disk and shutdown", flush=True)


main()
