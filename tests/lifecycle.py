"""Black-box lifecycle tests with synthetic child processes and a loopback updater."""

import json
import os
import subprocess
import sys
import tempfile
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread


def exercise(*events):
    with tempfile.TemporaryDirectory() as tmp:
        result = subprocess.run(
            [Path(sys.argv[1]).resolve(), "lifecycle"], cwd=tmp,
            env={"HOME": tmp, "PATH": os.defpath},
            input="".join(json.dumps(e) + "\n" for e in events),
            capture_output=True, text=True, timeout=15, check=True,
        )
        frames = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
        assert len(frames) == len(events)
        return frames


def handoff():
    events = [
        dict(op="acquire"), dict(op="stop", reason="quarantine"),
        dict(op="interrupt_ack"), dict(op="release"),
        dict(op="complete", now_ms=500), dict(op="release"),
        dict(op="renew", result="lost"), dict(op="acquire", attempt="a2"),
        dict(op="complete", attempt="a2"), dict(op="release", attempt="a2", background=True),
        dict(op="finish", attempt="a2"), dict(op="finish"), dict(op="end_attempt"),
        dict(op="end_attempt", attempt="a2"),
    ]
    frames = exercise(*events)
    assert frames[1]["attempts"][0]["owner"]["reason"] == "quarantine"
    assert frames[3]["result"] == "waiting"
    assert frames[6]["result"] == "lost"
    assert frames[7]["result"] == "reused"
    assert frames[-2]["working"] == ["a2"]
    assert frames[-2]["keeper"]["stops"] == []
    assert frames[-1]["keeper"]["stops"] == [1]


def concurrent():
    events = [dict(op="settings", limit=30)]
    for op in ("acquire", "complete", "release", "finish"):
        events.extend(dict(op=op, attempt=f"a{i}", thread=f"t{i}") for i in range(30))
    events.extend([dict(op="prune", now_ms=119999), dict(op="prune", now_ms=120000)])
    frames = exercise(*events)
    assert len(frames[-2]["keeper"]["kept"]) == 30
    assert sorted(frames[-1]["keeper"]["stops"]) == list(range(1, 31))


def updates():
    poll = dict(op="poll", desired="0.3.47")
    reply = dict(op="reply")
    claim = dict(op="claim")
    frames = exercise(
        dict(op="settings", installed="0.3.46", response=409),
        poll, reply, poll, claim, reply, claim, dict(op="status", status="unreachable"),
        poll, reply, claim, dict(op="status", status="rolled_back", target="v0.3.47"),
        poll, reply, claim,
    )
    assert frames[4]["result"] == "launch" and frames[6]["result"] == "blocked"
    assert frames[10]["result"] == "blocked"
    assert frames[-1]["result"] == "claim"
    assert frames[-1]["updater"]["launches"] == 1
    assert frames[-1]["follower"]["state"] == "rolled_back"
    frames = exercise(
        dict(op="settings", kind="linux", response=503),
        poll, reply, claim, dict(op="poll", desired="0.3.47", now_ms=120000),
        reply, claim, dict(op="poll", desired="0.3.47", now_ms=420000), reply, claim,
        dict(op="poll", desired="0.3.48"), reply,
    )
    assert frames[3]["follower"]["retry_ms"] == 120000
    assert frames[6]["follower"]["retry_ms"] == 420000
    assert frames[9]["follower"]["state"] == "blocked"
    assert frames[-1]["follower"]["state"] == "waiting"
    assert frames[-1]["follower"]["delays"] == 0


def graceful_drain():
    frames = exercise(
        dict(op="drain", action="start"),
        dict(op="drain", action="register", attempt="a2"),
        dict(op="drain", action="begin", limit_ms=1000),
        dict(op="claim"),
        dict(op="drain", action="due", attempt="a2"),
        dict(op="drain", action="due", now_ms=1000),
        dict(op="drain", action="shutdown"),
        dict(op="drain", action="end"),
        dict(op="claim"),
    )
    assert frames[3]["result"] == frames[-1]["result"] == "blocked"
    assert frames[-1]["drain"]["turns"] == {"a1": "yielded", "a2": "returned"}
    assert frames[-1]["drain"]["handed_back"] == 2


class Updater(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path != "/status":
            self.send_error(404)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(self.server.status).encode())

    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path != "/update" or payload != {"version": "0.3.47"}:
            self.send_error(400)
            return
        self.server.launches += 1
        self.server.status = {"status": "restarting", "target": "v0.3.47"}
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")


def loopback():
    # The test owns the transport. The Blood CLI owns the decisions. A frozen
    # status read comes back after the launch it must not undo.
    with HTTPServer(("127.0.0.1", 0), Updater) as server:
        server.launches = 0
        server.status = {"status": "healthy", "target": "v0.3.46"}
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()

        def call(method, path, payload=None):
            conn = HTTPConnection(*server.server_address, timeout=5)
            try:
                conn.request(method, path, body=None if payload is None else json.dumps(payload))
                response = conn.getresponse()
                assert response.status == 200
                return json.loads(response.read())
            finally:
                conn.close()

        try:
            status = call("GET", "/status")
            events = [
                dict(op="settings", installed="0.3.46"),
                dict(op="status", **status), dict(op="poll", desired="0.3.47"), dict(op="reply"),
                dict(op="status", **call("GET", "/status")),
                dict(op="poll", desired="0.3.47"), dict(op="claim"),
            ]
            launch = exercise(*events)[-1]
            assert launch["result"] == "launch"
            call("POST", "/update", {"version": launch["follower"]["target"]})
            frames = exercise(
                *events, dict(op="reply"), dict(op="claim"),
                dict(op="status", **call("GET", "/status")),
                dict(op="poll", desired="0.3.47"), dict(op="reply"), dict(op="claim"),
            )
            assert frames[len(events) + 1]["result"] == frames[-1]["result"] == "blocked"
            assert frames[-1]["updater"]["launches"] == server.launches == 1
        finally:
            server.shutdown()
            worker.join()


if __name__ == "__main__":
    for test in (handoff, concurrent, updates, graceful_drain, loopback):
        test()
        print("PASS", test.__name__)
