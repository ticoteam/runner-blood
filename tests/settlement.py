"""Exercise settlement boundaries over a real loopback hub and SQLite."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
import sqlite3
import threading
import time

from integration import fixture, run


def refusal():
    with fixture(["one", "two", "three"]) as hub:
        normal = hub.handle
        originals, explanations = {}, {}
        codes = {"a1": "escape", "a2": "privacy", "a3": "stale_lease"}

        def handle(path, data, key):
            if path.endswith("/complete"):
                aid = path.split("/")[1]
                if key == f"complete:{aid}:refused":
                    assert explanations.setdefault(aid, data) == data
                    return 200, {}
                assert key == f"complete:{aid}" and aid not in originals
                originals[aid] = data
                return 409, {"error": {"code": codes[aid], "detail": "synthetic refusal"}}
            status, body = normal(path, data, key)
            if path == "jobs/claim" and body["attempt"]:
                a = body["attempt"]
                a["message"]["id"] = "msg-" + a["id"]
                a["fixture_background"] = {"late": True, "text": "ok", "asked": ["synthetic-private"]}
            return status, body

        hub.handle = handle
        run(hub)
        run(hub)
        assert set(originals) == set(codes) and set(explanations) == {"a1", "a2"}
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            for aid, phase, saved in db.execute("SELECT id,phase,completion FROM attempts"):
                assert phase == "historical" and json.loads(saved) == originals[aid]
                assert originals[aid]["outcome"] == "completed"
                if aid in explanations:
                    assert explanations[aid] == dict(originals[aid], outcome="failed",
                        text="The hub refused this turn's reply: synthetic refusal")
            assert not db.execute("SELECT 1 FROM session_cursors WHERE message LIKE 'msg-%'").fetchall()


def recovery():
    with fixture() as hub:
        run(hub)
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            db.executemany("INSERT INTO attempts(id,payload,phase) VALUES (?, '{}', 'running')",
                           [("pending",), ("other",)])
            db.commit()
        hub.pending.append("fresh")
        normal = hub.handle
        attempts = []

        def handle(path, data, key):
            if path == "attempts/pending/complete":
                attempts.append(data)
                if "a1" not in hub.completions:
                    return 503, {}
            return normal(path, data, key)

        hub.handle = handle
        run(hub)
        assert len(attempts) >= 2 and all(row == attempts[0] for row in attempts)
        assert list(hub.completions) == ["other", "a1", "pending"]
        assert hub.completions["a1"]["text"] == "fresh"
        assert hub.completions["pending"]["outcome"] == "interrupted"


def delayed_recovery():
    # The old input peer waits for new work. Synchronous startup would
    # deadlock this dependency until the HTTP timeout.
    with fixture() as hub:
        run(hub)
        entries = [dict(seq=i, kind="delta", payload={"text": str(i)}) for i in range(1, 206)]
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            db.execute("INSERT INTO attempts(id,payload,phase) VALUES ('old','{}','running')")
            db.execute("INSERT INTO inputs VALUES ('old','m1','accepted')")
            db.executemany("INSERT INTO events VALUES ('old',?,?,?)",
                           [(e["seq"], e["kind"], json.dumps(e["payload"])) for e in entries])
            db.commit()
        hub.pending.append("new")
        normal = hub.handle
        waiting, released = threading.Event(), threading.Event()
        requests = []

        def handle(path, data, key):
            if path == "attempts/old/inputs/m1/ack":
                waiting.set()
                assert released.wait(1.8), "recovered input acknowledgement blocked new work"
            if path == "attempts/a1/complete":
                assert waiting.wait(1)
                status, answer = normal(path, data, key)
                released.set()
                return status, answer
            if path == "attempts/old/events":
                assert hub.acks == ["input-ack:old:m1"] and "a1" in hub.completions
                requests.append(key)
                if len(requests) == 1:
                    return 413, {}
                status, answer = normal(path, data, key)
                if len(requests) == 2:
                    return 503, {}
                if len(requests) == 3:
                    return 200, {"ack_seq": 21}
                return status, answer
            return normal(path, data, key)

        hub.handle = handle
        run(hub)
        assert requests[:3] == ["events:old:1:100", "events:old:1:50", "events:old:1:50"]
        # After a failure the next upload is no longer held to the page that was read first.
        assert requests[3] == "events:old:22:121"
        assert list(hub.events["old"].values()) == entries
        assert list(hub.completions) == ["a1", "old"] and list(hub.starts) == ["a1"]
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            assert db.execute("SELECT phase,ack FROM attempts WHERE id='old'").fetchone() == ("synced", 205)
            assert db.execute("SELECT phase FROM inputs WHERE attempt_id='old'").fetchone() == ("acked",)


def final_lease():
    with fixture(["first", "second"]) as hub:
        normal = hub.handle
        # Stay alive past a second renewal deadline so a leaked timer
        # cannot disappear merely because the runner exited immediately.
        config = hub.root / "runner.json"
        config.write_text(json.dumps({**json.loads(config.read_text()), "idle_exit_ms": 11000}))
        renewed = []

        def handle(path, data, key):
            if path.endswith("/renew"):
                aid = path.split("/")[1]
                with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
                    assert db.execute("SELECT phase FROM attempts WHERE id=?", (aid,)).fetchone() == ("uploading",)
                renewed.append(aid)
                if aid == "a2":
                    return 409, {"error": {"code": "stale_lease", "detail": "Lease expired",
                                          "retryable": False}}
            if path.endswith("/events") and path.split("/")[1] not in renewed:
                return 503, {}
            if path == "attempts/a2/events":
                return 409, {"code": "stale_lease"}
            return normal(path, data, key)

        hub.handle = handle
        run(hub)
        assert sorted(renewed) == ["a1", "a2"] and list(hub.completions) == ["a1"]
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            assert dict(db.execute("SELECT id,phase FROM attempts")) == {"a1": "synced", "a2": "historical"}


def pending_completion_lease():
    # The transport deadline is 2s. Hold all replies until the real 10s
    # renewal, then accept only the current request. The prior attempts
    # never reached storage, unlike the lost-response replay fixture.
    with fixture(["finished"]) as hub:
        config = hub.root / "runner.json"
        config.write_text(json.dumps({**json.loads(config.read_text()), "idle_exit_ms": 11000}))
        normal = hub.handle
        hub.completion_bytes = []
        posted, renewed, accepted = [], [], []
        release = threading.Event()

        def handle(path, data, key):
            if path == "attempts/a1/complete":
                assert data["outcome"] == "completed" and data["text"] == "finished"
                assert data["last_seq"] == len(hub.events["a1"]) > 0
                arrival = time.monotonic()
                posted.append(arrival)
                # The client's two-second clock starts before ingress.
                # Never accept a timed-out request at the deadline edge.
                if not release.wait(13) or arrival != posted[-1] or time.monotonic() - arrival >= 1.8:
                    return 503, {}
                accepted.append(time.monotonic())
            elif path == "attempts/a1/renew":
                renewed.append(time.monotonic())
                assert not accepted and not hub.completions
                assert posted
                with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
                    assert db.execute("SELECT phase FROM attempts WHERE id='a1'").fetchone() == ("uploading",)
                release.set()
            return normal(path, data, key)

        hub.handle = handle
        run(hub)
        print("Lease observations", len(renewed), "acceptances", len(accepted), flush=True)
        assert len(renewed) == len(accepted) == 1 and list(hub.completions) == ["a1"]
        outstanding = renewed[0] - max(t for t in posted if t <= renewed[0])
        print("Completion posts", len(posted), "renewal after most recent POST (s)", round(outstanding, 4),
              "accepted", len(accepted), "identical keys and bytes", len(set(hub.completion_bytes)) == 1, flush=True)
        assert time.monotonic() - accepted[0] >= 10, "observe a full renewal interval after acceptance"
        assert len(posted) == len(hub.completion_bytes) and len(set(hub.completion_bytes)) == 1
        assert hub.completion_bytes[0][0] == "complete:a1"
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            assert db.execute("SELECT phase FROM attempts WHERE id='a1'").fetchone() == ("synced",)
        assert 0 <= outstanding < 2 and posted[0] < posted[-1] <= renewed[0] <= accepted[0], (
            "renewal missed the open completion")
        print("Pending completion posts", len(posted), "renewals", len(renewed),
              "accepted", len(accepted), "subsequent renewals", 0, flush=True)


def contended_append_lease(intervals=1):
    # A receipt writer can be delayed after upload. This time the *producer*
    # must append new data before the hub can even see it.
    with fixture(["sqlite-lease"]) as hub:
        if intervals == 2:
            # Make a single SQLite lock span two real 10s renewals without
            # shortening their cadence. The ordinary fixture still uses 10s.
            config = hub.root / "runner.json"
            config.write_text(json.dumps({**json.loads(config.read_text()),
                                         "synthetic": {"extended_writer_wait": True}}))
        normal = hub.handle
        db_path = hub.root / "runner.sqlite"
        hub.completion_bytes = []
        claimed, renewals, deltas, receipts, accepted = [], [], [], [], []
        renewed = threading.Event()
        flushed = hub.root / "lease-delta-flushed"
        marker = "lease-delta"

        def observe(path, timeout):
            deadline = time.monotonic() + timeout
            while not path.exists():
                assert time.monotonic() < deadline, f"missing provider marker {path.name}"
                time.sleep(0.01)
            return time.monotonic()

        def handle(path, data, key):
            arrival = time.monotonic()
            if path == "attempts/a1/renew":
                assert flushed.exists() and not deltas and not accepted
                # Prove a real SQLite writer is still active at ingress.
                with closing(sqlite3.connect(db_path, timeout=0)) as probe:
                    try:
                        probe.execute("BEGIN IMMEDIATE")
                    except sqlite3.OperationalError as error:
                        assert "locked" in str(error).lower()
                    else:
                        raise AssertionError("renewal missed SQLite writer contention")
                    assert probe.execute("SELECT phase FROM attempts WHERE id='a1'").fetchone() == ("running",)
                    assert probe.execute("SELECT seq FROM events WHERE kind='delta'").fetchall() == []
                renewals.append(arrival)
                if len(renewals) == intervals:
                    renewed.set()
            if path == "attempts/a1/events":
                with closing(sqlite3.connect(db_path)) as probe:
                    for row in data["events"]:
                        kind, payload = probe.execute(
                            "SELECT kind,payload FROM events WHERE attempt_id='a1' AND seq=?", (row["seq"],)
                        ).fetchone()
                        assert (kind, json.loads(payload)) == (row["kind"], row["payload"])
                        receipts.append(row)
                        if kind == "delta":
                            assert row["payload"]["text"] == marker and flushed.exists()
                            deltas.append(arrival)
                response = normal(path, data, key)
                if any(row["kind"] == "delta" for row in data["events"]):
                    (hub.root / "lease-delta-received").touch(exist_ok=False)
                return response
            if path == "attempts/a1/complete":
                assert len(deltas) == 1 and data["outcome"] == "completed" and data["text"] == "sqlite-lease"
                accepted.append(arrival)
            response = normal(path, data, key)
            if path == "jobs/claim" and response[1]["attempt"]:
                claimed.append(time.monotonic())
            return response

        hub.handle = handle
        with ThreadPoolExecutor(max_workers=1) as executor:
            runner = executor.submit(run, hub)
            ready = observe(hub.root / "lease-provider-ready", 6)
            assert len(claimed) == 1 and list(hub.starts) == ["a1"]
            # Leave startup and session confirmation uncontended. Start three
            # seconds before renewal and bound the hold below SQLite's timeout.
            time.sleep(max(0, claimed[0] + 7 - time.monotonic()))
            with closing(sqlite3.connect(db_path)) as writer:
                writer.execute("BEGIN IMMEDIATE")
                locked = time.monotonic()
                assert writer.execute("SELECT phase FROM attempts WHERE id='a1'").fetchone() == ("running",)
                (hub.root / "lease-writer-locked").touch()
                emitted = observe(flushed, 1.5)
                during = renewed.wait(6 + 10 * (intervals - 1))
                if during:
                    time.sleep(0.25)
                unlocking = time.monotonic()
                writer.rollback()
            runner.result()

        assert during and len(renewals) == intervals
        assert len(deltas) == len(accepted) == len(hub.completion_bytes) == 1
        if intervals == 2:
            assert 9.5 <= renewals[1] - renewals[0] <= 12 and renewals[1] < unlocking
        assert ready < locked <= emitted < renewals[0] < unlocking <= deltas[0] <= accepted[0]
        assert 9.5 <= renewals[0] - claimed[0] < 13 and deltas[0] - emitted >= 1
        assert hub.claims == 1 and list(hub.completions) == ["a1"]
        assert hub.completion_bytes[0][0] == "complete:a1"
        with closing(sqlite3.connect(db_path)) as db:
            saved = [dict(seq=seq, kind=kind, payload=json.loads(payload)) for seq, kind, payload in
                     db.execute("SELECT seq,kind,payload FROM events WHERE attempt_id='a1' ORDER BY seq")]
            phase, ack, result = db.execute("SELECT phase,ack,completion FROM attempts WHERE id='a1'").fetchone()
        copied = list(hub.events["a1"].values())
        assert receipts == copied == saved and (phase, ack) == ("synced", len(saved))
        assert json.loads(result) == hub.completions["a1"] == json.loads(hub.completion_bytes[0][1])
        counts = [sum(row["kind"] == "delta" and row["payload"]["text"] == marker for row in rows)
                  for rows in (receipts, copied, saved)]
        assert counts == [1, 1, 1]
        print("SQLite contention (s) lock held", round(unlocking - locked, 3),
              "renewals from claim", [round(t - claimed[0], 3) for t in renewals],
              "delivery from flush", round(deltas[0] - emitted, 3),
              "delivery from unlock", round(deltas[0] - unlocking, 3),
              "renewals while locked", len(renewals), "delta counts POST/hub/SQLite", counts,
              "receipts", len(receipts), "results", len(accepted), flush=True)


def two_renewals_during_append():
    contended_append_lease(2)


def concurrent_inputs():
    with fixture(["wait", "wait"]) as hub:
        normal = hub.handle
        observed = {aid: threading.Event() for aid in ("a1", "a2")}

        def handle(path, data, key):
            if path.endswith("/inputs"):
                aid = path.split("/")[1]
                observed[aid].set()
                other = "a2" if aid == "a1" else "a1"
                assert observed[other].wait(1.8), "input requests serialized"
                return 200, {"stop": True}
            return normal(path, data, key)

        hub.handle = handle
        run(hub)
        assert set(hub.completions) == set(observed)
        assert all(row["outcome"] == "interrupted" for row in hub.completions.values())


def concurrent_settlement():
    # A slow reply in one attempt cannot keep a different attempt from
    # reaching the same stage. Each stage is gated on both handlers.
    with fixture(["wait", "wait"]) as hub:
        normal = hub.handle
        stages = ("inputs/m1/ack", "capture", "complete")
        waiting = {name: threading.Barrier(2) for name in stages}
        visited = {"a1": [], "a2": []}

        def handle(path, data, key):
            if path.endswith("/inputs"):
                return 200, {"messages": [{"id": "m1", "body": "continued"}]}
            if path.startswith("attempts/"):
                _, aid, action = path.split("/", 2)
                if action in waiting:
                    visited[aid].append(action)
                    waiting[action].wait(1.8)
                    if action == "capture":
                        assert key == f"capture:{aid}" and hub.events[aid]
                        return 413, {}
            status, body = normal(path, data, key)
            if path == "jobs/claim" and body["attempt"]:
                body["attempt"]["config"]["capture_stream"] = "on"
            return status, body

        hub.handle = handle
        run(hub)
        assert visited == {aid: list(stages) for aid in ("a1", "a2")}
        assert sorted(hub.acks) == ["input-ack:a1:m1", "input-ack:a2:m1"]
        for aid in visited:
            assert hub.completions[aid]["text"] == "continued"
            assert "capture" not in hub.completions[aid]
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            assert db.execute("SELECT count(*) FROM inputs WHERE phase='acked'").fetchone() == (2,)


def settlement():
    for scenario in (refusal, recovery, delayed_recovery, concurrent_inputs, concurrent_settlement,
                     final_lease, pending_completion_lease, contended_append_lease, two_renewals_during_append):
        scenario()
        print("PASS", scenario.__name__, flush=True)
