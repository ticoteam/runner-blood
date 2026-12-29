"""Hosted loopback comparison with runner-rs/src/upload_pace/streamed.rs.

The synthetic schedule and writer costs follow Tico c4cf6bd113 (Apache-2.0).
Each measured runner gets a fresh Python hub process and SQLite database.
"""
import argparse
from collections import Counter
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import resource
import sqlite3
from statistics import median
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ci"))
from meter import measure


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def now_us():
    return time.clock_gettime_ns(time.CLOCK_MONOTONIC) // 1000


def schedule():
    rows = []

    def add(kind, **payload):
        rows.append(dict(seq=len(rows) + 1, kind=kind, payload=payload))

    add("status", waiting="")
    for n in range(2000):
        if n and n % 400 == 0:
            for phase in ("started", "completed"):
                add("tool", item_id=f"call_{n}", name="shell", phase=phase)
        add("delta", text=f"Acme renewal line {n:05} is on track. ")
    add("message", text="Acme's renewal summary is ready.", final=True)
    add("tokens", input=1200, output=3400)
    add("status", done=True)
    check(len(rows) == 2012, "unexpected schedule length")
    return rows


EXPECTED = schedule()
CONTROLS = {r["seq"] for r in EXPECTED if r["seq"] > 1 and r["kind"] not in ("delta", "tokens")}
FIRST = next(r["seq"] for r in EXPECTED if r["kind"] == "delta")


class Endpoint(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        try:
            check(self.headers.get("Authorization") == "Bearer synthetic", "unexpected authorization")
            length = int(self.headers.get("Content-Length", 0))
            check(0 <= length <= 1_800_000, "oversize HTTP request")
            body = json.loads(self.rfile.read(length) or b"{}")
            key = self.headers.get("Idempotency-Key")
            arrived = now_us()  # After body decoding and before waiting for the shared writer.
            answer = self.server.accept_request(self.path, body, key, arrived, length)
            data = json.dumps(answer, separators=(",", ":")).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except Exception as exc:
            self.server.errors.append(type(exc).__name__)
            self.close_connection = True
            try:
                self.send_error(409, "invalid synthetic upload")
            except OSError:
                pass


class PersistentEndpoint(Endpoint):
    """Keep each connection open, as the HTTP/1.0 default never does."""
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True  # Headers and body leave in separate writes.


class Hub(ThreadingHTTPServer):
    request_queue_size = 128
    daemon_threads = False

    def __init__(self, turns, keep_alive=False):
        super().__init__(("127.0.0.1", 0), PersistentEndpoint if keep_alive else Endpoint)
        self.connections = 0
        self.writer = threading.Lock()
        self.ids = [f"a-bench-{i:02}" for i in range(turns)]
        self.events = {aid: [] for aid in self.ids}
        self.arrivals = {}
        self.uploads = Counter()
        self.polls = Counter()
        self.upload_us = []
        self.poll_us = []
        self.body_bytes = []
        self.batch_sizes = []
        self.errors = []

    def process_request(self, request, client_address):
        self.connections += 1  # Only the accept loop gets here.
        super().process_request(request, client_address)

    def accept_request(self, path, body, key, arrived, length):
        parts = path.split("/")
        check(len(parts) == 6 and parts[:4] == ["", "api", "v2", "attempts"], "unexpected endpoint")
        aid, op = parts[-2:]
        check(aid in self.events, "unknown attempt")
        with self.writer:
            if op == "inputs":
                time.sleep(0.0015)
                self.polls[aid] += 1
                self.poll_us.append(now_us() - arrived)
                return {"stop": False}
            check(op == "events", "unexpected method")
            rows = body["events"]
            check(0 < len(rows) <= 100, "bad prefix size")
            check(key == f"events:{aid}:{rows[0]['seq']}:{rows[-1]['seq']}", "bad idempotency key")
            time.sleep((3000 + 15 * len(rows)) / 1_000_000)
            stored = self.events[aid]
            for row in rows:
                seq = row["seq"]
                check(type(seq) is int and seq == len(stored) + 1, "duplicate or gap")
                stored.append(row)
                if seq == FIRST or seq in CONTROLS:
                    self.arrivals[aid, seq] = arrived
            self.uploads[aid] += 1
            self.body_bytes.append(length)
            self.batch_sizes.append(len(rows))
            self.upload_us.append(now_us() - arrived)
            return {"ack_seq": rows[-1]["seq"]}


def verify(root, hub):
    check(not hub.errors, f"HTTP handler errors {Counter(hub.errors)}")
    check(set(hub.polls) == set(hub.ids), "missing per-attempt input poll")
    # Normal dictionary equality alone considers True equal to 1.
    def canonical(rows):
        return json.dumps(rows, sort_keys=True, allow_nan=False, separators=(",", ":"))

    expected = canonical(EXPECTED)
    uri = (root / "runner.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        expected_ack = {aid: len(EXPECTED) for aid in hub.ids}
        check(dict(db.execute("SELECT id,ack FROM attempts")) == expected_ack, "final ack mismatch")
        check(db.execute("SELECT count(*) FROM events").fetchone()[0] == len(EXPECTED) * len(hub.ids),
              "unexpected event count")
        for aid in hub.ids:
            events = db.execute("SELECT seq,kind,payload FROM events WHERE attempt_id=? ORDER BY seq", (aid,))
            recorded = [dict(seq=seq, kind=kind, payload=json.loads(payload)) for seq, kind, payload in events]
            check(canonical(recorded) == expected == canonical(hub.events[aid]), f"lossless replay failed for {aid}")


def percentile(values, p):
    check(values, "missing timing samples")
    return sorted(values)[(len(values) * p + 99) // 100 - 1]


def metrics(hub, result):
    turns = len(hub.ids)
    expected = {(aid, seq) for aid in hub.ids for seq in CONTROLS | {FIRST}}
    check(len(CONTROLS) == 10 and set(hub.arrivals) == expected, "missing hub timestamps")
    first, controls, committed_first, committed_controls = [], [], [], []
    first_delay, control_delay, scheduled_first, scheduled_controls = [], [], [], []
    origins = set()
    for lane, seq, due, emitted, committed in result["stamps"]:
        check(all(type(x) is int for x in (lane, seq, due, emitted, committed)) and 0 <= lane < turns,
              "invalid latency stamp")
        pair = (hub.ids[lane], seq)
        check(pair in expected, "duplicate or unexpected timing stamp")
        expected.remove(pair)
        arrival = hub.arrivals[pair]
        check(0 < due <= emitted <= committed <= arrival, "timestamps out of order or incompatible monotonic clocks")
        origins.add(due - 7000 * lane - 10000 * min(seq - 1, 2009))
        (first_delay if seq == FIRST else control_delay).append(emitted - due)
        (scheduled_first if seq == FIRST else scheduled_controls).append(arrival - due)
        (first if seq == FIRST else controls).append(arrival - emitted)
        (committed_first if seq == FIRST else committed_controls).append(arrival - committed)
    check(not expected and len(first) == turns and len(controls) == 10 * turns, "missing timing samples")
    check(len(origins) == 1, "due times differ from expected cadence or stagger")
    elapsed = result["elapsed_us"]
    check(elapsed >= 20_090_000 + (turns - 1) * 7000, "elapsed run ended before scheduled emission")
    events = turns * len(EXPECTED)
    return dict(events=events, deltas=2000 * turns, elapsed_us=elapsed,
                events_per_second=events * 1_000_000 / elapsed, uploads=len(hub.upload_us),
                connections=hub.connections,
                uploads_per_turn=len(hub.upload_us) / turns, polls=len(hub.poll_us),
                first_count=len(first), control_count=len(controls),
                first_p50_us=percentile(first, 50), first_p95_us=percentile(first, 95),
                control_p95_us=percentile(controls, 95),
                first_due_to_emit_p95_us=percentile(first_delay, 95),
                control_due_to_emit_p95_us=percentile(control_delay, 95),
                first_scheduled_p95_us=percentile(scheduled_first, 95),
                control_scheduled_p95_us=percentile(scheduled_controls, 95),
                first_from_commit_p50_us=percentile(committed_first, 50),
                first_from_commit_p95_us=percentile(committed_first, 95),
                control_from_commit_p95_us=percentile(committed_controls, 95),
                upload_p95_us=percentile(hub.upload_us, 95), input_p95_us=percentile(hub.poll_us, 95),
                bytes_uploaded=sum(hub.body_bytes), max_batch=max(hub.batch_sizes),
                raw=dict(uploads_by_turn=[hub.uploads[aid] for aid in hub.ids],
                         polls_by_turn=[hub.polls[aid] for aid in hub.ids],
                         batch_size_histogram=dict(Counter(hub.batch_sizes)),
                         first_us=first, controls_us=controls,
                         first_due_to_emit_us=first_delay, control_due_to_emit_us=control_delay,
                         first_scheduled_us=scheduled_first, control_scheduled_us=scheduled_controls,
                         first_from_commit_us=committed_first, controls_from_commit_us=committed_controls))


def driver_usage(before, start):
    end = resource.getrusage(resource.RUSAGE_SELF)
    wall_s = (now_us() - start) / 1_000_000
    user = end.ru_utime - before.ru_utime
    system = end.ru_stime - before.ru_stime
    return dict(driver_wall_s=wall_s, driver_user_s=user, driver_system_s=system,
                driver_cpu_s=user + system, driver_avg_cores=(user + system) / wall_s,
                driver_rss_bytes=end.ru_maxrss * 1024,
                driver_in_blocks=end.ru_inblock - before.ru_inblock,
                driver_out_blocks=end.ru_oublock - before.ru_oublock,
                driver_voluntary_switches=end.ru_nvcsw - before.ru_nvcsw,
                driver_involuntary_switches=end.ru_nivcsw - before.ru_nivcsw)


def sample(args):
    start = now_us()
    before = resource.getrusage(resource.RUSAGE_SELF)
    with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as work:
        root = Path(work)
        (root / ".synthetic").touch()
        with Hub(args.turns, args.keep_alive) as hub:
            config = root / "runner.json"
            config.write_text(json.dumps(dict(runner_id="test", token="synthetic",
                                              url=f"http://127.0.0.1:{hub.server_port}")))
            config.chmod(0o600)
            server = threading.Thread(target=hub.serve_forever, kwargs={"poll_interval": 0.01})
            server.start()
            try:
                command = [args.binary.resolve(strict=True), "bench-http", str(args.turns), args.policy]
                proc, usage = measure(f"bench-http-{args.turns}-{args.policy}", command, cwd=root,
                                      sample=f"http-{args.sample}", timeout=180, stdout=subprocess.PIPE,
                                      env={"HOME": work, "PATH": "/usr/bin:/bin"})
                proc.check_returncode()
            finally:
                hub.shutdown()
                server.join()
        verify(root, hub)
        row = metrics(hub, json.loads(proc.stdout))
    row.update(driver_usage(before, start))
    row.update(process_ms=usage["wrapper_s"] * 1000, rss_bytes=usage["rss_kib"] * 1024)
    for key in ("wall_s", "user_s", "system_s", "cpu_s", "avg_cores", "in_blocks", "out_blocks",
                "voluntary_switches", "involuntary_switches", "major_faults", "minor_faults"):
        row[key] = usage[key]
    return row


def emit(row):
    print(json.dumps(row, allow_nan=False, sort_keys=True), flush=True)


def main():
    options = argparse.ArgumentParser()
    options.add_argument("binary", type=Path)
    options.add_argument("--turns", type=int, choices=[1, 10, 30], required=True)
    options.add_argument("--rounds", type=int, default=5)
    options.add_argument("--policy", choices=["adaptive", "fixed"], required=True)
    options.add_argument("--keep-alive", action="store_true", help="serve HTTP/1.1 and count reused connections")
    options.add_argument("--sample", type=int, help=argparse.SUPPRESS)
    args = options.parse_args()
    if args.rounds < 1:
        options.error("--rounds must be positive")
    if os.getenv("RUNNER_ENVIRONMENT") != "github-hosted" or sys.platform != "linux":
        options.error("HTTP benchmarks require the GitHub-hosted Linux worker")
    if args.sample is not None:
        emit(sample(args))
        return

    # A new interpreter resets the RSS high-water mark at every round.
    meta = dict(mode="http", turns=args.turns, policy=args.policy, fixed=args.policy == "fixed",
                keep_alive=args.keep_alive,
                revision=os.environ["GITHUB_SHA"], run=os.environ["GITHUB_RUN_ID"],
                binary_bytes=args.binary.stat().st_size)
    rounds = []
    for cycle in range(1, args.rounds + 1):
        command = [sys.executable, str(Path(__file__).resolve()), str(args.binary.resolve(strict=True)),
                   "--turns", str(args.turns), "--policy", args.policy, "--sample", str(cycle)]
        if args.keep_alive:
            command.append("--keep-alive")
        row = json.loads(subprocess.check_output(command, timeout=210))
        rounds.append(row)
        emit(dict(meta, **row, round=cycle, lossless=True))
    summary = {}
    for key in rounds[0]:
        if key == "raw":
            continue
        values = [r[key] for r in rounds]
        summary[key] = dict(min=min(values), median=median(values), max=max(values))
    emit(dict(meta, rounds=args.rounds, summary=summary))


if __name__ == "__main__":
    main()
