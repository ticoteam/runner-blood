#!/usr/bin/python3 -B
"""Real registration and local listener, synthetic hub, plan, exit and providers.
No request goes beyond the temporary directory's loopback peers.
"""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import shutil
import sys
import threading
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
NAME = Path(sys.argv[0]).name
HOME = Path(sys.argv[0]).resolve().parent.parent


def tell(**payload):
    print(json.dumps(payload), flush=True)


def ask(base, bearer, path):
    address = urlsplit(base)
    assert address.scheme == "http" and address.hostname == "127.0.0.1" and address.port
    request = HTTPConnection("127.0.0.1", address.port, timeout=15)
    try:
        request.request("POST", path, b'{"prompt":"fixture"}',
                        {"Content-Type": "application/json", "Authorization": "Bearer " + bearer,
                         "X-Private": "private-test", "Cookie": "do-not-forward"})
        reply = request.getresponse()
        assert reply.status == 200, (reply.status, reply.read())
        return reply.read().decode()
    finally:
        request.close()


def claude():
    session = sys.argv[sys.argv.index("--session-id") + 1]
    assert os.environ["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"
    assert "ANTHROPIC_API_KEY" not in os.environ
    config = Path(os.environ["CLAUDE_CONFIG_DIR"])
    assert (config / "projects").is_symlink() and not (config / ".credentials.json").exists()
    for line in sys.stdin:
        frame = json.loads(line)
        if frame["type"] == "control_request":
            tell(type="control_response", response=dict(subtype="success", request_id=frame["request_id"], response={}))
        if frame["type"] != "user":
            continue
        tell(type="system", subtype="init", session_id=session)
        tell(type="user", uuid=frame.get("uuid"), message=frame["message"], isReplay=True, session_id=session)
        text = ask(os.environ["ANTHROPIC_BASE_URL"], os.environ["CLAUDE_CODE_OAUTH_TOKEN"], "/v1/messages?beta=true")
        tell(type="assistant", message=dict(id="m", model="claude-opus-5-6", content=[dict(type="text", text=text)]))
        tell(type="result", subtype="success", stop_reason="end_turn", result=text, usage=dict(input_tokens=2, output_tokens=1))


def codex():
    assert "OPENAI_API_KEY" not in os.environ and 'model_provider="tico_exit"' in sys.argv
    config = Path(os.environ["CODEX_HOME"])
    assert (config / "sessions").is_symlink() and not (config / "auth.json").exists()
    settings = (config / "config.toml").read_text()
    base, = re.findall(r'base_url="(http://127\.0\.0\.1:\d+)/backend-api/codex"', settings)
    assert "supports_websockets=false" in settings and "features.enable_request_compression=false" in settings
    for line in sys.stdin:
        frame = json.loads(line)
        method = frame.get("method")
        if "id" not in frame or not method:
            continue
        reply = {}
        if method == "account/login/start":
            assert frame["params"]["chatgptAccountId"] == "tico-exit"
            bearer = frame["params"]["accessToken"]
            assert bearer not in settings
            reply = dict(type="chatgptAuthTokens")
        elif method == "thread/start":
            assert frame["params"]["modelProvider"] == "tico_exit"
            reply = dict(thread=dict(id="thread-real", modelProvider="tico_exit"))
        elif method == "turn/start":
            reply = dict(turn=dict(id="turn-real"))
        tell(id=frame["id"], result=reply)
        if method != "turn/start":
            continue
        tell(method="turn/started", params=dict(threadId="thread-real", turn=dict(id="turn-real")))
        text = ask(base, bearer, "/backend-api/codex/responses")
        item = dict(type="agentMessage", phase="final_answer", id="answer", text=text)
        tell(method="item/completed", params=dict(threadId="thread-real", turnId="turn-real", item=item))
        tell(method="turn/completed", params=dict(threadId="thread-real", turn=dict(id="turn-real", status="completed")))


if NAME in {"claude", "codex"}:
    if sys.argv[1:] == ["--version"]:
        print("codex-cli 0.170.0" if NAME == "codex" else "2.1.200 (Claude Code)")
    elif "HUB_TOKEN" in os.environ:
        assert "127.0.0.1" in os.environ["NO_PROXY"]
        (claude if NAME == "claude" else codex)()
    else:
        plain = HOME / "plain/bin" / NAME
        os.execv(plain, [str(plain), *sys.argv[1:]])
    raise SystemExit


from full_real_scheduler import Patient, attempt, base, fixture  # noqa: E402
from real_browser_exit import frame, send, upgrade  # noqa: E402


class Exit(Patient):
    def do_GET(self):
        root = "/api/v2/runners/me/browser-exit/tunnels/"
        if not self.path.startswith(root):
            return super().do_GET()
        assert not self.headers.get("Authorization")
        session, ticket = self.path[len(root):].split("/ws?ticket=")
        assert ticket == f"{int(session):064x}"
        self.protocol_version = "HTTP/1.1"
        upgrade(self)
        send(self, 129, b'{"ok":true}')
        wire = bytearray()
        while True:
            kind, payload = frame(self)
            assert kind == 130
            if not payload:
                break
            wire.extend(payload)
        header, body = wire.split(b"\r\n\r\n", 1)
        assert body == b'{"prompt":"fixture"}'
        name = self.server.routes[session]
        expected = (b"POST /v1/messages?beta=true HTTP/1.1\r\nHost: api.anthropic.com" if name == "claude"
                    else b"POST /backend-api/codex/responses HTTP/1.1\r\nHost: chatgpt.com")
        assert header == expected + b"\r\nContent-Length: 20\r\ncontent-type: application/json", name
        self.server.served.add(name)
        send(self, 130, b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nConnection: close\r\n\r\n")
        send(self, 130, b"5\r\nhello\r\n")
        send(self, 130, b"0\r\n\r\n")


def run():
    with fixture() as hub:
        hub.RequestHandlerClass = Exit
        hub.routes, hub.served = {}, set()
        original = hub.answer

        def route(path, body, token, key):
            if path == "runners/me/browser-exit/tunnels":
                assert token == base.RUNNER_TOKEN and body["kind"] == "model" and body["generation"] == 9
                session = str(len(hub.routes) + 1)
                hub.routes[session] = body["attempt_id"]
                return 200, dict(tunnel_id=session, ticket=f"{int(session):064x}")
            return original(path, body, token, key)

        hub.answer = route
        for name, harness in (("claude", "claude-code"), ("codex", "codex")):
            program = hub.root / "bin" / name
            shutil.copy(__file__, program)
            program.chmod(0o700)
            row = attempt(hub, name, harness, "model")
            row["subscriptions"] = [dict(id=f"plan-{name}", runtime=name, name="Demo", revision=2, kind=name + "_login",
                                         billing="subscription", source="agent", delivery="model_exit", exit_generation=9)]
            hub.turns.append(row)
        log = base.runs(hub, lambda: len(hub.completions) == 2, 75)
        assert hub.served == {"claude", "codex"} and len(hub.routes) == 2, (hub.served, hub.completions, log[-2000:])
        for row in hub.completions.values():
            assert row["outcome"] == "completed" and "hello" in row["text"], row
        assert not hub.live and not list((hub.state / "real-turns").glob("*/model-*"))
        assert "granted-claude-token" not in log and "lent-access" not in log



TICKET = "3" * 64


class PlanOwner(Patient):
    def do_GET(self):
        root = "/api/v2/runners/me/browser-exit/"
        # Patient also dispatches POST through do_GET. Ticket redemption
        # must reach hub.answer before the owner can acknowledge the tunnel.
        if self.command != "GET" or not self.path.startswith(root):
            return super().do_GET()
        self.protocol_version = "HTTP/1.1"
        self.connection.settimeout(20)
        if self.path == root + "ws":
            assert self.headers["Authorization"] == "Bearer " + base.RUNNER_TOKEN
            assert self.headers["x-tico-exit-kind"] == "model"
            upgrade(self)
            command = dict(op="open", kind="model", id="m", ticket=TICKET)
            send(self, 129, json.dumps(command).encode())
            self.server.done.wait(25)
            return
        assert self.path == root + "tunnels/m/exit?ticket=" + TICKET
        assert not self.headers.get("Authorization")
        upgrade(self)
        kind, message = frame(self)
        assert kind == 129 and json.loads(message) == {"ok": True}
        # No valid request or terminal frame can reach an external provider.
        send(self, 130, b"POST /v1/messages HTTP/1.1\r\nHost: wrong.invalid\r\nContent-Length: 1\r\n\r\nXX")
        kind, message = frame(self)
        assert kind == 129 and json.loads(message) == {"ok": False, "error": "model_exit_bad_request"}
        assert frame(self) == (136, b"")
        self.server.done.set()


def owner():
    with fixture(claim_work=False) as hub:
        hub.RequestHandlerClass = PlanOwner
        hub.done = threading.Event()
        redeemed = []
        original = hub.answer

        def route(path, body, token, key):
            if path == "runners/me/browser-exit/tunnels/redeem":
                assert token == base.RUNNER_TOKEN and body == dict(tunnel_id="m", ticket=TICKET)
                redeemed.append(body["tunnel_id"])
                return 200, dict(provider="claude", access_token="fixture-owner-only")
            status, reply = original(path, body, token, key)
            if path == "runners/heartbeat":
                reply["model_exit"] = True
            return status, reply

        hub.answer = route
        log = base.runs(hub, hub.done.is_set)
        assert redeemed == ["m"]
        base.absent(hub, log, "fixture-owner-only", TICKET)


if __name__ == "__main__":
    owner()
    run()
    print("Claude and Codex reached the selected model exit through separate loopback listeners")
