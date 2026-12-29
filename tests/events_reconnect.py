"""SSE reconnects observed on the managed runner's loopback connection."""
import json
import subprocess
import sys
import threading
import time
from urllib.parse import quote_plus

sys.dont_write_bytecode = True
import integration  # noqa: E402

ROUTE = "/api/v2/runners/me/events?"
OPAQUE = "scope /+?&"


class Stream(integration.API):
    def do_GET(self):
        if not self.path.startswith(ROUTE):
            return super().do_GET()
        hub = self.server
        assert self.headers.get("Accept") == "text/event-stream"
        index = len(hub.connections)
        hub.connections.append((time.monotonic(), self.path, self.headers.get_all("Last-Event-ID", [])))
        if index == len(hub.plan):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            hub.finished.set()
            hub.release.wait(10)
            return
        status, data, ending = hub.plan[index]
        if not status:
            # Transport failed before any HTTP response.
            self.close_connection = True
            return
        self.send_response(status)
        self.send_header("Content-Type", "text/event-stream")
        if ending != "hold":
            self.send_header("Content-Length", str(len(data) + (10 if ending == "cut" else 0)))
        self.end_headers()
        self.wfile.write(data)
        self.wfile.flush()
        if ending == "hold":
            # An expired event must force reconnect without awaiting EOF.
            hub.release.wait(10)


def exercise(plan, cursors):
    with integration.fixture() as hub:
        hub.finished = threading.Event()
        hub.plan = plan
        hub.RequestHandlerClass = Stream
        path = hub.root / "runner.json"
        path.write_text(json.dumps(dict(json.loads(path.read_text()), idle_exit_ms=45000)))
        with subprocess.Popen([integration.RUNNER, "run"], **hub.options) as child:
            try:
                assert hub.finished.wait(30), len(hub.connections)
                assert child.poll() is None and not hub.errors
                child.terminate()
                assert child.wait(timeout=8) == 0
            finally:
                hub.release.set()
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=5)
        assert len(hub.connections) == len(cursors)
        for (_, route, headers), cursor in zip(hub.connections, cursors):
            prefix = "" if cursor is None else "after=" + quote_plus(cursor) + "&"
            assert route == ROUTE + prefix + "kind=" + integration.KIND
            assert headers == ([] if cursor is None else [cursor])
        times = [item[0] for item in hub.connections]
        return [b - a for a, b in zip(times, times[1:])]


# The first complete response ends immediately after ready. Even if a
# gateway supplies a well-formed body, its status must win over those bytes.
ready = b'event: ready\r\ndata: {"seq":7}\r\n\r\n'
discard = b'event: runner\nid: 999\ndata: {"kind":"work"}\n\n'
delays = exercise([
    (200, ready + b'event: runner\nid: 999\ndata: {"seq":\n\n', "done"),
    (502, discard, "done"),
    (503, discard, "done"),
    (404, discard, "done"),
    (0, b"", "unreachable"),
    (504, discard, "done"),
], [None] + ["7"] * 6)
# Scheduler overhead is allowed on the upper edge. The fourth retry must
# take at least four seconds, even though it follows two quick retries.
assert 0.45 <= delays[0] < 2.5
assert 3.9 <= delays[3] < 10
assert all(0.9 <= delays[i] < 3.9 for i in (1, 2, 4, 5))
print("PASS early EOF, gateway and transport caps, ordinary HTTP backoff", flush=True)

delays = exercise([
    (200, ready + b'event: runner\nid: 0008\ndata: {"kind":"capacity"}\n\n'
     b'event: runner\nid: 9\ndata: {"kind":"partial"}\n', "cut"),
    (200, b'event: ready\ndata: {"seq":19,"after":8,"release":"new"}\n\n'
     b'event: screen_open\nid: scope /+?&\n\n'
     b'event: expired\n\n' + discard, "hold"),
], [None, "0008", OPAQUE])
assert 0.45 <= delays[0] < 2.5 and 0.9 <= delays[1] < 3.9
print("PASS truncated tail, exact cursor header and query, expiry before EOF")
