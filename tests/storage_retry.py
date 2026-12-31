"""AC6 and AC7 from Tico runner-rs/src/upload_pace/streamed.rs, Apache-2.0.

This is a correctness test. It contributes no observations to the timing study.
"""
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import threading


ATTEMPT = "a-bench-00"


def expected_rows():
    rows = []

    def append(kind, **payload):
        rows.append({"seq": len(rows) + 1, "kind": kind, "payload": payload})

    append("status", waiting="")
    for i in range(150):
        if i in (50, 100):
            for phase in ("started", "completed"):
                append("tool", item_id=f"call_{i}", name="shell", phase=phase)
        append("delta", text=f"Acme renewal line {i:05} is on track. ")
    append("message", text="Acme's renewal summary is ready.", final=True)
    append("tokens", input=1200, output=3400)
    append("status", done=True)
    return rows


def exact(rows):
    # Python's ordinary equality would accept 1 in place of true.
    return json.dumps(rows, sort_keys=True, separators=(",", ":"), allow_nan=False)


class Endpoint(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        hub = self.server
        try:
            assert self.headers.get("Authorization") == "Bearer synthetic"
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            path = f"/api/v2/attempts/{ATTEMPT}/"
            if self.path == path + "inputs":
                status, answer = 200, {"stop": False}
            else:
                assert self.path == path + "events"
                status, answer = hub.accept_batch(self.headers.get("Idempotency-Key"), body)
                if status is None:
                    # The write committed. End the connection without a single
                    # HTTP response byte, unlike the earlier explicit refusal.
                    self.close_connection = True
                    return
        except Exception as exc:
            hub.errors.append(type(exc).__name__)
            status, answer = 409, {"code": "invalid_upload"}
        encoded = json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)


class Hub(HTTPServer):
    def __init__(self, fail):
        super().__init__(("127.0.0.1", 0), Endpoint)
        self.fail = fail
        self.attempts = []
        self.stored = []
        self.acks = []
        self.errors = []
        self.replayed = []

    def accept_batch(self, key, body):
        rows = body["events"]
        assert 1 <= len(rows) <= 100
        lo, hi = rows[0]["seq"], rows[-1]["seq"]
        assert key == f"events:{ATTEMPT}:{lo}:{hi}"
        assert [row["seq"] for row in rows] == list(range(lo, hi + 1))
        self.attempts.append((key, exact(body)))
        number = len(self.attempts)
        if self.fail and number == 1:
            assert not self.stored
            return 503, {"code": "busy"}
        for row in rows:
            seq = row["seq"]
            if seq <= len(self.stored):
                assert exact(self.stored[seq - 1]) == exact(row)
                self.replayed.append(seq)
            else:
                assert seq == len(self.stored) + 1
                self.stored.append(row)
        if self.fail and number == 2:
            assert self.stored == rows and not self.acks
            return None, None
        self.acks.append(len(self.stored))
        return 200, {"ack_seq": self.acks[-1]}


def deliver(binary, policy):
    adaptive = policy == "adaptive"
    with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as work, Hub(adaptive) as hub:
        root = Path(work)
        (root / ".synthetic").touch()
        config = root / "runner.json"
        config.write_text(json.dumps({"runner_id": "test", "token": "synthetic",
                                      "url": f"http://127.0.0.1:{hub.server_port}",
                                      "synthetic": {"retry_fixture": True}}))
        config.chmod(0o600)
        worker = threading.Thread(target=hub.serve_forever, kwargs={"poll_interval": 0.01})
        worker.start()
        try:
            raw = subprocess.check_output([binary, "bench-http", "1", policy], timeout=25, cwd=root,
                                          env={"HOME": work, "PATH": "/usr/bin:/bin"})
        finally:
            hub.shutdown()
            worker.join()

        assert not hub.errors, hub.errors
        # First delta, four tool rows and the two final controls.
        stamps = json.loads(raw)["stamps"]
        due = {seq: when for lane, seq, when, *_ in stamps if lane == 0}
        assert len(stamps) == 7
        assert {seq: t - due[2] for seq, t in due.items()} == {
            2: 0, 52: 150000, 53: 153000, 104: 306000, 105: 309000, 156: 462000, 158: 462000}
        assert len(hub.attempts) - len(hub.acks) == (2 if adaptive else 0)
        assert hub.acks and hub.acks == sorted(hub.acks)
        if adaptive:
            assert len(hub.attempts) >= 3
            # A retry starts at the same row and also carries what was written since.
            tries = [json.loads(body)["events"] for _, body in hub.attempts[:3]]
            assert all(after[:len(before)] == before for before, after in zip(tries, tries[1:]))
            assert hub.replayed == list(range(1, hub.acks[0] + 1))
        else:
            assert not hub.replayed
        with closing(sqlite3.connect((root / "runner.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
            assert db.execute("SELECT id,phase,ack FROM attempts").fetchall() == [
                (ATTEMPT, "synced", len(hub.stored))]
            rows = db.execute("SELECT seq,kind,payload FROM events WHERE attempt_id=? ORDER BY seq", (ATTEMPT,))
            local = [dict(seq=n, kind=k, payload=json.loads(p)) for n, k, p in rows]
        assert hub.acks[-1] == len(local) == 158
        assert exact(local) == exact(hub.stored) == exact(expected_rows())
        return exact(hub.stored), hub.acks[-1]


def compare_delivery(binary):
    baseline = deliver(binary, "fixed")
    replayed = deliver(binary, "adaptive")
    assert baseline == replayed
