"""Black-box lifecycle tests with synthetic child processes and a loopback updater."""

import json
import os
import subprocess
import sys
import tempfile
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Event, Thread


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
    assert frames[-2]["keeper"]["stops"] == []
    assert frames[-1]["keeper"]["kept"] == []
    assert sorted(frames[-1]["keeper"]["stops"]) == list(range(1, 31))


def acquire_without_housekeeping():
    # No prune or settings event between parking and the second acquire.
    # The near-boundary control rules out unconditional eviction.
    for age in (119999, 120000, 121000):
        frames = exercise(dict(op="acquire"), dict(op="complete"), dict(op="release"), dict(op="finish"),
                          dict(op="acquire", attempt="a2", now_ms=age),
                          dict(op="end_attempt", attempt="a1", now_ms=age),
                          dict(op="prune", now_ms=age))
        parked, taken = frames[3:5]
        assert len(parked["keeper"]["kept"]) == 1 and parked["keeper"]["stops"] == []
        old = parked["keeper"]["kept"][0]["id"]
        assert taken["keeper"]["kept"] == []
        assert taken["result"] == ("reused" if age < 120000 else "fresh")
        assert (taken["attempts"][-1]["host"]["id"] == old) == (age < 120000)
        for state in frames[4:]:
            assert state["keeper"]["stops"] == ([] if age < 120000 else [old])


def park(name, now=0, **release):
    """Events that run one attempt on its own thread and offer its host back."""
    return [dict(op="acquire", attempt=name, thread=name, now_ms=now),
            dict(op="complete", attempt=name),
            dict(op="release", attempt=name, **release),
            dict(op="finish", attempt=name)]


def retained_owners():
    frames = exercise(
        *park("a1", background=True), *park("a2", background=True), *park("a3"),
        dict(op="acquire", attempt="a5", thread="a2"), dict(op="complete", attempt="a5"),
        dict(op="release", attempt="a5", background=True), dict(op="finish", attempt="a5"),
        dict(op="end_attempt", attempt="a1"), dict(op="end_attempt", attempt="a2"),
        dict(op="acquire", attempt="a6", thread="a1"),
    )
    # Work is unnamed until its attempt settles.
    assert frames[2]["working"] == [] and frames[3]["working"] == ["a1"]
    assert frames[11]["working"] == ["a1", "a2"]
    one, two, quiet = [row["id"] for row in frames[11]["keeper"]["kept"]]
    assert frames[12]["result"] == "reused" and frames[12]["working"] == ["a1"]
    assert frames[14]["working"] == ["a1"] and frames[15]["working"] == ["a1", "a5"]
    for frame in frames[16:]:
        assert frame["keeper"]["stops"] == [one] and frame["working"] == ["a5"]
        assert {row["id"] for row in frame["keeper"]["kept"]} == {two, quiet}
    assert frames[-1]["result"] == "fresh"
    assert frames[-1]["attempts"][-1]["host"]["id"] not in (one, two, quiet)


def uncleared_token():
    frames = exercise(*park("a1", credential_ok=False, background=True), dict(op="finish"),
                      dict(op="close"), dict(op="acquire", attempt="a2", thread="a1"))
    old = frames[0]["attempts"][0]["host"]["id"]
    assert frames[2]["result"] == "stopping" and frames[2]["keeper"]["stops"] == []
    for frame in frames[2:]:
        assert frame["keeper"]["kept"] == [] and frame["working"] == []
    for frame in frames[3:]:
        assert frame["keeper"]["stops"] == [old]
    assert frames[-1]["result"] == "fresh"
    assert frames[-1]["attempts"][-1]["host"]["id"] != old


def capacity_and_close():
    # Nothing serves the stop queue here, so it is the whole stop history.
    frames = exercise(
        dict(op="settings", limit=1), *park("a", 1), *park("b", 2), dict(op="end_attempt", attempt="b"),
        *park("c", 3), dict(op="close"), *park("d", 4), *park("e", 5), dict(op="close"), dict(op="close"),
    )
    ids = [row["host"]["id"] for row in frames[-1]["attempts"]]
    assert len(set(ids)) == 5
    for at, kept, stopped in ((4, [0], 0), (8, [1], 1), (9, [], 2), (13, [2], 2), (14, [], 3),
                              (18, [3], 3), (22, [4], 4), (23, [], 5), (24, [], 5)):
        assert [row["id"] for row in frames[at]["keeper"]["kept"]] == [ids[i] for i in kept]
        assert frames[at]["keeper"]["stops"] == ids[:stopped]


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


def update_deadlines():
    target = "0.3.47"
    configured = dict(op="settings", kind="service", installed="0.3.46")
    reply = dict(op="reply")
    claim = dict(op="claim")
    # Recreate the age and not-before boundaries from the pinned update
    # status cases using a synthetic monotonic clock.
    for state, ages, due_after in (
        ("waiting", [0], 0), ("busy", [0], 0), ("updating", [0], None),
        ("failed", [0, 21599, 21601], 21600), ("rolled_back", [0, 21601], 21600),
        ("blocked", [0, 599, 601, 21599, 21601], 600),
    ):
        for seconds in ages:
            due = due_after is not None and seconds >= due_after
            records = exercise(configured, dict(op="status", status=state, target=target),
                               dict(op="poll", desired=target, now_ms=1000 * seconds), reply,
                               dict(claim, active=True), dict(claim, active=due))
            assert records[-1]["follower"]["pending"] == due, (state, seconds)
            assert all(r["result"] == ("blocked" if due or state == "updating" else "claim")
                       for r in records[-2:])
            assert records[-1]["follower"]["running"] == (state == "updating")
            if not due:
                assert records[-1]["follower"]["state"] == state
                assert records[-1]["follower"]["pending_since"] == 0

    for state in ("idle", "waiting", "busy", "blocked"):
        for deadline in (120000, 900000, 3600000):
            status = dict(op="status", status=state, target=target, not_before_ms=deadline)
            before = dict(op="poll", desired=target, now_ms=deadline - 1)
            records = exercise(configured, status, before, reply, dict(claim, active=True), claim,
                               dict(before, now_ms=deadline), reply, dict(claim, active=True), claim, claim)
            held = records[5]["follower"]
            assert held["state"] == state and not held["pending"] and held["pending_since"] == 0
            assert [r["result"] for r in records[4:6]] == ["claim", "claim"]
            assert records[8]["follower"]["pending_since"] == deadline
            assert [r["result"] for r in records[8:]] == ["blocked", "launch", "blocked"]
            assert records[-1]["updater"]["launches"] == 1
        # A deferral never blocks a later target.
        changed = exercise(configured, status, dict(before, desired="0.3.48"), reply, claim)
        assert changed[-1]["result"] == "launch"
    for state, age in (("idle", 121), ("blocked", 901), ("idle", 3601)):
        records = exercise(configured, dict(op="status", status=state, target=target,
                                            not_before_ms=(age - 1) * 1000),
                           dict(op="poll", desired=target, now_ms=age * 1000), reply,
                           dict(claim, active=True))
        assert records[-1]["follower"]["pending"] and records[-1]["result"] == "blocked"


def deferred_heartbeat():
    from integration import fixture, run

    with fixture(["available during update deferral"]) as hub:
        normal = hub.handle

        def handle(path, data, key):
            status, body = normal(path, data, key)
            if path == "runners/heartbeat":
                body["fixture_update"] = dict(kind="service", status="waiting", desired="0.6.1",
                                              target="0.6.1", retry_in_ms=120000)
                if hub.heartbeat > 1 and not hub.claims:
                    body["restart"] = True
            return status, body

        hub.handle = handle
        run(hub)
        assert hub.completions["a1"]["outcome"] == "completed"
        assert hub.completions["a1"]["text"] == "available during update deferral"


def incomplete_drains():
    configured = dict(op="settings", kind="service", installed="0.4.0", timeout_ms=5000)
    poll = dict(op="poll", desired="0.5.0")
    reply = dict(op="reply")
    busy = dict(op="claim", active=True)
    finish = dict(op="defer_end")
    claim = dict(op="claim")
    now = 1000
    events = [configured]
    deadlines = []
    for seconds in (120, 300, 900, 1800, 3600, 3600):
        end = now + 5000
        now = end + seconds * 1000
        deadlines.append(now)
        events.extend([dict(poll, now_ms=end - 5000), reply, dict(busy, now_ms=end - 1),
                       dict(busy, now_ms=end), finish, dict(poll, now_ms=now - 1), reply, claim])
    events.extend([dict(poll, desired="0.6.0", now_ms=now), reply, dict(busy, now_ms=now + 5000), finish])
    frames = exercise(*events)
    for i, deadline in enumerate(deadlines):
        batch = frames[1 + i * 8:9 + i * 8]
        assert [r["result"] for r in batch[2:5]] == ["blocked", "deferring", "claim"]
        assert batch[4]["follower"]["retry_ms"] == deadline
        assert batch[-1]["result"] == "claim" and not batch[-1]["follower"]["pending"]
    assert frames[-1]["follower"]["delays"] == 1
    assert frames[-1]["follower"]["retry_ms"] == now + 5000 + 120000
    assert frames[-1]["updater"]["launches"] == 0

    # Changing target one millisecond before timeout grants a full fresh
    # drain interval. A zero timeout keeps claims closed until the turn ends.
    swapped = exercise(configured, poll, reply, dict(poll, desired="0.5.1", now_ms=4999), reply,
                       dict(busy, now_ms=5000), dict(busy, now_ms=9999), finish)
    assert swapped[5]["result"] == "blocked" and swapped[6]["result"] == "deferring"
    no_limit = exercise(dict(configured, timeout_ms=0), poll, reply, dict(busy, now_ms=86400000), claim)
    assert no_limit[-2]["result"] == "blocked" and no_limit[-1]["result"] == "launch"
    legacy = exercise(dict(configured, timeout_ms=0, runner_drain=False), poll, reply,
                      dict(busy, now_ms=1199999), dict(busy, now_ms=1200000),
                      dict(busy, now_ms=21600000), claim)
    assert [r["result"] for r in legacy[3:]] == ["claim", "blocked", "blocked", "launch"]
    for frame in [*legacy, *no_limit]:
        assert frame["follower"]["retry_ms"] == 0 and frame["follower"]["delays"] == 0
    planned = exercise(dict(configured, planned_drain=True), poll, reply, dict(busy, now_ms=5000))
    assert planned[-1]["result"] == "blocked" and not planned[-1]["follower"]["deferring"]


def deferral_reports():
    from integration import fixture, run

    with fixture(mode="stream-events") as hub:
        normal = hub.handle
        statuses = ["failed", "blocked", "rolled_back", "idle", "waiting", "busy"]
        reports = []
        advance = Event()

        def stream(path, out):
            for i in range(len(statuses)):
                assert advance.wait(5)
                advance.clear()
                out.write(f'event: runner\nid: {i+1}\ndata: {{"kind":"capacity"}}\n\n'.encode())
                out.flush()
            hub.release.wait(10)

        def handle(path, data, key):
            code, reply = normal(path, data, key)
            if path == "runners/heartbeat":
                if hub.heartbeat > 1:
                    reports.append(data.get("update"))
                if len(reports) < len(statuses):
                    state = statuses[len(reports)]
                    reply["fixture_update"] = dict(kind="service", desired="0.6.0", target="0.6.0",
                                                   status=state, error="test cause", retry_in_ms=120000)
                    advance.set()
                else:
                    reply["restart"] = True
            return code, reply

        hub.stream = stream
        hub.handle = handle
        run(hub)
        assert reports == [dict(state=s, target="0.6.0", error="test cause") for s in statuses]


def persistent_hold():
    from integration import fixture, run

    with fixture() as hub:
        normal = hub.handle
        saved = hub.root / "fixture-update-hold.json"
        target = "v0.5.4"

        def process(status, to, held, malformed=False):
            reports, claims = [], []

            def handle(path, data, key):
                code, reply = normal(path, data, key)
                if path == "runners/heartbeat":
                    reports.append(data.get("update"))
                    reply["fixture_update"] = dict(kind="docker", status=status, desired="0.5.4",
                                                   target=to, message="Synthetic switch uncertain")
                    if held and len(reports) >= 2:
                        reply["restart"] = True
                if path == "jobs/claim":
                    claims.append(path)
                return code, reply

            hub.handle = handle
            run(hub)
            if held:
                assert not claims and len(reports) == 2
                assert reports[1]["state"] == "updating"
                if malformed:
                    assert saved.read_text() == "{" and "cannot be read" in reports[1]["error"]
                else:
                    assert json.loads(saved.read_text()) == {"target": target}
            else:
                assert claims and not saved.exists()
            return reports

        assert process("uncertain", target, True)[1]["error"] == "Synthetic switch uncertain"
        unreachable = process("unreachable", "", True)
        assert unreachable[0]["state"] == "updating" and "does not answer" in unreachable[1]["error"]
        process("idle", "", True)
        process("healthy", "v0.5.3", True)
        hub.pending.append("released after rollback")
        process("rolled_back", target, False)
        assert hub.completions["a1"]["text"] == "released after rollback"
        process("unreachable", "", False)
        saved.write_text("{")
        process("rolled_back", target, True, malformed=True)
        saved.unlink()
        process("unreachable", "", False)


def persistent_deferral():
    from integration import fixture, run

    with fixture() as hub:
        normal = hub.handle
        saved = hub.root / "fixture-update-status.json"

        def defer(target):
            hub.mode = "stream-events"
            hub.pending.append("wait")
            began, finished = Event(), Event()
            aid = f"a{hub.claims + 1}"

            def stream(path, out):
                assert began.wait(5)
                out.write(b'event: runner\nid: 1\ndata: {"kind":"capacity"}\n\n')
                out.flush()
                finished.wait(10)

            def handle(path, data, key):
                code, reply = normal(path, data, key)
                if path == f"attempts/{aid}/started":
                    began.set()
                if path == "runners/heartbeat" and began.is_set():
                    reply["fixture_update"] = dict(kind="service", desired=target, timeout_ms=30)
                if path == f"attempts/{aid}/inputs" and saved.is_file():
                    state = json.loads(saved.read_text())
                    if state["target"] == target and state["at_ms"] > 0:
                        reply["stop"] = True
                return code, reply

            hub.stream = stream
            hub.handle = handle
            try:
                run(hub)
            finally:
                finished.set()
            assert hub.completions[aid]["outcome"] == "interrupted"
            return json.loads(saved.read_text())

        for n, seconds in enumerate((120, 300, 900, 1800, 3600, 3600), 1):
            record = defer("0.6.0")
            assert record["target"] == "0.6.0" and record["state"] == "idle"
            assert record["not_before_ms"] - record["at_ms"] == seconds * 1000
            assert record["deferrals"] == min(n, 5)
            # A second process must restore the delay without relaunching.
            hub.mode = "normal"
            reports, claims = [], []

            def restored(path, data, key):
                code, reply = normal(path, data, key)
                if path == "runners/heartbeat":
                    reports.append(data.get("update"))
                    reply["fixture_update"] = dict(kind="service", desired="0.6.0")
                if path == "jobs/claim":
                    claims.append(path)
                return code, reply

            hub.handle = restored
            run(hub)
            assert claims and reports == [dict(state="idle", target="0.6.0", error=record["error"])]
            if n < 6:
                # Move this fixture's record into the past, preserving the delay.
                record.update(at_ms=0, not_before_ms=seconds * 1000)
                saved.write_text(json.dumps(record))
        replacement = defer("0.6.1")
        assert replacement["deferrals"] == 1
        assert replacement["not_before_ms"] - replacement["at_ms"] == 120000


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

    def step(action, now=0, attempt="a1", **options):
        return dict(op="drain", action=action, attempt=attempt, now_ms=now, **options)

    # A later, shorter lease can fence admissions without moving the deadline.
    burst = exercise(
        dict(op="burst", confirmed_ms=1, duration_ms=240000),
        step("start"), step("register", 0, "a2"),
        dict(op="burst", now_ms=75000, confirmed_ms=1, duration_ms=0, fenced=True),
        dict(op="burst", now_ms=75000, confirmed_ms=2, duration_ms=30000, fenced=True),
        dict(op="burst", now_ms=75000, confirmed_ms=1, duration_ms=360000),
        step("due", 75000, "a2"), step("due", 239999), step("due", 240000),
    )
    assert [r["result"] for r in burst[3:]] == ["closed"] * 3 + ["returned", "running", "yielded"]

    defaults = exercise(
        step("start"), step("start", 0, "a2"), step("unresumable", 0, "a2"), step("begin"),
        step("due", 299999), step("due", 300000),
        step("due", 1199999, "a2"), step("due", 1200000, "a2"),
    )
    assert [r["result"] for r in defaults[-4:]] == ["running", "yielded", "running", "held"]

    # A one-minute update timeout must not shorten the independent stop.
    update = exercise(step("start"), step("begin", limit_ms=60000), step("due", 60000))
    assert update[-1]["result"] == "yielded"
    stop = exercise(
        step("start"), step("shutdown"), step("begin", limit_ms=60000), step("end"),
        step("register", 0, "a2"), step("start", 0, "a2"),
        step("due", 61000), step("due", 299999), step("due", 300000),
    )
    assert all(frame["drain"]["stopping"] for frame in stop[1:])
    assert [r["result"] for r in stop[-4:]] == ["returned", "running", "running", "yielded"]

    repeated = exercise(
        step("register", 0, "a2"), step("start"), step("begin", limit_ms=300000),
        step("begin", 299000, limit_ms=300000), step("start", 299000, "a2"),
        step("due", 299000), step("due", 300000), step("due", 301000),
        step("finish", 301000, "a2"), step("end", 301000), step("start", 301000, "retry"),
    )
    assert [r["result"] for r in repeated[4:8]] == ["returned", "running", "yielded", "yielded"]
    assert [r["drain"]["handed_back"] for r in repeated[4:8]] == [1, 1, 2, 2]
    assert repeated[-2]["result"] == "open" and repeated[-1]["result"] == "running"
    assert not repeated[-1]["drain"]["updating"] and repeated[-1]["drain"]["handed_back"] == 0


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
    for test in (handoff, concurrent, acquire_without_housekeeping, retained_owners,
                 uncleared_token, capacity_and_close, updates, update_deadlines, incomplete_drains, deferred_heartbeat,
                 deferral_reports, persistent_hold, persistent_deferral, graceful_drain, loopback):
        test()
        print("PASS", test.__name__)
