#!/usr/bin/python3 -B
"""The live relays between real clients and a real TLS server.

Usage: real_relay.py RUNNER FIXTURE [CASE...]. The clients are curl, Python's
http.client and the `websockets` package. The server is Python's own HTTP server
behind TLS, with the certificate `real_fixture.py prepare` made. The gateway cases
only need a base address and a token."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import socket
import socketserver
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from urllib.parse import urlsplit

sys.dont_write_bytecode = True
from live_program import Live, eventually
from real_fixture import OWN, PRIVATE, prepare, server_tls

TOKEN, KEY, REAL = "fixture-real-turn-token", "fixture-real-upstream-key", "fixture-real-tool-token"
CURL = shutil.which("curl")
BLOCK = os.urandom(65528)


def pieces(size):
    """That many bytes without a repeated block, so a lost, doubled or swapped one shows."""
    count = 0
    while size > 0:
        part = (struct.pack(">Q", count) + BLOCK)[:size]
        yield part
        size -= len(part)
        count += 1


def digest(parts):
    made = hashlib.sha256()
    for part in parts:
        made.update(part)
    return made.hexdigest()


class Model(ThreadingHTTPServer):
    """Answers as the `case` at the start of the request's body or address asks."""
    daemon_threads = True
    request_queue_size = 256

    def __init__(self, tls, host="127.0.0.1", family=socket.AF_INET):
        self.address_family = family
        super().__init__((host, 0), Answers)
        self.tls, self.port = tls, self.server_port
        self.accepted, self.seen, self.sent = 0, [], 0
        self.go, self.cut = threading.Event(), threading.Event()
        threading.Thread(target=self.serve_forever, kwargs={"poll_interval": .05}, daemon=True).start()

    def finish_request(self, request, client_address):
        self.accepted += 1
        request.settimeout(60)
        link = self.tls.wrap_socket(request, server_side=True)
        try:
            super().finish_request(link, client_address)
        finally:
            link.close()

    def server_bind(self):
        """Without the slow question for this machine's full name."""
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def shutdown_request(self, request):
        """The handler ends its own connection, because how it ends is what some cases are about."""
        request.close()

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], OSError):
            super().handle_error(request, client_address)


class Answers(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def body_parts(self):
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            while size := int(self.rfile.readline().split(b";")[0], 16):
                yield self.rfile.read(size)
                self.rfile.readline()
            self.rfile.readline()
            return
        left = int(self.headers.get("Content-Length") or 0)
        while left:
            part = self.rfile.read(min(65536, left))
            if not part:
                raise ConnectionError("the request was cut")
            left -= len(part)
            yield part

    def serve(self):
        parts = self.body_parts()
        first = next(parts, b"")
        asked = re.search(rb'case=([a-z-]+)(?:&n=(\d+))?', self.path.encode() + b" " + first[:300])
        self.case, self.n = (asked[1].decode(), int(asked[2] or 0)) if asked else ("echo", 0)
        if self.case == "early":
            # An impatient server answers at once and still takes the rest politely.
            self.sized(413, b'{"error":"too much"}')
            self.wfile.flush()
            for _ in parts:
                pass
            self.close_connection = True
            return
        if self.case == "lazy":
            self.server.go.wait(30)
        made, length = hashlib.sha256(first), len(first)
        for part in parts:
            made.update(part)
            length += len(part)
        self.server.seen.append({"method": self.command, "path": self.path, "length": length, "sha": made.hexdigest(),
                                 "headers": {k.lower(): v for k, v in self.headers.items()}})
        self.close_connection = self.headers.get("Connection", "").lower() == "close"
        getattr(self, "case_" + self.case.replace("-", "_"))()
        self.wfile.flush()
        if self.close_connection and self.case != "cut":
            try:
                self.connection.settimeout(5)
                self.connection.unwrap()
            except OSError:
                pass

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = serve

    def head(self, status, *headers):
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, str(value))
        self.end_headers()

    def sized(self, status, body, *headers):
        self.head(status, ("Content-Length", len(body)), *headers)
        if self.command != "HEAD":
            self.wfile.write(body)

    def chunk(self, data):
        self.wfile.write(b"%X\r\n" % len(data) + data + b"\r\n")
        self.wfile.flush()

    def case_echo(self):
        last = self.server.seen[-1]
        self.sized(200, json.dumps({"length": last["length"], "sha": last["sha"], "method": last["method"]}).encode(),
                   ("Content-Type", "application/json"), ("X-Upstream", "kept"))

    case_lazy = case_echo

    def case_sized(self):
        self.head(200, ("Content-Length", self.n), ("Content-Type", "application/octet-stream"))
        for part in pieces(self.n) if self.command != "HEAD" else ():
            self.wfile.write(part)
            self.server.sent += len(part)

    def case_chunked(self):
        """Chunks of every awkward size, with an extension and a trailer."""
        self.head(200, ("Transfer-Encoding", "chunked"), ("Trailer", "X-Sum"))
        size = 1
        for part in pieces(self.n):
            while part:
                self.wfile.write(b"%x;note=1\r\n" % len(part[:size]) + part[:size] + b"\r\n")
                part, size = part[size:], size * 3 % 50021 + 1
        self.wfile.write(b"0\r\nX-Sum: 1\r\n\r\n")

    def case_until_close(self):
        self.head(200, ("Connection", "close"))
        for part in pieces(self.n):
            self.wfile.write(part)
        self.close_connection = True

    def case_events(self):
        self.head(200, ("Content-Type", "text/event-stream"), ("Transfer-Encoding", "chunked"))
        self.chunk(b"data: first\n\n")
        self.server.go.wait(30)
        self.chunk(b"data: second\n\n")
        self.chunk(b"data: [DONE]\n\n")
        self.chunk(b"")

    def case_status(self):
        self.sized(self.n, b'{"error":{"message":"as sent"}}', ("Retry-After", "0"), ("X-Request-Id", "r-1"))

    def case_packed(self):
        self.sized(200, gzip.compress(b"packed words " * 1000), ("Content-Encoding", "gzip"))

    def case_flood(self):
        """Sends until nobody takes it any more."""
        self.head(200, ("Transfer-Encoding", "chunked"))
        try:
            for part in pieces(1 << 40):
                self.chunk(part)
                self.server.sent += len(part)
        except OSError:
            self.server.cut.set()

    def case_silent(self):
        """Works on an answer until the asker goes away."""
        self.connection.settimeout(30)
        try:
            self.connection.recv(1)
        except ConnectionError:
            pass
        self.server.cut.set()

    def broken(self, headers, data, reset=False):
        self.case, self.close_connection = "cut", True
        self.head(200, *headers)
        self.wfile.write(data)
        self.wfile.flush()
        if reset:
            time.sleep(.3)
            self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))

    def case_short_length(self):
        self.broken([("Content-Length", 5000)], b"s" * 4000)

    def case_short_chunk(self):
        self.broken([("Transfer-Encoding", "chunked")], b"100\r\n" + b"s" * 200)

    def case_no_last_chunk(self):
        self.broken([("Transfer-Encoding", "chunked")], b"100\r\n" + b"s" * 256 + b"\r\n")

    def case_no_goodbye(self):
        """The answer lasts until the connection ends, and TLS never says that this is the end."""
        self.broken([], b"s" * 4000)

    def case_reset(self):
        self.broken([], b"s" * 4000, reset=True)

    def case_half_head(self):
        self.case, self.close_connection = "cut", True
        self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/pl")


BROKEN = ("short-length", "short-chunk", "no-last-chunk", "no-goodbye", "reset")


class Door:
    """Where a relay listens and what opens it."""

    def __init__(self, base, token, model, key, pid=None):
        self.base, self.token, self.model, self.key, self.pid = base.rstrip("/"), token, model, key, pid
        parts = urlsplit(self.base)
        self.port, self.path = parts.port, parts.path + "/chat/completions"
        self.auth = {"Authorization": "Bearer " + token}

    def curl(self, *args, expect=0, path="/chat/completions", auth=True, timeout=90):
        """Run curl and return its status code and the file it wrote."""
        with tempfile.NamedTemporaryFile(delete=False) as out:
            pass
        given = ["-H", "Authorization: Bearer " + self.token] if auth else []
        done = subprocess.run([CURL, "-q", "-sS", "--max-time", str(timeout - 5), "-o", out.name, "-w", "%{http_code}", *given, *args,
                               self.base + path], capture_output=True, text=True, timeout=timeout, env={"PATH": "/usr/bin:/bin"})
        assert (done.returncode == 0) == (expect == 0), (done.returncode, done.stdout, done.stderr, args)
        return int(done.stdout or 0), Path(out.name)

    def post(self, body, link=None, **headers):
        link = link or http.client.HTTPConnection("127.0.0.1", self.port, timeout=60)
        link.request("POST", self.path, body, {**self.auth, "Content-Type": "application/json", **headers})
        return link.getresponse()


def ask(case, n=0, fill=0):
    """A request body that names its case. Real ones are JSON as well."""
    return b'{"model":"case=%s&n=%d","fill":"%s"}' % (case.encode(), n, b"f" * fill)


def file_digest(path):
    with open(path, "rb") as source:
        made = digest(iter(lambda: source.read(1 << 20), b""))
    path.unlink()
    return made


def used(pid):
    """Processor seconds this process has used so far, its threads included."""
    if sys.platform == "linux":
        fields = Path("/proc/%d/stat" % pid).read_text().rsplit(")", 1)[1].split()
        return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")
    shown = subprocess.run(["ps", "-o", "time=", "-p", str(pid)], capture_output=True, text=True, check=True).stdout.strip()
    total = 0.0
    for part in shown.replace("-", ":").split(":"):
        total = total * 60 + float(part)
    return total


def resident(pid):
    return int(subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, check=True).stdout) * 1024


# ---- the model gateway, on either runner -----------------------------------

def requests_arrive_exactly(d):
    """Small, odd and large bodies from curl and http.client, byte for byte, with the key swapped in."""
    for size in (1, 200, 16384, 65537, 3000001, 32000000):
        body = ask("echo", fill=size)
        with tempfile.NamedTemporaryFile() as given:
            given.write(body)
            given.flush()
            began = time.monotonic()
            code, out = d.curl("-H", "Content-Type: application/json", "--data-binary", "@" + given.name)
            took = time.monotonic() - began
        got = json.loads(out.read_text())
        assert code == 200 and got == {"length": len(body), "sha": hashlib.sha256(body).hexdigest(), "method": "POST"}, (size, code, got)
        assert took < 15, ("a body of %d bytes took %.1f s" % (size, took))
        reply = d.post(body)
        assert reply.status == 200 and json.load(reply) == got and reply.getheader("X-Upstream") == "kept"
    sent = d.model.seen[-1]["headers"]
    assert sent["authorization"] == "Bearer " + d.key and d.token not in str(d.model.seen), "the turn's token went to the server"


def answers_arrive_exactly(d):
    for case, sizes in (("sized", (0, 1, 32768, 60000001)), ("chunked", (0, 1, 70000, 5000001)), ("until-close", (0, 1, 32768, 5000001))):
        for size in sizes:
            code, out = d.curl("--data-binary", ask(case, size).decode())
            length = out.stat().st_size
            assert code == 200 and length == size and file_digest(out) == digest(pieces(size)), (case, size, code, length)
            reply = d.post(ask(case, size))
            made, total = hashlib.sha256(), 0
            while part := reply.read(100003):
                made.update(part)
                total += len(part)
            assert reply.status == 200 and total == size and made.hexdigest() == digest(pieces(size)), (case, size, total)


def statuses_and_encodings_pass(d):
    for status in (400, 401, 403, 404, 429, 500, 503, 529):
        reply = d.post(ask("status", status))
        assert reply.status == status and json.load(reply) == {"error": {"message": "as sent"}}, status
        assert reply.getheader("X-Request-Id") == "r-1"
    code, out = d.curl("--compressed", "--data-binary", ask("packed").decode())
    assert code == 200 and out.read_bytes() == b"packed words " * 1000
    out.unlink()
    reply = d.post(ask("early", fill=20000000))
    assert reply.status == 413 and json.load(reply) == {"error": "too much"}, "an early refusal did not reach the client"


def events_arrive_as_they_happen(d):
    d.model.go.clear()
    reply = d.post(ask("events"), Accept="text/event-stream")
    began = time.monotonic()
    assert reply.readline() == b"data: first\n" and reply.readline() == b"\n"
    assert time.monotonic() - began < 2 and reply.getheader("Content-Type") == "text/event-stream"
    d.model.go.set()
    assert reply.read() == b"data: second\n\ndata: [DONE]\n\n"


def one_connection_after_another(d):
    """A client that wants to keep its connection either can, or is told that it cannot."""
    link = http.client.HTTPConnection("127.0.0.1", d.port, timeout=30)
    for i in range(20):
        body = ask("echo", fill=i * 997)
        reply = d.post(body, link)
        assert reply.status == 200 and json.load(reply)["sha"] == hashlib.sha256(body).hexdigest(), i
    link.close()
    code, _ = d.curl("--data-binary", ask("echo").decode(), "-o", "/dev/null", "--url", d.base + "/chat/completions")
    assert code == 200200, "curl sends both of its transfers"


def cut_answers_look_cut(d):
    """Whatever breaks off upstream breaks off here too, for both clients."""
    wrong = []
    for case in BROKEN:
        try:
            code, out = d.curl("--data-binary", ask(case).decode(), expect=1)
            out.unlink()
        except AssertionError as error:
            wrong.append((case, "curl", str(error)[:200]))
        reply = d.post(ask(case))
        try:
            data = reply.read()
            wrong.append((case, "http.client", reply.status, len(data)))
        except (http.client.IncompleteRead, ConnectionError):
            pass
    reply = d.post(ask("half-head"))
    if reply.status != 502:
        wrong.append(("half-head", reply.status))
    assert not wrong, ("a cut answer was presented as a whole one", wrong)


def slow_readers_slow_the_server(d):
    """What a client does not take stays with the server, and waiting costs no processor time."""
    size = 90000000
    d.model.sent = 0
    reply = d.post(ask("sized", size))
    first = reply.read(1000)
    # The systems' own buffers fill up first, and macOS lets them grow for a while.
    early, end = -1, time.monotonic() + 20
    while early != d.model.sent and time.monotonic() < end:
        early = d.model.sent
        time.sleep(3)
    early, busy = d.model.sent, used(d.pid)
    time.sleep(3)
    spent, late, memory = used(d.pid) - busy, d.model.sent, resident(d.pid)
    assert late == early < 40000000, ("the relay read ahead", early, late)
    assert spent < 0.5, ("waiting for a slow client keeps the processor busy", spent)
    assert memory < 200000000, memory
    made, total = hashlib.sha256(first), len(first)
    while part := reply.read(1 << 20):
        made.update(part)
        total += len(part)
    assert total == size and made.hexdigest() == digest(pieces(size)), total


def slow_servers_do_not_lose_bytes(d):
    """The server takes nothing for a while in the middle of a large request."""
    d.model.go.clear()
    body = ask("lazy", fill=20000000)
    timer = threading.Timer(3, d.model.go.set)
    timer.start()
    busy = used(d.pid)
    reply = d.post(body)
    assert json.load(reply)["sha"] == hashlib.sha256(body).hexdigest()
    assert used(d.pid) - busy < 2.5, ("waiting for a slow server keeps the processor busy", used(d.pid) - busy)


def leaving_early_ends_the_work(d):
    for case in ("flood", "silent"):
        d.model.cut.clear()
        body = ask(case)
        link = socket.create_connection(("127.0.0.1", d.port), timeout=20)
        link.sendall(b"POST %s HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer %s\r\nContent-Length: %d\r\n\r\n%s"
                     % (d.path.encode(), d.token.encode(), len(body), body))
        if case == "flood":
            link.recv(100)
        # Long enough for the request to be at the server.
        time.sleep(1)
        link.close()
        assert d.model.cut.wait(15), "the server works on for a client that left: " + case
    # Half a request is no request.
    count = len(d.model.seen)
    body = ask("echo", fill=100000)
    link = socket.create_connection(("127.0.0.1", d.port), timeout=20)
    link.sendall(b"POST %s HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer %s\r\nContent-Length: %d\r\n\r\n%s"
                 % (d.path.encode(), d.token.encode(), len(body), body[:50000]))
    link.close()
    time.sleep(1.5)
    assert len(d.model.seen) == count, "half a request was passed on as a whole one"


def many_at_once(d):
    def one(i):
        body = ask("echo", fill=100000 + i)
        reply = d.post(body)
        whole = json.load(reply)["sha"] == hashlib.sha256(body).hexdigest()
        reply = d.post(ask("chunked", 300000 + i))
        return whole and reply.status == 200 and hashlib.sha256(reply.read()).hexdigest() == digest(pieces(300000 + i))
    with ThreadPoolExecutor(48) as pool:
        results = list(pool.map(one, range(192)))
    assert all(results), results


def strangers_get_nothing(d):
    before = d.model.accepted
    code, out = d.curl("--data-binary", "{}", auth=False)
    assert code == 401
    code, out = d.curl("--data-binary", "{}", "-H", "Authorization: Bearer " + d.token + "x", auth=False)
    assert code == 401
    code, out = d.curl(path="/models")
    assert code in (404, 405), code
    assert d.model.accepted == before


GATEWAY = [requests_arrive_exactly, answers_arrive_exactly, statuses_and_encodings_pass, events_arrive_as_they_happen,
           one_connection_after_another, cut_answers_look_cut, slow_readers_slow_the_server, slow_servers_do_not_lose_bytes,
           leaving_early_ends_the_work, many_at_once, strangers_get_nothing]


# ---- what only Blood's own command line can be asked ------------------------

class Bench:
    def __init__(self, live, tls, ca):
        self.live, self.tls, self.ca, self.count = live, tls, str(ca), 0

    def gateway(self, model, host="localhost", local=True, **more):
        self.count += 1
        self.attempt = "g%d" % self.count
        return self.live.good("gateway", attempt=self.attempt, token=TOKEN, key=KEY, ttl_ms=600000, ca=self.ca, local=local,
                              upstream="https://%s:%d/v1" % (host, model.port), **more)

    def door(self, model, **more):
        return Door(self.gateway(model, **more)["base"], TOKEN, model, KEY, self.live.process.pid)

    def tool(self, port, **more):
        self.count += 1
        return self.live.good("tool", attempt="t%d" % self.count, tool="mail", token=REAL, ttl_ms=600000, ca=self.ca, local=True,
                              upstream="https://localhost:%d" % port, **more)


def names_that_lead_inside(b):
    """A public-looking name is judged by the address it leads to, whichever it tries."""
    listeners = [Model(b.tls, "0.0.0.0")]
    try:
        listeners.append(Model(b.tls, "::1", socket.AF_INET6))
    except OSError:
        print("  this machine has no IPv6 loopback")
    try:
        for model in listeners:
            for name in [*PRIVATE, OWN]:
                door = Door(b.gateway(model, name, local=False)["base"], TOKEN, model, KEY)
                began = time.monotonic()
                reply = door.post(ask("echo"))
                said = reply.read()
                why = b"not allowed"
                try:
                    socket.getaddrinfo(name, model.port, type=socket.SOCK_STREAM)
                except OSError:
                    # This system knows no address for such a name, so there is none to judge.
                    why = b"could not be reached"
                assert reply.status == 502 and why in said and time.monotonic() - began < 10, (name, reply.status, said)
                b.live.good("revoke", attempt=b.attempt)
            assert model.accepted == 0, "a connection reached a private address"
        # The very same servers answer when they are asked for as this computer itself.
        assert b.door(listeners[0]).post(ask("echo")).status == 200
    finally:
        for model in listeners:
            model.shutdown()


def certificates_are_checked(b):
    model = Model(b.tls)
    with tempfile.TemporaryDirectory() as other:
        prepare(Path(other))
        refused_by(b, model, other + "/ca.pem")
    model.shutdown()


def refused_by(b, model, authority):
    port = b.live.good("gateway", attempt="roots", token=TOKEN, key=KEY, ttl_ms=60000, local=True, ca=authority,
                       upstream="https://localhost:%d/v1" % model.port)["port"]
    reply = Door("http://127.0.0.1:%d/gateway" % port, TOKEN, model, KEY).post(ask("echo"))
    assert reply.status == 502 and not model.seen, "a key went to a server nobody vouched for"


def tools_take_every_method(b):
    model = Model(b.tls)
    lease = b.tool(model.port)
    base, fake = lease["base"] + "/api/v2/tool-proxy/mail", lease["token"]
    d = Door(base, fake, model, REAL, b.live.process.pid)

    def curl(*args, path="/x", **more):
        return d.curl(*args, path=path, auth=False, **more)
    bearer = ("-H", "Authorization: Bearer " + fake)
    for method in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        code, out = curl(*bearer, "-X", method, *(["--data-binary", "words"] if method != "GET" else []))
        got = json.loads(out.read_text())
        assert code == 200 and got["method"] == method and got["length"] == (0 if method == "GET" else 5), (method, got)
    assert model.seen[-1]["headers"]["authorization"] == "Bearer " + REAL
    code, _ = curl("-u", "me:" + fake)
    assert code == 200 and fake not in str(model.seen), "a stand-in reached the server"
    code, _ = curl(path="/x?access_token=" + fake)
    assert code == 200 and model.seen[-1]["path"].endswith("/x?access_token=" + REAL)
    code, out = curl(*bearer, path="/x?case=sized&n=70000001")
    assert code == 200 and file_digest(out) == digest(pieces(70000001))
    # curl does not know the length of what it reads from a pipe, so this one is chunked.
    given = subprocess.run([CURL, "-q", "-sS", *bearer, "-T", "-", base + "/up"], input=b"".join(pieces(20000001)), capture_output=True, timeout=60)
    assert json.loads(given.stdout) == {"length": 20000001, "sha": digest(pieces(20000001)), "method": "PUT"}, given
    code, out = curl(*bearer, "-I", path="/x?case=sized&n=1234")
    assert code == 200 and re.search(rb"(?im)^content-length: 1234\r$", out.read_bytes()), ("HEAD lost the size", out.read_bytes())
    model.shutdown()


async def both_ways_full(address, opened):
    """Neither side reads for a while, and both have much to say.

    The client has to read while a message of its own is stuck. The library's
    synchronous one cannot: with it both ends wait for ever, relay or not."""
    from websockets.asyncio.client import connect
    async with connect(address, **opened) as link:
        await link.send("flood")
        await link.send("slow")
        sent = [os.urandom(200000) for _ in range(60)]

        async def feed():
            for one in sent:
                await link.send(one)

        feeder = asyncio.create_task(feed())
        await asyncio.sleep(2)
        for i in range(400):
            assert await asyncio.wait_for(link.recv(), 30) == b"%06d" % i + BLOCK[:50000], i
        for one in sent:
            assert await asyncio.wait_for(link.recv(), 30) == one
        await feeder


def web_sockets(b):
    """A real client and a real server, with compression, large and split messages, pings and close codes."""
    from websockets.exceptions import ConnectionClosed, InvalidStatus
    from websockets.sync.client import connect
    from websockets.sync.server import serve
    kept = {}

    def handler(link):
        kept["headers"] = link.request.headers
        try:
            talk(link)
        except ConnectionClosed as end:
            kept["code"] = end.rcvd and end.rcvd.code

    def talk(link):
        for message in link:
            if message == "close please":
                link.close(4321, "as asked")
                return
            if message == "flood":
                for i in range(400):
                    link.send(b"%06d" % i + BLOCK[:50000])
                continue
            if message == "slow":
                time.sleep(3)
                continue
            link.send(message)

    with serve(handler, "127.0.0.1", 0, ssl=b.tls, max_size=None) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        lease = b.tool(server.socket.getsockname()[1])
        address = lease["base"].replace("http", "ws", 1) + "/api/v2/tool-proxy/mail/live"
        opened = dict(additional_headers={"Authorization": "Bearer " + lease["token"]}, max_size=None, open_timeout=20)
        for compression in ("deflate", None):
            with connect(address, compression=compression, **opened) as link:
                # The server answers the handshake before it runs its handler.
                assert eventually(lambda: "headers" in kept), "the server never saw the socket"
                assert kept.pop("headers")["Authorization"] == "Bearer " + REAL
                assert bool(link.protocol.extensions) == (compression is not None), "the extension was not agreed end to end"
                for message in ("", "caf\u00e9 \U0001f600", b"\x00\xff" * 3, os.urandom(65536), os.urandom(9000001), "w" * 200000):
                    link.send(message)
                    assert link.recv(30) == message
                link.send(iter(["a", "b", "c" * 70000]))
                assert link.recv(30) == "ab" + "c" * 70000
                assert link.ping().wait(10), "no pong"
                asyncio.run(both_ways_full(address, dict(opened, compression=compression)))
                link.send("close please")
                try:
                    link.recv(10)
                    raise AssertionError("the socket did not close")
                except ConnectionClosed as end:
                    assert end.rcvd.code == 4321 and end.rcvd.reason == "as asked", end
        with connect(address, **opened) as link:
            link.close(4000, "done")
        assert eventually(lambda: kept.get("code") == 4000), kept.get("code")
        try:
            connect(address, open_timeout=20)
            raise AssertionError("a socket opened without a token")
        except InvalidStatus as error:
            assert error.response.status_code == 401
        server.shutdown()


def slow_uploads_through_a_web_socket(b):
    """Only the way to the server is full. It reads late and in small steps, and gets every byte in order."""
    from websockets.sync.client import connect
    from websockets.sync.server import serve

    def handler(link):
        time.sleep(3)
        made, count = hashlib.sha256(), 0
        for message in link:
            if message == "that is all":
                link.send("%d %s" % (count, made.hexdigest()))
                continue
            made.update(message)
            if count // 100000 != (count + len(message)) // 100000:
                time.sleep(.01)
            count += len(message)

    with serve(handler, "127.0.0.1", 0, ssl=b.tls, max_size=None, compression=None) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        lease = b.tool(server.socket.getsockname()[1])
        address = lease["base"].replace("http", "ws", 1) + "/api/v2/tool-proxy/mail/live"
        for size in (1000, 16384, 70001):
            with connect(address, compression=None, max_size=None, open_timeout=20,
                         additional_headers={"Authorization": "Bearer " + lease["token"]}) as link:
                made, count = hashlib.sha256(), 0
                while count < 24000000:
                    message = os.urandom(size)
                    made.update(message)
                    count += size
                    link.send(message)
                link.send("that is all")
                assert link.recv(60) == "%d %s" % (count, made.hexdigest()), size


OWN_CASES = [names_that_lead_inside, certificates_are_checked, tools_take_every_method, web_sockets,
             slow_uploads_through_a_web_socket]


def run_cases(cases, subject, names=()):
    """Run them all and return the names of those that failed."""
    failed = []
    for run in cases:
        if names and run.__name__ not in names:
            continue
        began = time.monotonic()
        try:
            run(subject)
            print("PASS %s (%.1f s)" % (run.__name__, time.monotonic() - began), flush=True)
        except Exception:
            failed.append(run.__name__)
            print("FAIL %s (%.1f s)" % (run.__name__, time.monotonic() - began), flush=True)
            traceback.print_exc(limit=-4, file=sys.stdout)
            sys.stdout.flush()
    return failed


def main():
    runner, fixture = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    names, tls = sys.argv[3:], server_tls(fixture)
    with tempfile.TemporaryDirectory() as temp:
        live = Live(runner, "relay", Path(temp).resolve(), command=["live"])
        try:
            bench = Bench(live, tls, fixture / "ca.pem")
            failed = run_cases(GATEWAY, bench.door(Model(tls)), names)
            failed += run_cases(OWN_CASES, bench, names)
            output = live.finish()
        finally:
            live.kill()
    for secret in (TOKEN, KEY, REAL):
        assert secret.encode() not in output, "a credential was repeated"
    assert not failed, "failed: " + " ".join(failed)


if __name__ == "__main__":
    main()
