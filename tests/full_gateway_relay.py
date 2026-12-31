#!/usr/bin/python3
"""The live model and tool relays between a synthetic client and a synthetic
upstream. Both sit on loopback, and every token is made up."""
import base64
import hashlib
import json
import os
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time

sys.dont_write_bytecode = True
from live_program import Live, eventually

TURN, OTHER = "fixture-turn-token-aaaa", "fixture-turn-token-bbbb"
KEY, NEXT_KEY, REAL = "fixture-upstream-key", "fixture-rotated-key", "fixture-real-tool-token"
NEXT_REAL = "fixture-next-tool-token"
BODY = json.dumps({"model": "synthetic", "messages": ["x" * 3000]}).encode()


def answer_head(status, *lines):
    return ("\r\n".join(["HTTP/1.1 " + status, *lines]) + "\r\n\r\n").encode()


class Upstream:
    """Records each request and answers as its X-Case header asks."""

    def __init__(self, tls=None):
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.tls, self.seen, self.accepted = tls, [], 0
        self.go, self.cut = threading.Event(), threading.Event()
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            link, _ = self.listener.accept()
            self.accepted += 1
            threading.Thread(target=self.one, args=(link,), daemon=True).start()

    def one(self, link):
        try:
            link.settimeout(20)
            if self.tls:
                link = self.tls.wrap_socket(link, server_side=True)
            data = b""
            while b"\r\n\r\n" not in data:
                part = link.recv(65536)
                if not part:
                    return
                data += part
            head, body = data.split(b"\r\n\r\n", 1)
            lines = head.decode().split("\r\n")
            headers = [tuple(line.split(": ", 1)) for line in lines[1:]]
            named = {k.lower(): v for k, v in headers}
            while len(body) < int(named.get("content-length", 0)):
                part = link.recv(65536)
                if not part:
                    return
                body += part
            self.seen.append({"line": lines[0], "headers": headers, "named": named, "body": body})
            self.answer(link, named.get("x-case", ""), named, body)
        except OSError:
            pass
        finally:
            link.close()

    def echo_until_cut(self, link):
        """Send everything back reversed. A cut may show as an end or an error."""
        try:
            while part := link.recv(65536):
                link.sendall(part[::-1])
        except ConnectionError:
            pass
        self.cut.set()

    def answer(self, link, case, named, body):
        if case == "stream":
            link.sendall(answer_head("200 OK", "Content-Type: text/event-stream", "Transfer-Encoding: chunked",
                                     "Connection: X-Private", "X-Private: 1", "Keep-Alive: timeout=5") + b"5\r\nfirst\r\n")
            if self.go.wait(20):
                link.sendall(b"6\r\nsecond\r\n0\r\n\r\n")
        elif case == "hold":
            link.sendall(answer_head("200 OK", "Transfer-Encoding: chunked") + b"5\r\nfirst\r\n")
            self.echo_until_cut(link)
        elif case == "plain":
            link.sendall(answer_head("200 OK") + b"until the end")
        elif case == "short":
            link.sendall(answer_head("200 OK", "Content-Length: 100") + b"only this")
        elif case == "silent":
            pass
        elif case == "double":
            link.sendall(answer_head("200 OK", "Content-Length: 2", "Transfer-Encoding: chunked") + b"0\r\n\r\n")
        elif case == "large":
            link.sendall(answer_head("200 OK", "Content-Length: 5000") + b"y" * 5000)
        elif case == "endless":
            link.sendall(answer_head("200 OK", "Transfer-Encoding: chunked"))
            while True:
                link.sendall(b"400\r\n" + b"z" * 1024 + b"\r\n")
        elif case == "redirect":
            link.sendall(answer_head("302 Found", "Location: http://127.0.0.1:%d/elsewhere" % self.port, "Content-Length: 0"))
        elif case == "slow-down":
            link.sendall(answer_head("429 Too Many Requests", "Retry-After: 30", "Content-Length: 0"))
        elif case == "socket":
            seed = named["sec-websocket-key"] + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
            accept = "AAAA" if "x-wrong" in named else base64.b64encode(hashlib.sha1(seed.encode()).digest()).decode()
            link.sendall(answer_head("101 Switching Protocols", "Upgrade: websocket", "Connection: Upgrade", "Sec-WebSocket-Accept: " + accept))
            self.echo_until_cut(link)
        else:
            out = b'{"got":%d}' % len(body)
            link.sendall(answer_head("200 OK", "Content-Type: application/json", "Content-Length: %d" % len(out)) + out)


def connect(port):
    return socket.create_connection(("127.0.0.1", port), timeout=20)


def rest(link):
    """Everything until the end, and whether it ended cleanly."""
    data = b""
    try:
        while part := link.recv(65536):
            data += part
        return data, True
    except ConnectionError:
        return data, False
    finally:
        link.close()


def exchange(port, raw):
    link = connect(port)
    try:
        link.sendall(raw)
    except ConnectionError:
        pass
    return rest(link)


def request(path="/gateway/chat/completions", method="POST", token=TURN, body=BODY, headers=()):
    lines = ["%s %s HTTP/1.1" % (method, path), "Host: 127.0.0.1"]
    if token:
        lines.append("Authorization: Bearer " + token)
    if body is not None:
        lines.append("Content-Length: %d" % len(body))
    return ("\r\n".join(lines + list(headers)) + "\r\n\r\n").encode() + (body or b"")


def status(answer):
    assert answer.startswith(b"HTTP/1.1 "), answer[:200]
    return int(answer[9:12])


def dechunk(data):
    out = b""
    while True:
        size, data = data.split(b"\r\n", 1)
        n = int(size, 16)
        if n == 0:
            assert data == b"\r\n", data
            return out
        out, data = out + data[:n], data[n + 2:]


def until(link, mark):
    data = b""
    while mark not in data:
        part = link.recv(65536)
        assert part, data
        data += part
    return data


def gateway(live, up, attempt, **more):
    fields = {"token": TURN, "key": KEY, "bot": "bot-1", "ttl_ms": 60000, "local": True,
              "upstream": "http://127.0.0.1:%d/v1" % up.port, **more}
    return live.good("gateway", attempt=attempt, **fields)["port"]


def check_restart(binary, up, home):
    """The relay closes first. A new process must recover its exact port."""
    port = 0
    for generation in range(3):
        root = home / f"restart-{generation}"
        root.mkdir()
        relay = Live(binary, "relay", root)
        try:
            opened = gateway(relay, up, "restart", port=port)
            assert opened and (not port or opened == port)
            port = opened
            relay.bad("relay_failed", "gateway", attempt="busy", token=OTHER, key=KEY,
                      bot="bot-1", ttl_ms=60000, local=True, port=port,
                      upstream=f"http://127.0.0.1:{up.port}/v1")
            link = connect(port)
            client = link.getsockname()[1]
            link.sendall(request())
            data, clean = rest(link)
            assert clean and status(data) == 200
            if sys.platform.startswith("linux"):
                def waiting():
                    pair = [f"0100007F:{port:04X}", f"0100007F:{client:04X}", "06"]
                    with open("/proc/net/tcp") as rows:
                        return any(row.split()[1:4] == pair for row in rows)
                assert eventually(waiting), "the relay did not actively close the test connection"
        finally:
            relay.kill()
            relay.process.stdin.close()
            relay.process.stdout.close()
            relay.errors.close()


def check_gateway(live, up):
    port = gateway(live, up, "g1")
    hop = ["X-Tico-Bot: forged", "User-Agent: client", "Connection: close, X-Secret-Hop", "X-Secret-Hop: 1", "TE: trailers",
           "Proxy-Authorization: Basic eA==", "Keep-Alive: 9", "Upgrade: h2c", "Accept: text/event-stream"]
    link = connect(port)
    link.sendall(request(headers=hop + ["X-Case: stream"]))
    early = until(link, b"first")
    assert b"second" not in early
    up.go.set()
    data, clean = rest(link)
    head, body = (early + data).split(b"\r\n\r\n", 1)
    assert clean and dechunk(body) == b"firstsecond"
    assert b"x-private" not in head.lower() and b"keep-alive" not in head.lower()
    sent = up.seen[-1]
    names = [k.lower() for k, _ in sent["headers"]]
    assert sent["line"] == "POST /v1/chat/completions HTTP/1.1" and sent["body"] == BODY
    assert sent["named"]["authorization"] == "Bearer " + KEY and names.count("authorization") == 1
    assert sent["named"]["x-tico-bot"] == "bot-1" and names.count("x-tico-bot") == 1
    assert sent["named"]["host"] == "127.0.0.1:%d" % up.port and sent["named"]["accept"] == "text/event-stream"
    assert sent["named"]["user-agent"] != "client"
    for name in ("x-secret-hop", "te", "proxy-authorization", "keep-alive", "upgrade", "transfer-encoding"):
        assert name not in names, name
    assert TURN not in str(sent)

    # A request that arrives a few bytes at a time is the same request.
    link = connect(port)
    raw = request()
    for i in range(0, len(raw), 199):
        link.sendall(raw[i:i + 199])
        time.sleep(0.001)
    data, clean = rest(link)
    assert clean and status(data) == 200 and data.endswith(b'{"got":%d}' % len(BODY))
    data, clean = exchange(port, request(headers=["X-Case: plain"]))
    assert clean and dechunk(data.split(b"\r\n\r\n", 1)[1]) == b"until the end"

    before = up.accepted
    plain = request()
    refused = [
        (401, request(token=None)), (401, request(token=OTHER)), (401, request(token=TURN[:-1])), (401, request(token=KEY)),
        (401, request(headers=["Authorization: Bearer " + TURN])),
        (404, request("/gateway/models")), (404, request("/gateway/chat/completions/../models")),
        (404, request("/gateway/chat/completions?x=1")), (404, request("/chat/completions")), (405, request(method="GET")),
        (411, request(body=None, headers=["Transfer-Encoding: chunked"]) + b"0\r\n\r\n"),
        (400, request(headers=["Content-Length: 1"])), (400, request(body=None, headers=["Content-Length: +1"])),
        (413, request(body=None, headers=["Content-Length: 33554433"])),
        (431, b"POST /gateway/chat/completions HTTP/1.1\r\nX: " + b"a" * 70000),
        (400, plain.replace(b"HTTP/1.1", b"HTTP/1.0", 1)), (400, plain.replace(b"Host: ", b"Host : ", 1)),
        (400, plain.replace(b"Host: 127.0.0.1", b"Host: a\nX: b", 1)),
    ]
    for code, raw in refused:
        data, _ = exchange(port, raw)
        assert status(data) == code, (code, raw[:120], data[:200])
        error = json.loads(data.split(b"\r\n\r\n", 1)[1])["error"]
        assert error["type"] == "tico_relay" and TURN not in str(error)
    assert up.accepted == before, "a refused request reached the upstream"

    count = len(up.seen)
    data, _ = exchange(port, request(headers=["X-Case: redirect"]))
    assert status(data) == 502 and len(up.seen) == count + 1, "a redirect was followed or passed on"
    for case in ("silent", "double"):
        assert status(exchange(port, request(headers=["X-Case: " + case]))[0]) == 502, case
    data, clean = exchange(port, request(headers=["X-Case: short"]))
    assert not clean, "a cut answer looked whole"
    assert status(exchange(port, request(headers=["X-Case: slow-down"]))[0]) == 429
    row = live.good("stats")["leases"][0]
    assert 0 < row["retry_ms"] <= 30000 and row["served"] >= 5, row

    def idle():
        now = live.good("stats")
        return now["held"] == 0 and now["leases"][0]["open"] == 0
    assert eventually(idle), "a finished call kept its place"

    small = gateway(live, up, "g-small", max_response=4000)
    assert status(exchange(small, request(headers=["X-Case: large"]))[0]) == 502
    data, clean = exchange(small, request(headers=["X-Case: endless"]))
    assert not clean and len(data) < 200000, "an answer passed its limit"


def held(port, up, **more):
    """A call that is in the middle of its answer."""
    up.cut.clear()
    link = connect(port)
    link.sendall(request(headers=["X-Case: hold"], **more))
    until(link, b"first")
    return link


def shut(port):
    try:
        connect(port).close()
        return False
    except ConnectionError:
        return True


def check_leases(live, up):
    a, b = gateway(live, up, "la"), gateway(live, up, "lb", token=OTHER)
    live.bad("in_use", "gateway", attempt="la", token=TURN, key=KEY, ttl_ms=1000, upstream="https://models.example.test")
    before = up.accepted
    assert status(exchange(a, request(token=OTHER))[0]) == 401 and status(exchange(b, request(token=TURN))[0]) == 401
    assert up.accepted == before, "one lease's token opened another"

    link = held(a, up)
    live.good("pause", attempt="la")
    assert not rest(link)[1] and up.cut.wait(10), "a paused call went on"
    assert status(exchange(a, request())[0]) == 503
    assert status(exchange(b, request(token=OTHER))[0]) == 200, "another lease was paused too"
    same = "http://127.0.0.1:%d/v1" % up.port
    live.bad("bad_upstream", "resume", attempt="la", key=NEXT_KEY, upstream=same + "/other", local=True)
    assert status(exchange(a, request())[0]) == 503
    live.good("resume", attempt="la", key=NEXT_KEY, bot="bot-2", upstream=same, local=True)
    assert status(exchange(a, request())[0]) == 200
    sent = up.seen[-1]["named"]
    assert sent["authorization"] == "Bearer " + NEXT_KEY and sent["x-tico-bot"] == "bot-2"

    link = held(a, up)
    assert live.good("revoke", attempt="la")["ended"] == 1
    assert not rest(link)[1] and up.cut.wait(10) and shut(a), "a revoked lease still answers"
    assert status(exchange(b, request(token=OTHER))[0]) == 200
    live.bad("no_lease", "resume", attempt="la", key=KEY, upstream=same, local=True)

    brief = gateway(live, up, "le", ttl_ms=1500)
    link = held(brief, up)
    at = time.monotonic()
    assert not rest(link)[1] and time.monotonic() - at < 8 and up.cut.wait(10) and shut(brief), "an expired lease still answers"

    # A client that hangs up ends the upstream's work as well.
    held(b, up, token=OTHER).close()
    assert up.cut.wait(10), "the upstream worked on for nobody"

    if sys.platform == "linux":
        stranger = gateway(live, up, "lu", uid=os.getuid() + 1)
        data, clean = exchange(stranger, request())
        assert data == b"" and not clean, "another user's relay answered"
    else:
        live.bad("not_isolated", "gateway", attempt="lu", token=TURN, key=KEY, ttl_ms=1000, uid=os.getuid() + 1,
                 upstream="https://models.example.test")


def check_addresses(live, up):
    before = up.accepted
    base = {"token": TURN, "key": KEY, "ttl_ms": 60000}
    for i, url in enumerate(["http://models.example.test", "http://10.0.0.1", "http://127.0.0.1:%d" % up.port,
                             "https://localhost:%d" % up.port, "https://user@models.example.test",
                             "https://models.example.test/../x", "file:///etc/passwd", "https://a.test?x", ""]):
        live.bad("bad_upstream", "gateway", attempt="bad%d" % i, upstream=url, **base)
    # These are written as remote hosts. The address decides, at the moment of
    # the connection.
    for i, host in enumerate(["10.0.0.1", "192.168.0.1", "169.254.169.254", "100.100.100.100", "2130706433:%d" % up.port,
                              "127.1:%d" % up.port, "0.0.0.0:%d" % up.port, "[::ffff:127.0.0.1]:%d" % up.port,
                              "[fd00:ec2::254]", "[fe80::1]"]):
        port = live.good("gateway", attempt="ssrf%d" % i, upstream="https://" + host, **base)["port"]
        at = time.monotonic()
        data, _ = exchange(port, request())
        assert status(data) == 502 and time.monotonic() - at < 10, (host, data)
        # A worker without IPv6 cannot even try the IPv6 ones.
        assert host.startswith("[") or b"not allowed" in data, (host, data)
        live.good("revoke", attempt="ssrf%d" % i)
    assert up.accepted == before, "a private address was dialled"


def check_tools(live, up):
    base = {"upstream": "http://127.0.0.1:%d" % up.port, "local": True, "token": REAL, "ttl_ms": 60000}
    mail = live.good("tool", attempt="t1", tool="mail", **base)
    files = live.good("tool", attempt="t1", tool="files", **base)
    fake, port = mail["token"], mail["port"]
    assert fake.startswith("tpx1.") and fake != files["token"] and port != files["port"]
    path = "/api/v2/tool-proxy/mail/send"

    def basic(token):
        return "Basic " + base64.b64encode(("user:" + token).encode()).decode()
    for target, header, name, value in [
            (path, "Authorization: Bearer " + fake, "authorization", "Bearer " + REAL),
            (path, "Authorization: " + basic(fake), "authorization", basic(REAL)),
            (path, "X-Api-Key: " + fake, "x-api-key", REAL),
            (path + "?key=" + fake, "X-Other: 1", "x-other", "1")]:
        data, clean = exchange(port, request(target, token=None, headers=[header]))
        assert clean and status(data) == 200, data
        sent = up.seen[-1]
        assert sent["named"][name] == value and "tpx1." not in str(sent) and sent["body"] == BODY
        assert sent["line"] == "POST %s HTTP/1.1" % target.replace(fake, REAL)

    before = up.accepted
    mine = ["X-Api-Key: " + fake]
    for code, target, headers in [
            (401, path, []), (401, path, ["X-Api-Key: " + files["token"]]), (401, path, mine + ["X-B: " + files["token"]]),
            (401, path, ["X-Api-Key: " + fake[:-1]]), (404, "/api/v2/tool-proxy/files/x", mine),
            (404, "/api/v2/tool-proxy/mailbox", mine), (404, "/api/v2/bots", mine),
            (404, "/api/v2/tool-proxy/mail/../files", mine), (404, "/api/v2/tool-proxy/mail/%2e%2e/files", mine)]:
        data, _ = exchange(port, request(target, token=None, headers=headers))
        assert status(data) == code, (code, target, data)
        assert b"tico_tool_relay" in data and REAL.encode() not in data
    assert up.accepted == before, "a refused tool call reached the upstream"

    data, clean = exchange(port, request(path, token=None, headers=mine + ["X-Case: redirect"]))
    assert clean and status(data) == 302 and b"Location: " in data
    link = connect(port)
    link.sendall(request(path, token=None, body=None, headers=mine + ["Transfer-Encoding: chunked", "Expect: 100-continue"]))
    assert until(link, b"\r\n\r\n").startswith(b"HTTP/1.1 100 ")
    link.sendall(b"3\r\nabc\r\n4;x=y\r\ndefg\r\n0\r\n\r\n")
    data, clean = rest(link)
    assert clean and status(data) == 200 and up.seen[-1]["body"] == b"abcdefg" and "expect" not in up.seen[-1]["named"]
    too_long = request(path, token=None, body=None, headers=mine + ["Content-Length: 26214401"])
    assert status(exchange(port, too_long)[0]) == 413

    key = base64.b64encode(b"0123456789abcdef").decode()
    ws = mine + ["Connection: Upgrade", "Upgrade: websocket", "Sec-WebSocket-Version: 13", "Sec-WebSocket-Key: " + key, "X-Case: socket"]
    assert status(exchange(port, request(path, "GET", None, None, ws + ["X-Wrong: 1"]))[0]) == 502
    assert up.cut.wait(10)
    up.cut.clear()
    link = connect(port)
    link.sendall(request(path, "GET", None, None, ws))
    assert until(link, b"\r\n\r\n").startswith(b"HTTP/1.1 101 ")
    for size in (5, 70000):
        message = os.urandom(size)
        link.sendall(message)
        got = b""
        while len(got) < size:
            part = link.recv(65536)
            assert part, "the socket ended early"
            got += part
        # The large one comes back in pieces, each reversed.
        assert got == message[::-1] if size == 5 else sorted(got) == sorted(message)
    live.good("revoke", attempt="t1", tool="mail")
    assert not rest(link)[1] and up.cut.wait(10) and shut(port), "a socket outlived its lease"
    still = request("/api/v2/tool-proxy/files", token=None, headers=["X-K: " + files["token"]])
    assert status(exchange(files["port"], still)[0]) == 200
    assert live.good("revoke", attempt="t1")["ended"] == 1
    return fake


def check_tool_rotation(live, up):
    """A kept client repeats its original request across two separate grants."""
    base = dict(tool="mail", upstream="http://127.0.0.1:%d" % up.port, local=True, ttl_ms=60000)
    first = live.good("tool", attempt="first", token=REAL, **base)
    port, fake = first["port"], first["token"]
    raw = request("/api/v2/tool-proxy/mail/send", token=fake)
    assert status(exchange(port, raw)[0]) == 200
    assert up.seen[-1]["named"]["authorization"] == "Bearer " + REAL

    reopen = dict(base, attempt="second", token=NEXT_REAL, stand_in=fake, port=port)
    live.bad("in_use", "tool", **reopen)
    assert live.good("revoke", attempt="first")["ended"] == 1
    assert shut(port), "the first grant still answers between turns"
    before = up.accepted
    for change in (dict(tool="files"), dict(port=0), dict(stand_in=None), dict(stand_in=fake[:-1] + "!")):
        live.bad("bad_request", "tool", **(reopen | change))
    assert shut(port) and up.accepted == before

    second = live.good("tool", **reopen)
    assert (second["base"], second["port"], second["token"]) == (first["base"], port, fake)
    assert status(exchange(port, raw)[0]) == 200
    assert up.seen[-1]["named"]["authorization"] == "Bearer " + NEXT_REAL
    assert up.accepted == before + 1
    assert live.good("revoke", attempt="second")["ended"] == 1
    assert shut(port)
    return fake


def check_tls(live, home):
    cert, key = home / "ca.pem", home / "ca.key"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                    "-pkeyopt", "ec_param_enc:named_curve", "-nodes", "-days", "1",
                    "-subj", "/CN=synthetic.invalid", "-addext", "subjectAltName=DNS:localhost", "-keyout", key, "-out", cert],
                   env={"HOME": str(home), "PATH": "/usr/bin:/bin"}, cwd=home, check=True, capture_output=True, timeout=10)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    up = Upstream(ctx)
    good = gateway(live, up, "tls", upstream="https://localhost:%d/v1" % up.port, ca=str(cert))
    data, clean = exchange(good, request())
    assert clean and status(data) == 200 and up.seen[-1]["named"]["authorization"] == "Bearer " + KEY
    count = len(up.seen)
    unknown = gateway(live, up, "tls-roots", upstream="https://localhost:%d/v1" % up.port)
    named = gateway(live, up, "tls-name", upstream="https://127.0.0.1:%d/v1" % up.port, ca=str(cert))
    for port in (unknown, named):
        assert status(exchange(port, request())[0]) == 502
    assert len(up.seen) == count, "a key was sent to an unverified server"


def main():
    binary = sys.argv[1]
    with tempfile.TemporaryDirectory() as temp:
        home = Path(temp).resolve()
        up = Upstream()
        check_restart(binary, up, home)
        live = Live(binary, "relay", home)
        try:
            check_gateway(live, up)
            check_leases(live, up)
            check_addresses(live, up)
            fake = check_tools(live, up)
            reused = check_tool_rotation(live, up)
            check_tls(live, home)
            last = held(gateway(live, up, "last"), up)
            output = live.finish()
        finally:
            live.kill()
        assert not rest(last)[1] and up.cut.wait(10), "a call outlived the program"
        for secret in (TURN, OTHER, KEY, NEXT_KEY, REAL, NEXT_REAL):
            assert secret.encode() not in output, "a credential was repeated"
        assert output.count(reused.encode()) == 2, "only the two successful opens return the saved stand-in"
        assert output.count(fake.encode()) == 1, "a stand-in is told once, to whoever asked for it"
    print("full gateway relay: scrubbing, limits, leases, addresses, tools, sockets and TLS hold")


if __name__ == "__main__":
    main()
