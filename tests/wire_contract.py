"""Hosted loopback wire checks. Read schema blobs only, never execute the reference."""
from http.server import BaseHTTPRequestHandler
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

from integration import fixture, KIND, RUNNER, run
from wire_parts.schema import Mismatch, decode, require, validate

PIN = "975f3542995bfadd5a729e461fe0a5568e2b037e"
ROOT = PIN + ":contracts/runner/"
CORE = {"heartbeat", "claim", "start_place", "started", "events", "renew", "complete", "runner_events"}


def rejected(call, *args):
    try:
        call(*args)
    except Mismatch:
        return
    raise Mismatch("invalid frame accepted")


class Contract:
    def __init__(self, reference):
        def read(*args):
            result = subprocess.run(["git", "--git-dir", reference, *args],
                                    capture_output=True, timeout=10)
            require(result.returncode == 0, "missing pinned contract blob")
            return result.stdout

        def blob(path):
            return decode(read("show", ROOT + path))

        self.request = blob("requests.json")["$defs"]
        wire = blob("wire.json")
        self.servers = {"current": self.request["Heartbeat"]["properties"]["capabilities"]}
        self.retired = set(wire["retired"].get("heartbeat.request.capabilities[]", {}).get("values", []))
        for release in read("ls-tree", "--name-only", ROOT + "releases").decode().splitlines():
            definition = blob("releases/" + release + "/requests.json")["$defs"]["Heartbeat"]
            self.servers[release] = definition["properties"]["capabilities"]
        require(len(self.servers) > 1, "missing retained runner schema")
        self.gated = wire["gated"]
        self.answer = wire["$defs"]
        self.error = wire["error"]
        self.routes = wire["endpoints"]
        require(set(self.routes) == CORE | {"browser_commands"}, "unexpected endpoint inventory")
        self.stream = self.routes["runner_events"]["stream"]
        self.cases = {}
        seen = set()
        names = read("ls-tree", "--name-only", ROOT + "fixtures").decode().splitlines()
        for name in names:
            case = blob("fixtures/" + name)
            op = case["endpoint"]
            seen.add(op)
            req, reply = case["request"], case["answer"]
            if op == "runner_events":
                require(req is None and case["status"] == 200, "stream fixture envelope")
                frame = {"runner_events.ready.json": "ready", "runner_events.work.json": "runner"}[name]
                self.frame(frame, reply)
            else:
                if name == "heartbeat.unknown-field.json":
                    require(case["status"] == 422 and "from_the_future" in req, "expected rejection")
                    rejected(self.check, op, "request", req)
                    self.check(op, "request", {k: v for k, v in req.items() if k != "from_the_future"})
                else:
                    self.check(op, "request", req)
                self.check(op, "answer", reply, case["status"])
            self.cases[name] = case
        require(seen == CORE and len(names) == 21, "incomplete pinned fixture set")

    def check(self, op, side, obj, status=200):
        defs = self.request if side == "request" else self.answer
        name = self.error if status >= 400 else self.routes[op][side]
        validate(defs, defs[name], obj, op + "." + side)

    def frame(self, event, body):
        require(event in self.stream, "unknown stream event")
        validate(self.answer, self.answer[self.stream[event]], body, "stream." + event)

    def controls(self):
        heartbeat = self.cases["heartbeat.ok.json"]["answer"]
        self.check("heartbeat", "answer", dict(heartbeat, turns_at_once=None))
        rejected(self.check, "heartbeat", "answer", {k: v for k, v in heartbeat.items() if k != "turns_at_once"})
        self.check("claim", "answer", {"attempt": None})
        rejected(self.check, "claim", "answer", {})
        attempt = self.cases["claim.attempt.json"]["answer"]["attempt"]
        for value in (False, 1, None):
            rejected(self.check, "claim", "answer", {"attempt": dict(attempt, start_reserved=value)})
        self.check("started", "request", {"thread_id": "t", "load_snapshot": None})
        rejected(self.check, "started", "request", {"thread_id": "t", "harness_allocated": None})
        rejected(self.check, "started", "answer", {"started": 1})
        rejected(self.check, "renew", "request", {"unexpected": False})
        rejected(self.check, "renew", "answer", {"error": {"code": "busy"}}, 409)
        rejected(self.check, "start_place", "request", {"waiting": "computer busy: memory 101%"})
        rejected(self.check, "heartbeat", "request", {"platform": "linux", "version": "1", "capabilities": ["future"]})
        rejected(self.check, "events", "answer", {"ack_seq": True, "historical": False})
        event = {"seq": 1, "kind": "status", "payload": {"opaque": True}}
        self.check("events", "request", {"events": [event]})
        for rows in ([], [event] * 101, [dict(event, kind="unknown")], [dict(event, seq=0)],
                     [dict(event, extra=True)], [dict(event, payload=None)]):
            rejected(self.check, "events", "request", {"events": rows})
        rejected(self.check, "complete", "request", {"last_seq": 1, "outcome": "unknown"})
        rejected(self.check, "complete", "request", {"last_seq": 1, "outcome": "completed", "capture": {}})
        self.frame("runner", {"seq": 1, "kind": "future-kind", "bots": []})
        self.frame("reset", {"seq": 2})
        self.frame("expired", {})
        for kind, body in (("runner", {"seq": 1, "kind": "work"}), ("ready", {"seq": 1}),
                           ("expired", {"seq": 1}), ("reset", {"seq": "1"}), ("unknown", {})):
            rejected(self.frame, kind, body)
        for raw in (b'{"seq":1,"seq":2}', b'{"seq":', b'{"seq":NaN}', b'{"seq":1e999}'):
            rejected(decode, raw)


def claim(case):
    config = dict(runtime="pi", harness="pi", model="synthetic-primary")
    body = "wait-for-renew"
    if case in ("allocated", "quota", "legacy-quota", "busy-once"):
        config.update(runtime="codex", harness="codex")
        body = case if case in ("allocated", "busy-once") else "exhausted"
    elif case.startswith("lazy"):
        config.update(runtime="claude", harness="claude-code", fixture_spawn_failure="claude-code",
                      fallback=dict(harness="pi", model="synthetic-fallback", bot_key=True))
        body = "lazy-failure"
    elif case == "named":
        config["fallback"] = dict(harness="codex", model="substitute")
        body = "limited-primary"
    attempt = dict(id="a1", job_id="j1", bot="ops", lane="main", generation=1,
                   lease_until="2026-01-01T00:01:30Z", lease_seconds=90, token="synthetic",
                   start_reservation_seconds=180, message=dict(body=body, conversation_id="c1"),
                   conversation=dict(id="c1", kind="chat"), task=None, history=[], principal=None,
                   config=config, chat_goal=None, routine=None, recovery=None, computer_label="fixture",
                   computer_logins_v1=True, onboarding="", notes=[], credential_vault=False, gateway=False,
                   worktrees=[], learned=None, updates=None, session_epoch=0, bot_session_epoch=0)
    if case == "lazy-granted":
        attempt["start_reserved"] = True
    return attempt


class Turn:
    def __init__(self, contract, hub, case):
        self.contract, self.hub, self.case = contract, hub, case
        self.attempt = claim(case)
        self.seen = set()
        self.order = []
        self.idle = threading.Event()
        self.work = threading.Event()
        self.streams = 0
        self.claimed = False
        self.started = False
        self.receipt = None
        self.retries = []
        self.last = 0
        self.discovered = False
        self.reporting = case in ("allocated", "quota", "named", "busy-once")
        self.routes = {rule["path"].replace("{aid}", "a1"): name
                       for name, rule in contract.routes.items() if name in CORE}

    def stages(self):
        path = self.hub.root / "stages"
        return path.read_text().splitlines() if path.exists() else []

    def stream(self, query, out):
        self.streams += 1
        first = self.streams == 1
        expected = ("" if first else "after=17&") + "kind=" + KIND
        require(query == expected, "stream reconnect cursor")
        require(self.idle.wait(5), "missing initial claim")
        ready = self.contract.cases["runner_events.ready.json"]["answer"]
        work = self.contract.cases["runner_events.work.json"]["answer"]
        if not first:
            ready = dict(ready, seq=17, after=17)
            work = dict(work, seq=18)
        self.contract.frame("ready", ready)
        self.contract.frame("runner", work)
        out.write(f"event: ready\r\ndata: {json.dumps(ready)}\r\n\r\n".encode())
        out.flush()
        # Deliberately divide the event's data line across writes.
        out.write(f"event: runner\nid: {work['seq']}\ndata: ".encode())
        out.flush()
        if self.case != "renew" or not first:
            self.work.set()
        out.write(json.dumps(work).encode() + b"\n\n")
        if self.case == "renew" and first:
            # This malformed payload must not advance the reconnect cursor.
            out.write(b'event: runner\nid: 999\ndata: {"seq":\n\n')
        out.flush()
        if self.work.is_set():
            self.hub.release.wait(25)

    def respond(self, op, data, key):
        if op == "heartbeat":
            require("harness_allocation_v1" in data["capabilities"], "allocation capability")
            require(data["readiness"]["bots"]["ops"]["ready"] is True, "assigned readiness")
            return 200, self.contract.cases["heartbeat.ok.json"]["answer"]
        if op == "claim":
            require(data.get("start_places") is True and data["next_run"], "managed claim")
            if self.claimed or not self.work.is_set():
                self.idle.set()
                return 200, {"attempt": None}
            self.claimed = True
            return 200, {"attempt": self.attempt}
        require(self.claimed and self.receipt is None, "attempt lifetime")
        if op in ("start_place", "started"):
            require(not self.started, "repeated admission after acknowledged start")
            self.order.append(op)
            if op == "start_place":
                allocated = self.order.count("started") > 0
                require(data == ({"harness_allocated": True} if allocated else {}), "reservation allocation")
                require(self.stages() == (["codex spawn"] if allocated else []), "reservation process state")
                return 200, {"reserved": True}
            retry = self.order.count("started") == 2
            require(key == ("started:a1:1" if retry else "started:a1"), "start key")
            require(("load_snapshot" in data) == self.reporting, "snapshot negotiation")
            if self.reporting:
                sample = data["load_snapshot"]
                require(sample["cpu_pct"] == 117 and sample["mem_pct"] == 32 and sample["running_turns"] == 1,
                        "snapshot at start")
            if self.case in ("allocated", "quota", "legacy-quota", "busy-once"):
                require(data.get("harness_allocated") is True, "allocated start")
                deadline = time.monotonic() + 1
                while not self.stages() and time.monotonic() < deadline:
                    time.sleep(0.01)
                require(self.stages() == ["codex spawn"], "provider missing or consumed input before admission")
                if self.case == "allocated" and not retry:
                    return 409, {"error": {"code": "start_wait", "detail": "occupied", "retryable": False}}
            else:
                require("harness_allocated" not in data and not self.stages(), "preparation reported as allocation")
            self.started = True
            return 200, {"started": True}
        require(self.started, "traffic before admission")
        if op == "renew":
            return 200, self.contract.cases["renew.stop.json"]["answer"]
        if op == "events":
            first = self.last + 1
            for event in data["events"]:
                if event["kind"] == "error":
                    self.retries.append(event["payload"]["error"])
                self.last += 1
                require(event["seq"] == self.last, "non-contiguous events")
            require(key == f"events:a1:{first}:{self.last}", "event key")
            return 200, {"ack_seq": self.last, "historical": False}
        require(op == "complete" and key == "complete:a1", "completion key")
        require(data["last_seq"] == self.last, "completion sequence")
        self.receipt = data
        return 200, {"attempt_id": "a1", "outcome": data["outcome"], "message": None}

    def verify(self):
        require(self.receipt is not None and self.streams == (2 if self.case == "renew" else 1),
                "missing settlement or stream")
        expected = ["started"] if self.case == "lazy-granted" else ["start_place", "started"]
        require(self.order == (expected * 2 if self.case == "allocated" else expected), "admission order")
        require(self.discovered, "missing feature negotiation")
        require(("timings" in self.receipt) == self.reporting, "timings gate")
        require(("load_snapshot" in self.receipt) == self.reporting, "snapshot at completion")
        if self.reporting:
            timing = self.receipt["timings"]
            require(timing["claimed_at"] > 0 and timing["phases"]["claimed"] == 0, "claim timing")
            require(timing["phases"]["finished"] >= timing["phases"]["acknowledged"], "settlement timing")
            require(("warm" in timing) == (self.case != "named"), "turn facts gate")
        if self.case != "quota":
            require("failure" not in self.receipt and "limit_resets_at" not in self.receipt, "stale failure")
        if self.case in ("quota", "legacy-quota"):
            require(self.receipt["outcome"] == "failed" and self.receipt["limited"] is True,
                    "final provider limit")
            require("retryable" not in self.receipt, "limit retry")
            if self.case == "quota":
                require(self.receipt["failure"] == {"kind": "usage_limit", "code": "api_error_429"},
                        "typed failure")
        elif self.case == "renew":
            require("renew" in self.seen and self.receipt["outcome"] == "interrupted", "renew stop")
        else:
            require(self.last and self.receipt["outcome"] == "completed" and self.receipt["text"] == "handled",
                    "provider result")
        hosts = {"busy-once": ["codex"], "allocated": ["codex"], "quota": ["codex"], "legacy-quota": ["codex"], "named": ["pi", "codex"]}.get(self.case, ["pi"])
        for stage in ("spawn", "prompt"):
            require([s for s in self.stages() if s.endswith(" " + stage)] == [h + " " + stage for h in hosts],
                    "wrong process or prompt count")
        if self.case == "busy-once":
            require(self.stages().count("codex retry") == 1 and self.retries == ["Model overloaded, retrying (1/5)"],
                    "missing capacity retry")
            require(self.receipt["timings"]["phases"]["finished"] >= 1999, "busy retry delay")
            require(self.receipt["session"] == {"kind": "new", "why": "none_saved", "detail": None},
                    "internal retry changed initial session report")
            require(not {"continues", "limited", "fallback", "failure"}.intersection(self.receipt),
                    "stale capacity state")
        if self.case == "named" or self.case.startswith("lazy"):
            require(self.receipt["fallback"] == hosts[-1], "fallback runtime")
            require("primary_held" not in self.receipt and "primary_limited" not in self.receipt,
                    "named fallback flags")
        if self.case == "named":
            require((self.receipt["tokens_in"], self.receipt["tokens_out"]) == (13, 3), "fallback totals")
            usage = self.receipt["usage"]
            primary, replacement = usage["segments"]
            require(primary["runtime"] == "pi" and primary["requests"] == [[3, 0, 1]], "primary requests")
            require(primary["input_tokens"] == 3 and primary["output_tokens"] == 1, "primary spend")
            require(replacement["runtime"] == "codex" and replacement["model"] == "substitute"
                    and replacement["input_tokens"] == 10 and replacement["output_tokens"] == 2,
                    "replacement spend")
            require(usage == dict(replacement, input_tokens=13, output_tokens=3, segments=[primary, replacement]),
                    "aggregate spend")
        elif self.case.startswith("lazy"):
            only, = self.receipt["usage"]["segments"]
            require(only["runtime"] == "pi" and "requests" not in only and "cache_write_tokens" not in only,
                    "unused segment or legacy field")
        elif self.case in ("quota", "legacy-quota", "renew"):
            require("usage" not in self.receipt, "empty meter")
        with sqlite3.connect(f"file:{self.hub.root}/runner.sqlite?mode=ro", uri=True) as db:
            phase, ack, saved = db.execute("SELECT phase,ack,completion FROM attempts WHERE id='a1'").fetchone()
        require(phase == "synced" and ack == self.last and decode(saved) == self.receipt, "durable receipt")


class API(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        turn = self.server.turn
        path = urlsplit(self.path)
        require(self.headers.get("Authorization") == "Bearer synthetic", "loopback authorization")
        size = int(self.headers.get("Content-Length", "0"))
        require(0 <= size <= 2_000_000, "body size")
        key = self.headers.get("Idempotency-Key")
        if self.command == "POST":
            require(key and key.strip(), "missing idempotency key")
            require(self.headers.get_content_type() == "application/json", "request media type")
        raw = self.rfile.read(size)
        if path.path in turn.routes:
            op = turn.routes[path.path]
            require(self.command == turn.contract.routes[op]["method"], op + " method")
            turn.seen.add(op)
            if op == "runner_events":
                require(size == 0, "stream request body")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                turn.stream(path.query, self.wfile)
                return
            require(not path.query, op + " query")
            data = decode(raw)
            turn.contract.check(op, "request", data)
            status, body = turn.respond(op, data, key)
            turn.contract.check(op, "answer", body, status)
        elif path.path == "/api/v2/runners/desired":
            require(self.command == "GET" and path.query == "kind=" + KIND, "feature discovery path")
            turn.discovered = True
            if turn.reporting:
                status, body = 200, {"version": "0.5.4", "features": {
                    "usage_requests": True, "usage_cache_writes": True,
                    "run_failure": True, "load_snapshot": True, "run_timings": True,
                    "run_session": turn.case == "busy-once",
                    "run_timings_turn": turn.case != "named", "limit_resets_at": True}}
            else:
                status, body = 404, {}
        elif path.path == "/api/v2/runners/assignments":
            status, body = 200, [{"bot": "ops", "runner_id": "test", "config": turn.attempt["config"]}]
        elif path.path == "/api/v2/attempts/a1/inputs":
            status, body = 200, {"messages": []}
        elif path.path == "/api/v2/attempts/a1/skills":
            status, body = 404, {}
        else:
            raise Mismatch("unexpected loopback endpoint")
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_POST = do_GET


def exercise(contract, case):
    with fixture() as hub:
        def failure(*_):
            error = sys.exc_info()[1]
            hub.errors.append(str(error) if isinstance(error, Mismatch) else type(error).__name__)

        hub.RequestHandlerClass = API
        hub.handle_error = failure
        hub.turn = turn = Turn(contract, hub, case)
        shutil.copyfile(Path(__file__).with_name("wire_parts") / "provider", hub.root / "fake-provider")
        config = hub.root / "runner.json"
        values = decode(config.read_bytes())
        values["idle_exit_ms"] = 4000 if case == "renew" else 1200
        values["synthetic"] = {"follow": True, "load_sample": {"cpu_pct": 117, "mem_pct": 32}}
        config.write_text(json.dumps(values))
        with subprocess.Popen([RUNNER, "run"], **hub.options, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL) as child:
            deadline = time.monotonic() + 23
            try:
                while child.poll() is None and not hub.errors and time.monotonic() < deadline:
                    time.sleep(0.05)
                if hub.errors:
                    raise Mismatch(hub.errors[0])
                require(child.returncode == 0, "runner timeout or failed exit")
            finally:
                hub.release.set()
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        child.kill()
        turn.verify()
        return turn.seen


def negotiate_capabilities(contract, name, schema, indexed, maximum=None):
    known = set(schema["items"]["enum"])
    if name != "current":
        known -= contract.retired
    with fixture([], "stream-events") as hub:
        path = hub.root / "runner.json"
        config = json.loads(path.read_text())
        config.update(computer_logins_v1=True, idle_exit_ms=1200, synthetic={"plain_probe": True,
                      "account_offers": {"logins": {}, "refreshes": {}}})
        path.write_text(json.dumps(config))
        normal = hub.handle
        posted, accepted = [], []
        first = threading.Event()

        def stream(path, out):
            if first.wait(5):
                out.write(b'event: runner\nid: 1\ndata: {"kind":"capacity"}\n\n')
                out.flush()
            hub.release.wait(5)

        def handle(path, data, key):
            if path == "runner-logins":
                return 200, {"logins": []}
            if path == "runner-subscription-refreshes":
                return 200, {"refreshes": []}
            if path == "runners/assignments":
                status, rows = normal(path, data, key)
                rows[0]["computer_logins_v1"] = True
                return status, rows
            if path != "runners/heartbeat":
                return normal(path, data, key)
            contract.check("heartbeat", "request", data)
            caps = data["capabilities"]
            posted.append(caps)
            if len(caps) > (maximum or schema["maxItems"]):
                return 422, {"detail": "body.capabilities: too many items"}
            unsupported = [i for i, value in enumerate(caps) if value not in known]
            if unsupported:
                detail = "body.capabilities: unsupported list"
                if indexed:
                    detail = "; ".join(f"body.capabilities.{i}: unknown" for i in unsupported)
                return 422, {"detail": detail}
            accepted.append(caps)
            first.set()
            return normal(path, data, key)

        hub.stream, hub.handle = stream, handle
        run(hub)
        sent = posted[0]
        require(len(sent) == len(set(sent)), "duplicate offer")
        require({"computer_logins_v1", "plan_usage_v1", "model_sign_out_v1", "model_remove_v1",
                 "model_connect_v1", "source_continue_v1", "capacity_continue_v1",
                 "compute_jobs_v1", "compute_jobs_v2", "inbox_rewrites_v1", "inbox_rewrites_v2"} <= set(sent),
                "missing core capabilities")
        require(not {"model_subscription_activation_v1", "burst_lease_v1", "browser_v1", "screen_v1"}.intersection(sent), "unavailable facility")
        if name != "current":
            current = set(contract.servers["current"]["items"]["enum"])
            require(known <= current, "current schema refuses a retained capability")
            for value in (set(sent) | {"burst_lease_v1", "browser_v1", "screen_v1"}) - known:
                require(f'heartbeat.request.capabilities[]="{value}"' in contract.gated,
                        "missing rollback guarantee")
        expected = [value for value in sent if value in known]
        if maximum:
            expected = [value for value in expected if value not in ("compute_jobs_v2", "compute_jobs_v1")]
        require(len(accepted) >= 2 and all(row == expected for row in accepted), "rollback changed accepted offers")
        dropped = len(sent) - len(expected)
        overflow = max(0, len(sent) - (maximum or schema["maxItems"]))
        retries = overflow + int(dropped > overflow) if indexed else dropped
        require(len(posted) == len(accepted) + retries, "unexpected negotiation retries")
        print("PASS heartbeat", name, "indexed" if indexed else "bare", "offers", len(sent),
              "retained", len(expected), "retries", retries, flush=True)
        return len(sent)


def main():
    contract = Contract(sys.argv[2])
    contract.controls()
    print("PASS 21 pinned fixtures and schema rejection controls", flush=True)
    observed = set()
    for case in ("allocated", "lazy-granted", "lazy-unreserved", "named", "quota", "legacy-quota", "renew", "busy-once"):
        print("Checking", case, flush=True)
        observed.update(exercise(contract, case))
    require(observed == CORE, "missing core wire path")
    print("PASS all eight core paths, allocation, fallback, renewal, SSE resume and durable receipts")
    for name, schema in contract.servers.items():
        for indexed in (False, True):
            count = negotiate_capabilities(contract, name, schema, indexed)
    negotiate_capabilities(contract, "current", contract.servers["current"], True, count - 2)


if __name__ == "__main__":
    try:
        main()
    except Mismatch as error:
        sys.exit("FAIL wire contract: " + str(error))
    except Exception as error:
        sys.exit("FAIL wire contract: " + type(error).__name__)
