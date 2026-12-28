#!/usr/bin/python3
"""One inherited model request. Every frame and authorization value is synthetic."""
import base64
import hashlib
import json
import os
from pathlib import Path
import socket
import sys

sys.dont_write_bytecode = True
BAD = {"auth", "duplicate", "framing", "host", "path", "huge", "encoding"}
FAULTS = {"cut", "offline", "stale"}
GOOD = {"stream", "empty", "codex"}
PART = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\nok\r\n"
END = b"0\r\n\r\n"
EMPTY = b"HTTP/1.1 204 No Content\r\n\r\n"


def request(case, canonical=False):
    codex = case == "codex"
    path = "/backend-api/codex/responses" if codex else "/v1/messages?beta=true"
    if case == "count":
        path = "/v1/messages/count_tokens"
    body = bytes(range(256)) * (513 if case == "stream" else 1)
    if canonical:
        host = "chatgpt.com" if codex else "api.anthropic.com"
        headers = "content-type: application/json\r\n"
        headers += "openai-beta: fake\r\n" if codex else "anthropic-version: fake\r\n"
    else:
        host = "127.0.0.1:123"
        headers = ("Cookie: omit\r\nX-Unrelated: omit\r\nAuthorization: Bearer synthetic\r\n"
                   "OpenAI-Beta: fake\r\nAnthropic-Version: fake\r\nContent-Type: application/json\r\n")
        headers += {"duplicate": "Host: 127.0.0.1:123\r\n", "framing": "Transfer-Encoding: chunked\r\n",
                    "encoding": "Content-Encoding: gzip\r\n"}.get(case, "")
        if case == "auth":
            headers = headers.replace("synthetic", "other-fixture")
        if case == "host":
            host = "other.invalid"
        if case == "path":
            path = "/not-allowed"
    length = 33554433 if case == "huge" else len(body)
    return (f"POST {path} HTTP/1.1\r\nHost: {host}\r\nContent-Length: {length}\r\n{headers}\r\n").encode() + body


def exchange(case):
    assert "TICO_FIXTURE_HOME" not in os.environ and "TICO_SYNTHETIC_BROWSER_FD" not in os.environ
    with socket.socket(fileno=int(os.environ["TICO_SYNTHETIC_MODEL_FD"])) as peer:
        peer.settimeout(10)
        wire = request(case)
        peer.sendall(wire[:10])
        peer.sendall(wire[10:])
        with peer.makefile("rb") as stream:
            reply = stream.read()
    if case in GOOD or case in ("cut", "count", "survived"):
        expected = EMPTY if case == "empty" else PART + (END if case in GOOD else b"")
        assert reply == expected
    else:
        status = 400 if case in BAD else 502
        head, body = reply.split(b"\r\n\r\n")
        assert head.startswith(f"HTTP/1.1 {status} ".encode())
        code = "bad_request" if case in BAD else case
        assert json.loads(body) == {"error": {"code": "model_exit_" + code}}
    Path("exchange-ok").touch()


def child():
    assert os.environ["TICO_SYNTHETIC"] == "1" and Path(".synthetic").is_file()
    case = Path("model-case").read_text()

    def send(**kw):
        print(json.dumps(kw), flush=True)

    if sys.argv[1] == "codex":
        thread, turn = "synthetic-thread", "synthetic-turn"
        for line in sys.stdin:
            row = json.loads(line)
            method = row["method"]
            if method == "initialized":
                continue
            if method == "turn/start":
                send(id=row["id"], result={"turn": {"id": turn}})
                send(method="turn/started", params={"threadId": thread, "turn": {"id": turn}})
                exchange(case)
                send(method="item/completed", params={"threadId": thread, "turnId": turn,
                     "item": {"type": "agentMessage", "id": "answer", "text": "done", "phase": "final_answer"}})
                send(method="turn/completed", params={"threadId": thread, "turn": {"id": turn, "status": "completed"}})
                break
            send(id=row["id"], result={"thread": {"id": thread}} if method == "thread/start" else {})
    else:
        assert sys.argv[1] == "claude-code"
        frame = json.loads(sys.stdin.readline())
        thread = sys.argv[sys.argv.index("--session-id") + 1]
        send(type="system", subtype="init", session_id=thread)
        send(type="user", uuid=frame["uuid"], message=frame["message"], session_id=thread, isReplay=True)
        if case == "offline":
            send(type="assistant", message={"id": "tool", "content": [
                dict(type="tool_use", id="action", name="Bash", input={"command": "true"})]})
            send(type="user", message={"content": [
                dict(type="tool_result", tool_use_id="action", content="fixture action complete")]})
        exchange(case)
        if case in GOOD or case == "survived":
            send(type="assistant", message={"id": "reply", "content": [{"type": "text", "text": "done"}]})
            send(type="result", result="done", subtype="success", stop_reason="end_turn")
        else:
            send(type="result", subtype="error_during_execution", is_error=True, result="fixture failure")
    sys.stdin.read()


if Path(__file__).name == "fake-provider":
    child()
    sys.exit()

import integration  # noqa: E402
from browser_endpoint import binary, receive  # noqa: E402


def exercise(case):
    integration.FAKE = Path(__file__)
    with integration.fixture([case]) as hub:
        (hub.root / "model-case").write_text(case)
        path = hub.root / "runner.json"
        config = json.loads(path.read_text())
        config["synthetic"] = {"model_channel": case != "disabled"}
        path.write_text(json.dumps(config))
        runtime = "codex" if case == "codex" else "claude"
        original = hub.handle
        grants, opened, uploaded, starts = [], [], [], []
        goal = dict(id="g1", status="active", objective="Save the fixture receipt", updated_at="rev1")
        ticket = "a" * 64

        class Peer(integration.API):
            def do_GET(self):
                prefix = "/api/v2/runners/me/browser-exit/tunnels/fixture/ws"
                if not self.path.startswith(prefix):
                    return super().do_GET()
                assert self.path == prefix + "?ticket=" + ticket and self.headers.get("Authorization") is None
                opened.append(case)
                self.connection.settimeout(10)
                challenge = self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
                proof = base64.b64encode(hashlib.sha1(challenge.encode()).digest())
                status = b'{"ok":true}' if case != "stale" else b'{"error":"model_exit_stale"}'
                self.wfile.write(b"HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\n"
                                 b"Upgrade: websocket\r\nSec-WebSocket-Accept: " + proof + b"\r\n\r\n"
                                 + b"\x89\x01p\x8a\x00" + bytes([129, len(status)]) + status)
                assert receive(self) == (138, b"p")
                if case == "stale":
                    return
                data = bytearray()
                while True:
                    code, raw = self.rfile.read(2)
                    assert code == 130 and raw >= 128
                    size = raw - 128
                    if size >= 126:
                        size = int.from_bytes(self.rfile.read(8 if size == 127 else 2), "big")
                    assert size <= 65536
                    mask = self.rfile.read(4)
                    assert len(mask) == 4
                    if not size:
                        break
                    chunk = self.rfile.read(size)
                    assert len(chunk) == size
                    data.extend(c ^ mask[i % 4] for i, c in enumerate(chunk))
                assert data == request(case, True), "unexpected model wire bytes"
                uploaded.append(case)
                if case == "redirect":
                    text = b'{"error":"model_exit_redirect"}'
                    self.wfile.write(bytes([129, len(text)]) + text)
                elif case == "empty":
                    self.wfile.write(binary(EMPTY))
                else:
                    self.wfile.write(binary(PART) + (binary(END) if case in GOOD else b"\x88\x00"))

        def handle(route, data, key):
            if route == "attempts/a1/started":
                starts.append(case)
            if route == "attempts/a1/goal":
                return 200, {"goal": goal}
            if route == "runners/me/browser-exit/tunnels":
                assert key and "a1" in hub.starts and data == dict(kind="model", attempt_id="a1", generation=5)
                grants.append(case)
                if case == "offline":
                    return 503, {"code": "model_exit_offline"}
                return 200, dict(tunnel_id="fixture", ticket=ticket)
            status, reply = original(route, data, key)
            if route == "jobs/claim" and reply["attempt"]:
                plan = dict(id="plan", runtime=runtime, delivery="model_exit", exit_generation=5)
                if case == "offline":
                    plan.update(kind="claude_token", billing="subscription", source="agent", revision=1)
                    reply["attempt"]["chat_goal"] = goal
                if case == "unsafe":
                    plan["value"] = "refuse"
                harness = "codex" if runtime == "codex" else "claude-code"
                reply["attempt"].update(config=dict(harness=harness, runtime=runtime), subscriptions=[plan])
            return status, reply

        hub.RequestHandlerClass = Peer
        hub.handle = handle
        integration.run(hub)
        refused = case in ("disabled", "unsafe")
        assert (hub.root / "exchange-ok").exists() == (not refused), case
        grant = not refused and case not in BAD
        assert grants == ([case] if grant else []), case
        assert opened == ([case] if grant and case != "offline" else []), case
        assert uploaded == ([case] if grant and case not in ("offline", "stale") else []), case
        if case == "offline":
            assert starts == [case]
            events = list(hub.events["a1"].values())
            assert any(e["kind"] == "tool" and e["payload"].get("status") == "completed" for e in events)
            assert not any(e["kind"] == "goal" and e["payload"].get("status") == "stopped" for e in events)
        result = hub.completions["a1"]
        outcome = "interrupted" if case in FAULTS else "completed" if case in GOOD or case == "survived" else "failed"
        assert result["outcome"] == outcome and bool(result.get("yielded")) == (case in FAULTS), case
        notices = [e["payload"]["yielded"] for e in hub.events["a1"].values() if e["payload"].get("yielded")]
        assert notices == (["The plan exit connection was interrupted"] if case in FAULTS else []), case
        print("PASS managed model exchange", case, flush=True)


for scenario in ("stream", "empty", "codex", "cut", "count", "survived", "offline", "stale", "redirect",
                 *sorted(BAD), "disabled", "unsafe"):
    exercise(scenario)
