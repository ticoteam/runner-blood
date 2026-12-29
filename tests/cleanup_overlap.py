"""Time a heartbeat that retires several Codex groups during four live Pi turns."""
from collections import Counter
from contextlib import closing
import json
import sqlite3
import subprocess
import sys
import time
from textwrap import indent

sys.dont_write_bytecode = True
import integration
import keeper_process as keeper
import managed_pressure as pressure


# Codex starts are serialized so each peer sees a distinct plan. The four
# simultaneous Pi peers identify their own attempts in the prompt. Keep
# their final settlement behind a13's receipt. Otherwise the two-second
# empty-claim backoff can outlast the 1.99 s stream and parking the first
# Pi child can evict the oldest Codex group from the eight-slot keeper.
# Leave the measured writes, tool frames and the shared workload unchanged.
stream, settle, tail = pressure.PEER.partition('emit(type="agent_settled")')
assert settle and settle not in tail
stream += '''Path("settling-" + aid).touch()
deadline = time.monotonic() + 10
while not Path("survivor-complete").exists():
    assert time.monotonic() < deadline, "survivor did not complete"
    time.sleep(.002)
'''
PEER = """#!/usr/bin/python3 -B
import sys
if sys.argv[1] == "pi":
""" + indent(stream + settle + tail, "    ") + "\n    sys.exit()\n" + keeper.PEER


def trial(stop, *, late_claim=False):
    streaming = ["a8", "a9", "a10", "a11"]
    targets = ["a2", "a3", "a4", "a5", "a6", "a7", "a12"]
    expected = keeper.groups(*range(stop + 2, 9)) | keeper.groups(1)
    with integration.fixture(["synthetic"] * 7 + ["pressure-" + aid for aid in streaming] +
                             ["synthetic", "synthetic"]) as hub:
        root = hub.root
        (root / "fake-provider").write_text(PEER)
        (root / "locks").mkdir()
        settings = root / "runner.json"
        settings.write_text(json.dumps(dict(json.loads(settings.read_text()), capacity=6, turns_at_once=6,
                                            idle_exit_ms=2500)))
        normal = hub.handle
        starts, finishes = Counter(), Counter()
        times, arrival, snapshots = {}, {}, []

        def handle(path, data, key):
            now = time.monotonic_ns()
            if path == "jobs/claim":
                n = hub.claims
                if ((n < 7 and len(hub.completions) < n) or
                    (n == 11 and not all((root / ("ready-" + aid)).exists() for aid in streaming)) or
                    (n == 12 and "go" not in times)):
                    return 200, {"attempt": None}
                # Separate control for the capacity race. The oldest host
                # must still be available after all four final messages.
                if n == 12 and late_claim and (now - times["go"] < 2_000_000_000 or
                                               not all((root / ("settling-" + aid)).exists() for aid in streaming)):
                    return 200, {"attempt": None}
            if path.endswith("/start-place"):
                return 200, {"reserved": True}
            if path.endswith("/started"):
                starts[path] += 1
            if path.endswith("/complete"):
                finishes[path] += 1
            if path.endswith("/events"):
                aid = path.split("/")[1]
                if aid in streaming and any(row["kind"] == "delta" for row in data["events"]):
                    arrival.setdefault(aid, now)
            status, answer = normal(path, data, key)
            if path == "attempts/a13/complete" and status == 200:
                times["survivor_complete"] = now
                (root / "survivor-complete").touch()
            if path.endswith("/complete") and path.split("/")[1] in streaming:
                assert "survivor_complete" in times
            if path == "jobs/claim" and answer["attempt"]:
                attempt = answer["attempt"]
                attempt["start_reservation_seconds"] = 180
                attempt["message"]["from_actor"] = "human:fixture"
                aid = attempt["id"]
                if aid not in streaming:
                    kind = "busy" if aid in targets else "plain"
                    (root / "plan").write_text(json.dumps(dict(attempt=aid, kind=kind)))
                    attempt["config"] = dict(runtime="codex", harness="codex", model="gpt-5.5",
                                             reasoning_effort="high")
                    if aid == "a13":
                        attempt["bot"] = "bot1"
                        times["survivor"] = now
            if path == "runners/heartbeat":
                answer.update(turns_at_once=6, start_places=True)
                kept = set(data.get("kept_sessions", []))
                if "go" not in times and kept == set(targets):
                    snapshots.append(keeper.held(root))
                    answer["end_kept"] = targets[:stop]
                    times["go"] = time.monotonic_ns()
                    (root / "time").write_text(str(times["go"]))
                    (root / "time").rename(root / "go")
                elif "go" in times and kept == set(targets[stop:]):
                    times.setdefault("updated", now)
            return status, answer

        hub.handle = handle
        with subprocess.Popen([integration.RUNNER, "run"], **hub.options) as proc:
            try:
                deadline = time.monotonic() + 25
                while not (root / "go").exists():
                    assert proc.poll() is None and time.monotonic() < deadline, (hub.claims, len(hub.completions))
                    time.sleep(.002)
                go = times["go"]
                last, gap = go, 0
                while True:
                    active = keeper.held(root)
                    now = time.monotonic_ns()
                    gap = max(gap, now-last)
                    last = now
                    assert expected <= active
                    if active == expected:
                        break
                    assert proc.poll() is None and now-go < 5_000_000_000
                    time.sleep(.001)
                assert proc.wait(timeout=20) == 0
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=10)
        assert snapshots == [keeper.groups(*range(1, 9))]
        assert not keeper.held(root) and not hub.errors
        assert hub.claims == len(starts) == len(finishes) == len(hub.completions) == 13
        assert set(starts.values()) == set(finishes.values()) == {1}
        assert not stop or "updated" in times
        log = [json.loads(row) for row in (root / "journal").read_text().splitlines()]
        turns = keeper.select(log, "turn")
        launches = [r["launch"] for r in turns]
        assert launches == [*range(1, 9), 1], (stop, launches, (times["survivor"]-go)/1e6)
        assert turns[-1]["attempt"] == "a13" and turns[-1]["thread"] == turns[0]["thread"]
        assert set(turns[-1]["held"]) == expected
        first, lag, blocked = [], [], []
        with closing(sqlite3.connect((root / "runner.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
            for aid, result in hub.completions.items():
                assert result["outcome"] == "completed"
                if aid not in streaming:
                    assert result["text"] == "Answer " + aid
                    continue
                parts = "".join(f"{aid}-{index:03}," for index in range(200))
                events = list(hub.events[aid].values())
                assert parts == result["text"] == "".join(r["payload"]["text"] for r in events if r["kind"] == "delta")
                assert db.execute("SELECT phase,ack FROM attempts WHERE id=?", (aid,)).fetchone() == ("synced", len(events))
                marks = json.loads((root / ("marks-" + aid)).read_text())
                first.append((arrival[aid]-marks["first"])/1e6)
                lag.append((marks["first"]-go)/1e6)
                blocked.append(marks["longest"]/1e6)
        if late_claim:
            assert times["survivor"] - go >= 2_000_000_000
            print("PASS delayed survivor after all four final messages", flush=True)
            return
        print(json.dumps(dict(groups_stopped=stop, all_released_ms=(now-go)/1e6, probe_gap_ms=gap/1e6,
                              next_heartbeat_ms=(times["updated"]-go)/1e6 if stop else None,
                              survivor_claim_ms=(times["survivor"]-go)/1e6,
                              survivor_complete_ms=(times["survivor_complete"]-go)/1e6, first_hub_ms=first,
                              emit_lag_ms=lag, longest_emit_ms=blocked)), flush=True)


if __name__ == "__main__":
    for count in (0, 1, 7):
        trial(count)
    trial(0, late_claim=True)
