"""Exercise the executable against a private loopback hub and a fake CLI."""
from collections import defaultdict, deque
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

PLATFORM = "darwin" if sys.platform == "darwin" else "linux"
KIND = "mac" if PLATFORM == "darwin" else PLATFORM
RUNNER = Path(sys.argv[1]).resolve()
VERSION = os.environ.get("BUILT_VERSION", "0.5.4")  # the release this runner was built as
FAKE = Path(__file__).with_name("fake-provider")


# Adapted from Tico runner_support/release_update.py at c4cf6bd11319fd04
# (Apache-2.0). Use the updater's exact read URI and SQL in a new connection
# on every observation. No updater code or installer runs here.
def in_flight(directory):
    with closing(sqlite3.connect("file:" + str(Path(directory) / "runner.sqlite") + "?mode=ro", uri=True)) as db:
        return db.execute("SELECT count(*) FROM attempts WHERE phase IN ('claimed','running')").fetchone()[0]


class API(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        hub = self.server
        payload = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path.endswith("/complete") and hasattr(hub, "completion_bytes"):
            hub.completion_bytes.append((self.headers.get("Idempotency-Key"), payload))
        if self.path.endswith("/late-reply") and hasattr(hub, "wake_bytes"):
            hub.wake_bytes.append((self.headers.get("Idempotency-Key"), payload))
        data = json.loads(payload or b"{}")
        if self.path.endswith("/events") and hasattr(hub, "event_probe"):
            hub.event_probe(self.path[8:], self.headers.get("Idempotency-Key"), payload, data, time.monotonic_ns())
        assert self.headers.get("Authorization") == "Bearer synthetic"
        assert self.path.startswith("/api/v2/")
        key = self.headers.get("Idempotency-Key")
        if self.path.startswith("/api/v2/runners/me/events?"):
            if hub.mode == "stream-events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                hub.stream(self.path, self.wfile)
            else:
                # The runner drops an unsupported event stream at the headers.
                # A generated HTML error body races its disconnect.
                try:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                except (ConnectionResetError, BrokenPipeError):
                    pass
            return
        status, body = hub.handle(self.path[8:], data, key)
        if status is None and hasattr(hub, "lost_reply"):
            self.close_connection = True
            self.connection.shutdown(1)
            hub.lost_reply(self.path[8:])
            return
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        try:
            self.wfile.write(json.dumps(body).encode())
        except (BrokenPipeError, ConnectionResetError):
            pass

    do_POST = do_GET


class Hub(ThreadingHTTPServer):
    def __init__(self, prompts, mode):
        super().__init__(("127.0.0.1", 0), API)
        self.mode = mode
        self.pending = deque(prompts)
        self.events = defaultdict(dict)
        self.completions = {}
        self.frames = {}
        self.posts = defaultdict(list)
        self.first_post = threading.Event()
        self.release = threading.Event()
        self.claims = 0
        self.starts = {}
        self.errors = []
        self.acks = []
        self.heartbeat = 0
        self.active_reads = []
        self.connections = []

    def stream(self, path, out):
        self.connections.append(path)
        if len(self.connections) == 1:
            assert path.endswith(f"?kind={KIND}")
            out.write(b'event: ready\r\ndata: {"seq":2}\r\n\r\n')
            out.write(b'event: runner\nid: 3\ndata: {"kind":"capacity"}\n\n')
            return
        assert path.endswith(f"?after=3&kind={KIND}")
        out.write(b'event: ready\ndata: {"seq":3,"after":3}\n\n')
        self.pending.append("event-driven")
        out.write(b'event: runner\nid: 4\ndata: {"ki')
        out.flush()
        time.sleep(0.04)
        out.write(b'nd":"work","bots":["bot1"]}\n\n')
        self.release.wait(6)


    def handle_error(self, request, client_address):
        self.errors.append(str(sys.exc_info()[1]))
        super().handle_error(request, client_address)

    def handle(self, path, data, key):
        if path == "runners/assignments":
            return 200, [{"bot": "fixture", "runner_id": "test", "config": {"harness": "pi"}}]
        if path == "runners/eligible":
            return 200, [{"team": "dev", "bot": "other", "generation": 5}]
        if path == "runners/adopt":
            assert data == {"bot": "other", "expected_generation": 5}
            return 200, {}
        if path == "runners/heartbeat":
            assert data["version"] == VERSION and data["platform"] == PLATFORM
            self.heartbeat += 1
            return 200, {"turns_at_once": 3}
        if path == "jobs/claim":
            assert key and data["next_run"]
            if self.mode == "resume" and self.claims != len(self.completions):
                return 200, {"attempt": None}
            if not self.pending:
                return 200, {"attempt": None}
            self.claims += 1
            aid = f"a{self.claims}"
            return 200, {"attempt": {"id": aid, "bot": "fixture" if self.mode == "resume" else f"bot{self.claims}", "config": {"harness": "pi"},
                                     "lease_seconds": 60, "message": {"body": self.pending.popleft(),
                                     "conversation_id": "main"}}}
        root, aid, action = path.split("/", 2)
        assert root == "attempts"
        if action in ("started", "inputs", "renew") and self.mode in ("restart", "steer", "lost"):
            # Each fixture below leases exactly one job. The first observation
            # is before the start acknowledgement, all others after admission.
            self.active_reads.append((action, in_flight(self.root)))
            assert self.active_reads[-1][1] == 1
        if action == "skills":
            return 404, {}
        if action == "started":
            assert key == f"started:{aid}"
            self.starts[aid] = data["thread_id"]
            return 200, {}
        if action == "inputs":
            if self.mode == "steer":
                return 200, {"messages": [{"id": "m1", "body": "continued"}]}
            return 200, {"stop": self.mode == "stop"}
        if action == "inputs/m1/ack":
            self.acks.append(key)
            return 200, {}
        if action == "renew":
            return (409, {"code": "stale_lease"}) if self.mode == "lost" else (200, {})
        if action == "events":
            if self.mode == "delayed" and aid == "a1" and not self.posts[aid]:
                assert self.release.wait(1.8), "first upload blocked another turn"
            rows = data["events"]
            assert 0 < len(rows) <= 100
            assert key == f"events:{aid}:{rows[0]['seq']}:{rows[-1]['seq']}"
            self.posts[aid].append(key)
            if key in self.frames:
                assert self.frames[key] == data
            self.frames[key] = data
            for row in rows:
                seq = row["seq"]
                if seq in self.events[aid]:
                    assert self.events[aid][seq] == row
                else:
                    assert seq == len(self.events[aid]) + 1
                    self.events[aid][seq] = row
            if len(self.posts[aid]) == 1:
                self.first_post.set()
                if self.mode == "retry":
                    return 503, {"code": "busy"}
                if self.mode == "restart":
                    self.release.wait(5)
            return 200, {"ack_seq": rows[-1]["seq"]}
        if action == "complete":
            if self.mode == "lost":
                assert data["outcome"] == "failed"
                assert data["text"] == "Computer lost or heartbeat stopped (execution lease expired)"
                assert key == "complete:a1" and in_flight(self.root) == 0
                self.loss_result = data
                return 409, {"code": "stale_lease"}
            if self.mode in ("restart", "steer"):
                assert in_flight(self.root) == 0
            if self.mode == "delayed" and aid == "a2":
                self.release.set()
            assert key == f"complete:{aid}"
            assert data["last_seq"] == len(self.events[aid])
            assert self.completions.setdefault(aid, data) == data
            return 200, {}
        raise AssertionError(action)


@contextmanager
def fixture(prompts=(), mode="normal", *, tls=None):
    with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as scratch:
        root = Path(scratch)
        (root / ".synthetic").touch()
        shutil.copy(FAKE, root / "fake-provider")
        (root / "fake-provider").chmod(0o700)
        hub = Hub(prompts, mode)
        if tls:
            # Complete handshakes in the request threads. The runner opens
            # an event stream and can issue a blocking heartbeat while its
            # stream handshake still needs another scheduler iteration.
            hub.socket = tls.wrap_socket(hub.socket, server_side=True, do_handshake_on_connect=False)
        thread = threading.Thread(target=hub.serve_forever, kwargs={"poll_interval": 0.05})
        thread.start()
        (root / "runner.json").write_text(json.dumps({
            "url": f"http://127.0.0.1:{hub.server_port}", "runner_id": "test", "token": "synthetic",
            "fixture_supervised": True, "turns_at_once": 3, "idle_exit_ms": 2700 if mode == "stream-events" else 400,
        }))
        hub.root = root
        hub.options = {"cwd": scratch, "env": {"HOME": scratch, "PATH": "/usr/bin:/bin"}}
        try:
            yield hub
            assert not hub.errors, hub.errors
        finally:
            hub.release.set()
            hub.shutdown()
            thread.join()
            hub.server_close()


def run(hub):
    subprocess.run([RUNNER, "run"], **hub.options, check=True, timeout=35)
    assert not hub.errors and hub.heartbeat


def stalled_ack():
    with fixture(["stalled"]) as hub:
        normal = hub.handle
        calls = []
        write_lock = threading.Event()
        progressed = threading.Event()
        failures = []

        def stall():
            with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
                db.execute("BEGIN IMMEDIATE")
                write_lock.set()
                if not progressed.wait(2):
                    failures.append("next upload waited for the receipt writer")
                db.rollback()

        def handle(path, data, key):
            if not path.endswith("/events"):
                return normal(path, data, key)
            events = data["events"]
            start, last = events[0]["seq"], events[-1]["seq"]
            assert key == f"events:a1:{start}:{last}"
            if not calls and len(events) < 4:
                return normal(path, data, key)
            calls.append((start, last))
            if len(calls) == 1:
                return 413, {}
            if len(calls) == 2:
                a, b = calls[0]
                assert start == a and len(events) == (b - a + 1) // 2
                # Ensure the producer has completed before contending with
                # only the ack writer. The next prefix is already durable.
                with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
                    end = time.monotonic() + 5
                    while not db.execute("SELECT completion FROM attempts").fetchone()[0]:
                        assert time.monotonic() < end
                        time.sleep(0.01)
                threading.Thread(target=stall).start()
                assert write_lock.wait(2)
                normal(path, data, key)
                return 200, {"ack_seq": start}
            if len(calls) == 3:
                assert start == calls[1][0] + 1
                with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
                    assert db.execute("SELECT ack FROM attempts").fetchone()[0] < start - 1
                progressed.set()
            return normal(path, data, key)

        hub.handle = handle
        run(hub)
        assert progressed.is_set() and not failures
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            saved = db.execute("SELECT seq,kind,payload FROM events ORDER BY seq").fetchall()
            assert db.execute("SELECT phase,ack FROM attempts").fetchone() == ("synced", len(saved))
        assert list(hub.events["a1"].values()) == [
            dict(seq=seq, kind=kind, payload=json.loads(payload)) for seq, kind, payload in saved]
        print("PASS HTTP 413 prefix split, partial acknowledgement and locked receipt writer", flush=True)


def upload_retries(delay_ms=None, *, controls=False):
    with fixture(["stream-controls" if controls else "stream"], "retry") as hub:
        normal = hub.handle
        arrivals = []
        if delay_ms is not None:
            path = hub.root / "runner.json"
            config = json.loads(path.read_text())
            config["upload_retry_ms"] = delay_ms
            path.write_text(json.dumps(config))

        def handle(path, data, key):
            if path != "attempts/a1/events":
                return normal(path, data, key)
            if len(arrivals) < 3:
                arrivals.append(time.monotonic_ns())
            # The hub accepts the first prefix but replies 503. In the custom
            # case also send an invalid ack on the second copy of that prefix.
            response = normal(path, data, key)
            if delay_ms is not None and len(hub.posts["a1"]) == 2:
                return 200, {"ack_seq": 0}
            return response

        hub.handle = handle
        run(hub)
        attempts = 2 if delay_ms is None else 3
        posts = hub.posts["a1"]
        # A retry also carries what the turn wrote since. The hub compares the rows it already has.
        ranges = [tuple(map(int, key.split(":")[2:])) for key in posts[:attempts]]
        assert all(first == 1 for first, _ in ranges) and ranges == sorted(ranges), ranges
        gaps = [(arrivals[i] - arrivals[i-1]) / 1e6 for i in range(1, attempts)]
        # Include HTTP and scheduler overhead. A hard-coded second must fail
        # the short-delay case even if the runner otherwise recovers.
        lower, upper = (1000, 4000) if delay_ms is None else (delay_ms, 950)
        assert all(lower <= ms < upper for ms in gaps), (delay_ms, gaps)
        assert hub.completions["a1"]["outcome"] == "completed"
        text = [r["payload"]["text"] for r in hub.events["a1"].values() if r["kind"] == "delta"]
        expected = [f"λ{i}" for i in range(1200)]
        assert "".join(text) == "".join(expected)
        # The first read may already contain multiple complete deltas.
        ends, at = set(), 0
        for piece in expected:
            at += len(piece)
            ends.add(at)
        at = 0
        for row in text:
            at += len(row)
            assert row and at in ends and len(row.encode()) <= 16384
        if controls:
            assert text == expected
        else:
            assert 1 <= len(text) < len(expected)
        print("PASS exact UTF-8 across", len(text), "delta rows", flush=True)
        print("PASS backpressure, ambiguous upload, ordered UTF-8, upload_retry_ms",
              delay_ms if delay_ms is not None else "default", "elapsed_ms", gaps, flush=True)


def main():
    from settlement import settlement
    settlement()
    stalled_ack()
    with fixture() as hub:
        status = subprocess.check_output([RUNNER, "--config", "runner.json", "status"], **hub.options)
        assert json.loads(status)["eligible"][0]["generation"] == 5
        subprocess.run([RUNNER, "adopt", "--team", "dev"], **hub.options, check=True)
        run(hub)
        assert not hub.starts and not hub.completions
        print("PASS idle, status, generation-fenced adoption", flush=True)
    with fixture([], "stream-events") as hub:
        # Allow startup and stream setup in addition to the 1–2 s reconnect
        # jitter. Require the resumed cursor and the split event on the wire.
        config = hub.root / "runner.json"
        config.write_text(json.dumps(dict(json.loads(config.read_text()), idle_exit_ms=5000)))
        run(hub)
        assert "a1" in hub.completions, (len(hub.connections), hub.claims, hub.heartbeat)
        assert hub.completions["a1"]["text"] == "event-driven"
        assert len(hub.connections) == 2
        print("PASS incremental SSE, reconnect cursor and targeted claim", flush=True)
    with fixture(["first", "second", "third"]) as hub:
        run(hub)
        assert len(hub.completions) == 3
        for i, word in enumerate(("first", "second", "third"), 1):
            c = hub.completions[f"a{i}"]
            assert (c["outcome"], c["text"]) == ("completed", word)
        print("PASS three simultaneous turns", flush=True)
    with fixture(["first", "second"], "resume") as hub:
        run(hub)
        assert hub.completions["a2"]["text"] == "second"
        assert hub.starts["a1"] == hub.starts["a2"]
        assert (hub.root / "launches").read_text().splitlines() == ["started"]
        print("PASS same process and session for two turns", flush=True)
    with fixture(["lease-check-a1", "lease-check-a2", "lease-check-a3"], "resume") as hub:
        handle = hub.handle

        def grants(path, data, key):
            status, answer = handle(path, data, key)
            if path == "jobs/claim" and answer["attempt"]:
                answer["attempt"].update(hub_mcp=False, github_repository="team/demo",
                    fixture_grants=[dict(env="FIXTURE_REPORT", revision=4, source="mock-reference", resolved=True),
                                    dict(env="FIXTURE_HELD", source="synthetic", held=True),
                                    dict(env="PATH", source="synthetic")])
                if hub.claims == 3:
                    answer["attempt"]["fixture_grants"].append(dict(env="FIXTURE_MORE", source="synthetic"))
            return status, answer

        hub.handle = grants
        run(hub)
        assert [row["outcome"] for row in hub.completions.values()] == ["completed"] * 3
        assert (hub.root / "launches").read_text().splitlines() == ["started"] * 2
        assert not list(hub.root.glob(".turn-*"))
        print("PASS transient lease markers, environment filtering and warm reuse fences", flush=True)
    with fixture(["slow", "ready"], "delayed") as hub:
        run(hub)
        assert list(hub.completions) == ["a2", "a1"]
        print("PASS one blocked upload does not hold up another turn", flush=True)
    upload_retries()
    upload_retries(125)
    upload_retries(controls=True)
    with fixture(["wait"], "restart") as hub:
        with subprocess.Popen([RUNNER, "run"], **hub.options) as child:
            try:
                assert hub.first_post.wait(5)
                assert in_flight(hub.root) == 1
                other = subprocess.run([RUNNER, "run"], **hub.options, capture_output=True, timeout=3)
                assert other.returncode == 2
            finally:
                child.kill()
                child.wait()
                hub.release.set()
        assert hub.active_reads[0] == ("started", 1)
        assert in_flight(hub.root) == 1
        run(hub)
        assert in_flight(hub.root) == 0
        assert hub.posts["a1"][0] == hub.posts["a1"][1]
        assert hub.completions["a1"]["outcome"] == "interrupted"
        assert hub.claims == 1
        print("PASS process lock and SIGKILL after accepted upload", flush=True)
    for mode, prompt, outcome in (("crash", "crash", "failed"), ("steer", "wait", "completed"),
                                  ("stop", "wait", "interrupted"), ("lost", "wait", None)):
        with fixture([prompt], mode) as hub:
            run(hub)
            if mode in ("steer", "lost"):
                assert hub.active_reads[0] == ("started", 1)
                assert ("inputs", 1) in hub.active_reads
                assert in_flight(hub.root) == 0
            if mode == "steer":
                assert hub.acks == ["input-ack:a1:m1"]
            if mode == "lost":
                assert ("renew", 1) in hub.active_reads
                with sqlite3.connect(hub.root / "runner.sqlite") as db:
                    phase, receipt = db.execute("SELECT phase,completion FROM attempts").fetchone()
                    assert phase == "historical" and json.loads(receipt) == hub.loss_result
                assert not hub.completions
            else:
                assert hub.completions["a1"]["outcome"] == outcome
            print("PASS", mode, flush=True)


if __name__ == "__main__":
    main()
