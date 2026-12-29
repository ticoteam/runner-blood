#!/usr/bin/python3
"""One inherited browser connection and a trusted synthetic loopback hub."""
import base64
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
from threading import Event

sys.dont_write_bytecode = True
CLIENT = bytes(range(256)) * 41
SERVER = bytes(reversed(range(256))) * 39
PLAIN = b"HTTP/1.1 200 OK\r\nContent-Length: 4\r\n\r\npass"


def child():
    assert os.environ["TICO_SYNTHETIC"] == "1"
    frame = json.loads(sys.stdin.readline())
    case = frame["message"]
    print(json.dumps(dict(type="response", id=frame["id"], success=True, command="prompt")), flush=True)
    if case == "parallel":
        assert "TICO_SYNTHETIC_BROWSER_FD" not in os.environ
    else:
        with socket.socket(fileno=int(os.environ["TICO_SYNTHETIC_BROWSER_FD"])) as local:
            local.settimeout(8)
            request = b"CONNECT fixture.invalid:443 HTTP/1.1\r\nHost: fixture.invalid:443\r\n\r\n"
            if case == "plain":
                request = (b"GET http://FIXTURE.invalid/a?b=1 HTTP/1.1\r\nHost: fixture.invalid\r\n"
                           b"Proxy-Connection: keep-alive\r\nConnection: keep-alive\r\nAccept: */*\r\n\r\n")
            elif case == "port":
                request = request.replace(b":443", b":22")
            elif case == "host":
                request = request.replace(b"fixture.invalid", b"another.invalid")
            elif case == "headers":
                request = request[:-2] + b"Cookie: blocked\r\n\r\n"
            local.sendall(request[:9])
            local.sendall(request[9:] + (CLIENT[:100] if case == "connect" else b""))
            with local.makefile("rb") as stream:
                if case == "connect":
                    assert stream.readline() == b"HTTP/1.1 200 Connection Established\r\n"
                    assert stream.readline() == b"\r\n"
                    local.sendall(CLIENT[100:])
                    assert stream.read() == SERVER
                elif case == "plain":
                    assert stream.read() == PLAIN
                else:
                    answer = stream.read()
                    if case in ("offline", "refused"):
                        assert answer.startswith(b"HTTP/1.1 502 ") and b"test-exit" in answer
                    else:
                        code = b"400" if case == "headers" else b"403"
                        assert answer.startswith(b"HTTP/1.1 " + code + b" ")
    print(json.dumps(dict(type="message_end", message={"role": "assistant",
                                                        "content": [{"type": "text", "text": case}]})))
    print(json.dumps(dict(type="agent_settled")), flush=True)
    sys.stdin.read()


if Path(__file__).name == "fake-provider":
    child()
    sys.exit(0)

import integration  # noqa: E402


def receive(peer):
    code, size = peer.rfile.read(2)
    assert 128 <= size <= 254
    size = size - 128 if size < 254 else int.from_bytes(peer.rfile.read(2), "big")
    mask = peer.rfile.read(4)
    payload = peer.rfile.read(size)
    assert len(payload) == size
    return code, bytes(c ^ mask[i % 4] for i, c in enumerate(payload))


def binary(payload):
    if len(payload) > 125:
        return b"\x82\x7e" + len(payload).to_bytes(2, "big") + payload
    return bytes([130, len(payload)]) + payload


def exercise(case):
    integration.FAKE = Path(__file__)
    with integration.fixture([case, "parallel"]) as hub:
        original = hub.handle
        grants, joined = [], []
        other = Event()
        ticket = "5" * 64

        class Peer(integration.API):
            def do_GET(self):
                prefix = "/api/v2/runners/me/browser-exit/tunnels/fixture/ws"
                if not self.path.startswith(prefix):
                    return super().do_GET()
                assert self.path == prefix + "?ticket=" + ticket
                assert self.headers.get("Authorization") is None
                self.connection.settimeout(8)
                challenge = self.headers["Sec-WebSocket-Key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
                proof = base64.b64encode(hashlib.sha1(challenge.encode()).digest())
                self.wfile.write(b"HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\n"
                                 b"Upgrade: websocket\r\nSec-WebSocket-Accept: " + proof + b"\r\n\r\n"
                                 b"\x89\x01p\x8a\x00")
                assert receive(self) == (138, b"p")
                if case == "refused":
                    self.wfile.write(b'\x81\x0c{"ok":false}')
                    joined.append(case)
                    return
                self.wfile.write(b'\x81\x0b{"ok":true}')
                expected = (b"GET /a?b=1 HTTP/1.1\r\nHost: fixture.invalid\r\nAccept: */*\r\n"
                            b"Connection: close\r\n\r\n") if case == "plain" else CLIENT
                data = bytearray()
                while len(data) < len(expected):
                    code, chunk = receive(self)
                    assert code == 130 and chunk
                    data.extend(chunk)
                assert data == expected
                answer = PLAIN if case == "plain" else SERVER
                frames = binary(answer[:5]) + b"\x89\x02ok" + binary(answer[5:]) + b"\x88\x00"
                self.wfile.write(frames[:3])
                self.wfile.write(frames[3:])
                assert receive(self) == (138, b"ok")
                assert receive(self) == (136, b"")
                joined.append(case)

        def handle(route, data, key):
            if route == "runners/me/browser-exit/tunnels":
                assert key and "a1" in hub.starts and "a1" not in hub.completions
                assert data == dict(bot="bot1", host="fixture.invalid", port=80 if case == "plain" else 443)
                grants.append(case)
                assert other.wait(4), "grant stalled another turn"
                if case == "offline":
                    return 503, {"code": "exit_no_answer"}
                return 200, {"tunnel_id": "fixture", "ticket": ticket}
            status, result = original(route, data, key)
            if route == "jobs/claim" and result["attempt"] and hub.claims == 1:
                result["attempt"].update(browser_exit={"name": "test-exit"}, fixture_browser_child=True)
            if route == "attempts/a2/complete":
                other.set()
            return status, result

        hub.RequestHandlerClass = Peer
        hub.handle = handle
        integration.run(hub)
        assert grants == ([case] if case in ("connect", "plain", "offline", "refused") else [])
        assert joined == ([case] if case in ("connect", "plain", "refused") else [])
        for aid, text in (("a1", case), ("a2", "parallel")):
            assert hub.completions[aid]["outcome"] == "completed" and hub.completions[aid]["text"] == text, (case, aid)
        print("PASS managed browser endpoint", case, flush=True)


if __name__ == "__main__":
    for scenario in ("connect", "plain", "offline", "refused", "port", "host", "headers"):
        exercise(scenario)
