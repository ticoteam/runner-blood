"""Observe real Pi pipes during a synthetic loss of acknowledgement, Linux x64 only."""
from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys
import time

from integration import fixture, RUNNER, in_flight
from overlap import children, exit_cpu, memory


PEER = r'''#!/usr/bin/python3 -B
import json, os, re, signal, sys, time
from pathlib import Path
signal.alarm(60)
assert os.environ["TICO_SYNTHETIC"] == "1" and sys.argv[1:4] == ["pi", "--mode", "rpc"]

def emit(**frame):
    print(json.dumps(frame), flush=True)

prompt = json.loads(sys.stdin.readline())
assert prompt["type"] == "prompt"
aid = re.search("pressure-(a[0-9]+)", prompt["message"]).group(1)
emit(type="response", id=prompt["id"], success=True, command="prompt")
Path("ready-" + aid).write_text(str(os.getpid()))
while not Path("go").exists():
    time.sleep(.002)
go = int(Path("go").read_text())
answer = ""
marks = {}
longest = 0
for index in range(200):
    due = go + index * 10_000_000
    wait = due - time.monotonic_ns()
    if wait > 0:
        time.sleep(wait / 1e9)
    start = time.monotonic_ns()
    if index == 0:
        marks["first"] = start
    if index == 100:
        marks["tool"] = start
        emit(type="tool_execution_start", toolName="read")
        emit(type="tool_execution_end", toolName="read")
    part = f"{aid}-{index:03},"
    answer += part
    emit(type="message_update", assistantMessageEvent=dict(type="text_delta", delta=part))
    longest = max(longest, time.monotonic_ns() - start)
Path("marks-" + aid).write_text(json.dumps(dict(marks, longest=longest)))
emit(type="message_end", message=dict(role="assistant", content=[dict(type="text", text=answer)],
                                      usage=dict(input=20, output=200)))
emit(type="agent_settled")
for _ in sys.stdin:
    raise AssertionError("extra work")
'''


def trial(count, delayed, record):
    ids = [f"a{i+1}" for i in range(count)]
    with fixture(["pressure-" + aid for aid in ids]) as hub:
        root = hub.root
        config = root / "runner.json"
        config.write_text(json.dumps(dict(json.loads(config.read_text()), capacity=count, turns_at_once=count)))
        (root / "fake-provider").write_text(PEER)
        normal = hub.handle
        starts, finishes, visits = Counter(), Counter(), Counter()
        arrived, written, refused = {}, {}, {}

        def handle(path, data, key):
            seen = time.monotonic_ns()
            if path.endswith("/start-place"):
                assert not data.get("waiting")
                return 200, {"reserved": True}
            status, reply = normal(path, data, key)
            if path == "runners/heartbeat":
                reply.update(turns_at_once=count, start_places=True)
            if path == "jobs/claim" and reply["attempt"]:
                reply["attempt"]["start_reservation_seconds"] = 180
                reply["attempt"]["message"]["from_actor"] = "human:fixture"
            if path.endswith("/started"):
                starts[path.split("/")[1]] += 1
            if path.endswith("/complete"):
                finishes[path.split("/")[1]] += 1
            if path.endswith("/events"):
                aid = path.split("/")[1]
                for row in data["events"]:
                    visits[aid, row["seq"]] += 1
                    if row["kind"] in ("delta", "tool"):
                        arrived.setdefault((aid, row["kind"]), seen)
                if delayed:
                    time.sleep(.25)
                    if aid not in refused and (aid, "delta") in arrived:
                        refused[aid] = data["events"][0]["seq"]
                        return 503, {"code": "busy"}
            return status, reply

        hub.handle = handle
        begin = time.monotonic_ns()
        cpu = time.process_time()
        with subprocess.Popen([RUNNER, "run"], **hub.options, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
            try:
                files = [root / ("ready-" + aid) for aid in ids]
                while not all(p.exists() and p.stat().st_size for p in files):
                    assert proc.poll() is None and time.monotonic_ns() - begin < 35_000_000_000
                    time.sleep(.005)
                assert children(proc.pid) == {int(file.read_text()) for file in files}
                assert in_flight(root) == count and starts == Counter(ids)
                record.update(ready_ms=(time.monotonic_ns()-begin)/1e6, barrier_kib=memory(proc.pid)[0])
                with closing(sqlite3.connect((root / "runner.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
                    go = time.monotonic_ns() + 200_000_000
                    (root / "time").write_text(str(go))
                    (root / "time").rename(root / "go")
                    last = go
                    gap = 0
                    while len(written) < 2 * count:
                        observed = db.execute("SELECT DISTINCT attempt_id,kind FROM events "
                                              "WHERE kind IN ('delta','tool')").fetchall()
                        at = time.monotonic_ns()
                        for pair in observed:
                            written.setdefault(pair, at)
                        gap = max(gap, at - last)
                        last = at
                        assert at - go < 15_000_000_000 and proc.poll() is None
                        time.sleep(.004)
                    record["observer_max_gap_ms"] = gap / 1e6
                record.update(exit_cpu(proc))
                assert proc.wait(timeout=5) == 0
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=10)
        record.update(hub_driver_cpu_s=time.process_time()-cpu, wall_s=(time.monotonic_ns()-begin)/1e9,
                      posts=sum(map(len, hub.posts.values())), refusals=len(refused))
        assert starts == finishes == Counter(ids) and hub.claims == count and not hub.errors
        assert len(refused) == count * delayed
        assert all(visits[aid, seq] >= 2 for aid, seq in refused.items())
        samples = []
        with closing(sqlite3.connect((root / "runner.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
            for aid in ids:
                marks = json.loads((root / ("marks-" + aid)).read_text())
                phase, ack, body = db.execute("SELECT phase,ack,completion FROM attempts WHERE id=?", (aid,)).fetchone()
                rows = [dict(seq=i, kind=k, payload=json.loads(p)) for i, k, p in db.execute(
                    "SELECT seq,kind,payload FROM events WHERE attempt_id=? ORDER BY seq", (aid,))]
                result = hub.completions[aid]
                assert result == json.loads(body) and result["outcome"] == "completed" and phase == "synced"
                assert ack == result["last_seq"] == len(rows) and rows == list(hub.events[aid].values())
                parts = [f"{aid}-{i:03}," for i in range(200)]
                assert result["text"] == "".join(parts)
                tools = [i for i, row in enumerate(rows) if row["kind"] == "tool"]
                assert len(tools) == 2 and tools[0] + 1 == tools[1]
                for section, expected in ((rows[:tools[0]], parts[:100]), (rows[tools[1]+1:], parts[100:])):
                    assert "".join(r["payload"]["text"] for r in section if r["kind"] == "delta") == "".join(expected)
                timing = dict(rows=len(rows), posts=len(hub.posts[aid]), longest_emit_ms=marks["longest"]/1e6)
                for label, kind, due in (("first", "delta", go), ("tool", "tool", go+1_000_000_000)):
                    sent = marks[label]
                    timing[label+"_lag_ms"] = (sent - due) / 1e6
                    timing[label+"_sqlite_ms"] = (written[aid, kind] - sent) / 1e6
                    timing[label+"_hub_ms"] = (arrived[aid, kind] - sent) / 1e6
                    assert min(written[aid, kind], arrived[aid, kind]) >= sent
                samples.append(timing)
        record.update(samples=samples, exact=True)


if __name__ == "__main__":
    assert os.environ["RUNNER_ENVIRONMENT"] == "github-hosted" and platform.machine() == "x86_64"
    count = int(sys.argv[2])
    assert count in (1, 10, 30)
    for pair in range(1, 6):
        for slow in ([False, True] if pair % 2 else [True, False]):
            record = dict(revision=os.environ["GITHUB_SHA"], run=os.environ["GITHUB_RUN_ID"],
                          turns=count, delayed=slow, pair=pair, exact=False, binary_bytes=RUNNER.stat().st_size)
            try:
                trial(count, slow, record)
            finally:
                print(json.dumps(record), flush=True)
