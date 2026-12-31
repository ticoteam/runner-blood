"""Loopback browser exit protocol with an actual runner, a Pi test turn and
a fake hub. All browser destinations are reserved .invalid names. No website
or identity provider participates in this test."""
import base64
import hashlib
import json
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlsplit

import real_os


def upgrade(handler):
    key = handler.headers["Sec-WebSocket-Key"]
    assert len(base64.b64decode(key, validate=True)) == 16
    digest = hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest()
    handler.send_response(101)
    handler.send_header("Connection", "Upgrade")
    handler.send_header("Upgrade", "websocket")
    handler.send_header("Sec-WebSocket-Accept", base64.b64encode(digest).decode())
    handler.end_headers()
    handler.close_connection = True


def frame(handler):
    h = handler.rfile.read(2)
    assert len(h) == 2 and h[1] & 128, h
    n = h[1] & 127
    if n >= 126:
        n = int.from_bytes(handler.rfile.read(2 if n == 126 else 8), "big")
    assert n <= 65536
    key, raw = handler.rfile.read(4), handler.rfile.read(n)
    assert len(key) == 4 and len(raw) == n
    return h[0], bytes(x ^ key[i % 4] for i, x in enumerate(raw))


def send(handler, code, body):
    assert len(body) < 65536
    size = bytes([len(body)]) if len(body) < 126 else b"\x7e" + len(body).to_bytes(2, "big")
    handler.wfile.write(bytes([code]) + size + body)


class Relay(real_os.Hub):
    def do_GET(self):
        prefix = "/api/v2/runners/me/browser-exit/tunnels/"
        if self.path == "/api/v2/runners/me/browser-exit/ws":
            assert self.headers["Authorization"] == "Bearer " + real_os.RUNNER_TOKEN
            bench = self.server.bench
            assert bench.issued and bench.seen
            upgrade(self)
            hello = dict(op="hello", seen=["127.0.0.1"])
            send(self, 129, json.dumps(hello).encode())
            # Only the local machine is named. The owner must refuse it
            # before connect. The other request names a non-web port.
            for number, target in enumerate((("127.0.0.1", 443), ("127.0.0.1", 25))):
                row = dict(op="open", id=f"offer-{number}", ticket=f"{number + 20:064x}",
                           host=target[0], port=target[1])
                send(self, 129, json.dumps(row).encode())
            assert self.rfile.read(1) == b""
            bench.ended_link = True
            return
        if self.path.startswith(prefix + "offer-"):
            assert self.headers.get("Authorization") is None
            number, ticket = self.path[len(prefix + "offer-"):].split("/exit?ticket=")
            assert ticket == f"{int(number) + 20:064x}"
            upgrade(self)
            kind, body = frame(self)
            assert kind == 129
            refused = json.loads(body)
            assert refused["ok"] is False and refused["error"], refused
            if number == "1":
                assert "ports 80 and 443" in refused["error"]
            self.server.bench.refused.add(number)
            return
        if not self.path.startswith(prefix):
            return super().do_GET()
        bench = self.server.bench
        assert self.headers.get("Authorization") is None
        session, ticket = self.path[len(prefix):].split("/ws?ticket=")
        assert ticket == f"{int(session):064x}"
        upgrade(self)
        send(self, 129, b'{"ok":true}')
        message = bytearray()
        expected = bench.expected[session]
        while len(message) < len(expected):
            kind, body = frame(self)
            assert kind == 130
            message.extend(body)
        assert bytes(message) == expected, message
        send(self, 130, b"from-exit")
        send(self, 136, b"")
        bench.joined.add(session)


class Browsing(real_os.Bench):
    def __init__(self, *args):
        super().__init__(*args)
        self.server.RequestHandlerClass = Relay
        self.expected, self.joined, self.asks = {}, set(), []
        self.issued, self.seen, self.ended_link = False, False, False
        self.refused = set()

    def answer(self, path, body, token):
        if path == "runners/heartbeat":
            assert "browser_exit_v1" in body["capabilities"]
            status, reply = super().answer(path, body, token)
            self.issued = True
            reply["browser_exit"] = len(self.refused) < 2
            return status, reply
        if path == "runners/me/browser-exit/seen":
            assert token == real_os.RUNNER_TOKEN and self.issued
            self.seen = True
            return 200, dict(seen="127.0.0.1")
        if path == "jobs/claim":
            status, answer = super().answer(path, body, token)
            turn = answer.get("attempt")
            if turn:
                turn["browser_exit"] = None if turn["id"].endswith("-clear") else {"name": "Office"}
            return status, answer
        if path == "runners/me/browser-exit/tunnels":
            assert token == real_os.RUNNER_TOKEN
            assert body["bot"] == "demo"
            self.asks.append((body["host"], body["port"]))
            if body["host"] == "refused.invalid":
                return 403, {"error": {"code": "browser_exit_offline", "detail": "Office is offline"}}
            if body["host"] == "malformed.invalid":
                return 200, dict(tunnel_id="bad id", ticket="bad ticket")
            key = str(len(self.asks))
            if body["port"] == 80:
                self.expected[key] = (b"POST /page HTTP/1.1\r\nHost: site.invalid\r\nContent-Length: 4\r\n"
                                      b"Connection: close\r\n\r\nbody")
            else:
                self.expected[key] = b"\x00\xff\x01"
            return 200, dict(tunnel_id=key, ticket=f"{int(key):064x}", exit={"name": "Office"})
        return super().answer(path, body, token)

    def exercise(self):
        self.script("proxy", """set -eu
printf '%s\\n%s\\n' "$TICO_BROWSER_PROXY" "$CHROMIUM_FLAGS"
""")
        self.script("clear", 'echo "${TICO_BROWSER_PROXY:-off}"')
        self.start()
        output = self.ran("proxy", leave=True)
        assert output["code"] == 0, output
        url, flags = output["out"].splitlines()
        parsed = urlsplit(url)
        assert parsed.scheme == "http" and parsed.hostname == "127.0.0.1"
        assert f"--proxy-server={url}" in flags and "disable_non_proxied_udp" in flags

        def ask(request):
            with socket.create_connection(("127.0.0.1", parsed.port), timeout=15) as peer:
                peer.sendall(request)
                result = bytearray()
                while True:
                    data = peer.recv(16384)
                    if not data:
                        return bytes(result)
                    result.extend(data)

        assert b"Browsing through Office." in ask(b"GET / HTTP/1.1\r\n\r\n")
        assert b"403 Forbidden" in ask(b"CONNECT site.invalid:25 HTTP/1.1\r\n\r\n")
        assert not self.asks
        assert ask(b"CONNECT site.invalid:443 HTTP/1.1\r\n\r\n\x00\xff\x01") == (
            b"HTTP/1.1 200 Connection Established\r\n\r\nfrom-exit")
        assert ask(b"POST http://site.invalid/page HTTP/1.1\r\nHost: site.invalid\r\nProxy-Authorization: test\r\n"
                   b"Content-Length: 4\r\nConnection: keep-alive\r\n\r\nbody") == b"from-exit"
        refusal = ask(b"CONNECT refused.invalid:443 HTTP/1.1\r\n\r\n")
        assert b"502 Bad Gateway" in refusal and b"Office is offline" in refusal
        assert b"Last refusal: Office is offline" in ask(b"GET / HTTP/1.1\r\n\r\n")
        assert b"502 Bad Gateway" in ask(b"CONNECT malformed.invalid:443 HTTP/1.1\r\n\r\n")
        assert self.joined == {"1", "2"}
        assert self.asks == [("site.invalid", 443), ("site.invalid", 80), ("refused.invalid", 443),
                             ("malformed.invalid", 443)]
        assert self.ran("clear", leave=True)["out"].strip() == "off"
        with socket.socket() as client:
            client.settimeout(2)
            assert client.connect_ex(("127.0.0.1", parsed.port)) != 0
        self.wait(lambda: self.refused == {"0", "1"}, 25, "owner-side refusals")
        self.wait(lambda: self.ended_link, 35, "heartbeat stops sharing")
        self.stop()
        assert not self.errors, self.errors


if __name__ == "__main__":
    with TemporaryDirectory() as tmp, patch.object(real_os, "built_stray", return_value="/bin/true"):
        bench = Browsing(sys.argv[1], Path(tmp))
        try:
            bench.exercise()
        except BaseException:
            bench.explain()
            print("asked", bench.asks, "joined", bench.joined)
            raise
        finally:
            bench.close()
    print("Loopback browser exit admission, data, refusals and revocation passed")
