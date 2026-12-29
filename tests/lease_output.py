"""A refused renewal ends control of the model. Drain output and let the hub settle it."""
from contextlib import closing
import json
import sqlite3
import time

from integration import fixture, run


def late_output():
    with fixture(["salvage-input", "salvage-renew", "wait"]) as hub:
        original = hub.handle
        reason = "Quarantined: synthetic refusal count"
        lost, received, inputs, renewals = {}, {}, [], []

        def handle(path, data, key):
            if path.endswith("/inputs"):
                aid = path.split("/")[1]
                assert aid not in lost
                inputs.append(aid)
                if aid == "a1":
                    lost[aid] = time.monotonic()
                    (hub.root / "salvage-input").touch()
                    return 409, {"error": {"code": "stale_lease"}}
            if path.endswith("/renew"):
                aid = path.split("/")[1]
                renewals.append(aid)
                lost[aid] = time.monotonic()
                if aid == "a2":
                    (hub.root / "salvage-renew").touch()
                    return 409, {"code": "stale_lease"}
                assert aid == "a3"
                return 200, {"stop": True, "stop_reason": reason}
            if path.endswith("/complete"):
                aid = path.split("/")[1]
                assert aid in lost and aid not in received
                received[aid] = time.monotonic()
            return original(path, data, key)

        hub.handle = handle
        run(hub)
        assert sorted(renewals) == ["a2", "a3"] and inputs.count("a1") == 1
        assert len(hub.starts) == len(received) == len(hub.completions) == 3
        assert len((hub.root / "launches").read_text().splitlines()) == 3
        for aid, answer in (("a1", "salvage-input"), ("a2", "salvage-renew")):
            result = hub.completions[aid]
            assert result["outcome"] == "completed" and result["text"] == answer
            assert result["tokens_in"] == 10 and result["tokens_out"] == 4
            assert .15 < received[aid] - lost[aid] < 4
            rows = list(hub.events[aid].values())
            pieces = [r["payload"]["text"] for r in rows if r["kind"] == "delta"]
            assert pieces in (["λ0λ1λ2"], ["λ0λ1", "λ2"], ["λ0", "λ1λ2"], ["λ0", "λ1", "λ2"])
        assert hub.completions["a3"]["outcome"] == "interrupted" and received["a3"] - lost["a3"] < 4
        assert [r["payload"]["end_reason"] for r in hub.events["a3"].values()
                if "end_reason" in r["payload"]] == [reason]
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            receipts = db.execute("SELECT id,phase,completion FROM attempts").fetchall()
            assert len(receipts) == 3
            for aid, phase, receipt in receipts:
                assert phase == "synced" and json.loads(receipt) == hub.completions[aid]
        print("PASS completed output after lost input read and renewal, prompt quarantine stop", flush=True)


def unfinished():
    with fixture(["wait"]) as hub:
        original = hub.handle
        lost, posted = [], []

        def handle(path, data, key):
            if path == "attempts/a1/inputs":
                lost.append(time.monotonic())
                return 409, {"code": "stale_lease"}
            assert not path.endswith("/renew")
            if path.endswith("/complete"):
                posted.append(time.monotonic())
            return original(path, data, key)

        hub.handle = handle
        run(hub)
        assert len(lost) == len(posted) == 1 and 10 <= posted[0] - lost[0] < 13
        result = hub.completions["a1"]
        assert result["outcome"] == "failed"
        assert result["text"] == "Computer lost or heartbeat stopped (execution lease expired)"
        assert [r["payload"]["end_reason"] for r in hub.events["a1"].values()
                if "end_reason" in r["payload"]] == [result["text"]]
        print("PASS unfinished model at ten-second lease read limit", flush=True)


late_output()
unfinished()
