"""Loopback-only browser grant exchange with a synthetic WebSocket peer."""
import base64
import hashlib
from threading import Event
import time

from integration import API, fixture, run


def frame(peer):
    header = peer.rfile.read(2)
    assert len(header) == 2 and 128 <= header[1] < 254
    mask = peer.rfile.read(4)
    data = peer.rfile.read(header[1] - 128)
    assert len(mask) == 4 and len(data) == header[1] - 128
    return header[0], bytes(c ^ mask[i % 4] for i, c in enumerate(data))


def exchange(case):
    with fixture(["first", "parallel"]) as hub:
        original = hub.handle
        done, joined = Event(), Event()
        opened, sent = [], []
        ticket = "a" * 64

        class Peer(API):
            def do_GET(self):
                prefix = "/api/v2/runners/me/browser-exit/tunnels/sample/ws"
                if not self.path.startswith(prefix):
                    return super().do_GET()
                self.connection.settimeout(8)
                assert self.path == prefix + "?ticket=" + ticket
                assert self.headers.get("Authorization") is None
                assert self.headers["Connection"] == "Upgrade"
                assert self.headers["Upgrade"] == "websocket"
                key = self.headers["Sec-WebSocket-Key"]
                assert len(base64.b64decode(key, validate=True)) == 16
                opened.append(1)
                challenge = (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()
                proof = base64.b64encode(hashlib.sha1(challenge).digest())
                if case == "wrong-accept":
                    proof = b"not-a-valid-accept"
                response = (b"HTTP/1.1 101 Switching Protocols\r\nConnection: Upgrade\r\n"
                            b"Upgrade: websocket\r\nSec-WebSocket-Accept: " + proof + b"\r\n\r\n")
                self.wfile.write(response[:19])
                self.wfile.flush()
                assert done.wait(2), "pending browser socket blocked an unrelated provider"
                assert "a1" not in hub.starts
                if case == "wrong-accept":
                    self.wfile.write(response[19:])
                elif case == "refused":
                    self.wfile.write(response[19:] + b'\x81\x0c{"ok":false}')
                elif case == "binary-first":
                    self.wfile.write(response[19:] + b'\x82\x0b{"ok":true}')
                elif case == "masked-server":
                    self.wfile.write(response[19:] + b'\x81\x80')
                elif case == "eof":
                    self.wfile.write(response[19:] + b'\x81\x0b{"ok"')
                elif case == "timeout":
                    assert self.rfile.read(1) == b""
                else:
                    self.wfile.write(response[19:] + b'\x81\x0b{"ok":true}')
                    self.wfile.flush()
                    sent.append(frame(self))
                    payload = b"fixture-response" if case == "good" else b"bad-response"
                    self.wfile.write(bytes([130, len(payload)]) + payload[:3])
                    self.wfile.flush()
                    time.sleep(.01)
                    self.wfile.write(payload[3:])
                    if case == "good":
                        assert frame(self) == (136, b"")
                joined.set()

        def handle(path, data, key):
            if path == "runners/me/browser-exit/tunnels":
                assert data == {"bot": "bot1", "host": "fixture.invalid", "port": 443}
                return 200, {"tunnel_id": "sample", "ticket": ticket}
            if path == "attempts/a1/complete" and data["outcome"] == "failed" and "a1" not in hub.starts:
                # The real hub refuses "failed" for a turn whose start it never saw.
                return 409, {"error": {"code": "not_started"}}
            status, response = original(path, data, key)
            if path == "jobs/claim" and response["attempt"] and hub.claims == 1:
                response["attempt"].update(browser_exit={"name": "fixture"},
                                           fixture_browser_request=dict(host="fixture.invalid", port=443, exchange=True))
            if path == "attempts/a2/complete":
                done.set()
            return status, response

        hub.RequestHandlerClass = Peer
        hub.handle = handle
        run(hub)
        assert joined.is_set() and opened == [1], case
        assert sent == ([(130, b"fixture-request")] if case in ("good", "wrong-body") else []), case
        assert hub.completions["a2"]["text"] == "parallel"
        assert ("a1" in hub.starts) == (case == "good")
        expected = "completed" if case == "good" else "interrupted"
        assert hub.completions["a1"]["outcome"] == expected, case
        print("PASS synthetic WebSocket", case, flush=True)


if __name__ == "__main__":
    for scenario in ("good", "wrong-body", "wrong-accept", "refused", "binary-first", "masked-server", "eof", "timeout"):
        exchange(scenario)
