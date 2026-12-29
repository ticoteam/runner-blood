"""The pinned upload schedule through normal managed Pi turns on hosted Linux.

The synthetic schedule and text follow Tico upload_pace/streamed.rs at
c4cf6bd113 (Apache-2.0). The fake peer uses Pi's own lifecycle and framing.
"""
from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import platform
import sqlite3
import subprocess
import sys
import threading
import time

from integration import RUNNER, fixture, in_flight
from overlap import children, exit_cpu


PEER = r'''#!/usr/bin/python3 -B
import json, os, re, signal, sys, time
from pathlib import Path

signal.alarm(90)
assert os.environ["TICO_SYNTHETIC"] == "1" and sys.argv[1:4] == ["pi", "--mode", "rpc"]
def emit(**frame):
    print(json.dumps(frame), flush=True)

prompt = json.loads(sys.stdin.readline())
assert prompt["type"] == "prompt"
aid = re.search("schedule-(a[0-9]+)", prompt["message"]).group(1)
emit(type="response", id=prompt["id"], success=True, command="prompt")
Path("ready-" + aid).write_text(str(os.getpid()))
while not Path("go").exists():
    time.sleep(.002)
base = int(Path("go").read_text()) + (int(aid[1:])-1)*7_000_000
marks = []
tick = 1  # Pi's active status is generated at prompt dispatch.
def step(kind):
    global tick
    due = base + tick * 10_000_000
    pause = (due-time.monotonic_ns())/1e9
    if pause > 0:
        time.sleep(pause)
    if kind != "delta" or tick == 1:
        marks.append((kind, due, time.monotonic_ns()))
    tick += 1

for n in range(2000):
    if n and n % 400 == 0:
        for phase in ("start", "end"):
            step("tool")
            emit(type="tool_execution_" + phase, toolName="shell", toolCallId=f"call_{n}")
    step("delta")
    text = f"Acme renewal line {n:05} is on track. "
    emit(type="message_update", assistantMessageEvent=dict(type="text_delta", delta=text))
step("message")
emit(type="message_end", message=dict(role="assistant",
     content=[dict(type="text", text="Acme's renewal summary is ready.")], usage=dict(input=1200, output=3400)))
emit(type="agent_settled")
Path("marks-" + aid).write_text(json.dumps(marks))
for _ in sys.stdin:
    raise AssertionError("extra prompt")
'''


def trial(count, record):
    ids = [f"a{i+1}" for i in range(count)]
    with fixture(["schedule-" + aid for aid in ids]) as hub:
        root = hub.root
        settings = root / "runner.json"
        settings.write_text(json.dumps(dict(json.loads(settings.read_text()), capacity=count, turns_at_once=count)))
        (root / "fake-provider").write_text(PEER)
        normal = hub.handle
        writer = threading.Lock()
        arrivals, finishes, starts, polls = {}, Counter(), Counter(), []
        requests = []
        clock = time.monotonic_ns
        begin, cpu = clock(), time.process_time()

        def handle(path, data, key):
            at = clock()
            requests.append(at)
            if path.endswith("/start-place"):
                return 200, {"reserved": True}
            if path.endswith(("/events", "/inputs")):
                with writer:
                    if path.endswith("/events"):
                        aid = path.split("/")[1]
                        for row in data["events"]:
                            arrivals.setdefault((aid, row["seq"]), at)
                        time.sleep(.003 + .000015 * len(data["events"]))
                    else:
                        time.sleep(.0015)
                        polls.append((clock()-at)/1e6)
                    return normal(path, data, key)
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
            return status, reply

        hub.handle = handle
        with subprocess.Popen([RUNNER, "run"], **hub.options, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
            try:
                files = [root / ("ready-" + aid) for aid in ids]
                while not all(file.exists() and file.stat().st_size for file in files):
                    assert proc.poll() is None and clock()-begin < 35_000_000_000
                    time.sleep(.005)
                assert children(proc.pid) == {int(file.read_text()) for file in files}
                assert in_flight(root) == count and starts == Counter(ids)
                record.update(ready_ms=(clock()-begin)/1e6)
                go = clock() + 200_000_000
                (root / "time").write_text(str(go))
                (root / "time").rename(root / "go")
                while len(finishes) < count:
                    assert proc.poll() is None and clock()-go < 50_000_000_000
                    time.sleep(.005)
                status = Path(f"/proc/{proc.pid}/status").read_text().splitlines()
                record["runner_hwm_kib_at_settlement"] = next(int(s.split()[1]) for s in status if s.startswith("VmHWM:"))
                record.update(exit_cpu(proc))
                assert proc.wait(timeout=5) == 0
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=10)
        duration = (max(arrivals.values())-go)/1e9
        last = max(arrivals.values())
        ingress = sorted(stamp for stamp in requests if go <= stamp <= last)
        gap, stop = max((end-start, end) for start, end in zip(ingress, ingress[1:]))
        record.update(trial=int(os.environ.get("TRIAL", 1)), max_http_gap_ms=gap/1e6, gap_end_ms=(stop-go)/1e6,
                      listen_backlog=hub.request_queue_size, hub_driver_cpu_s=time.process_time()-cpu, wall_s=(clock()-begin)/1e9,
                      last_ingress_s=duration, deltas_per_s=count*2000/duration,
                      polls=len(polls), posts=sum(map(len, hub.posts.values())))
        assert starts == finishes == Counter(ids) and hub.claims == count and not hub.errors
        samples = []
        with closing(sqlite3.connect((root / "runner.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
            for aid in ids:
                phase, ack, body = db.execute("SELECT phase,ack,completion FROM attempts WHERE id=?", (aid,)).fetchone()
                rows = [dict(seq=i, kind=k, payload=json.loads(p)) for i, k, p in db.execute(
                    "SELECT seq,kind,payload FROM events WHERE attempt_id=? ORDER BY seq", (aid,))]
                result = hub.completions[aid]
                assert result == json.loads(body) and result["outcome"] == "completed" and phase == "synced"
                assert result["text"] == "Acme's renewal summary is ready."
                assert (result["tokens_in"], result["tokens_out"]) == (1200, 3400)
                assert ack == result["last_seq"] == len(rows) and rows == list(hub.events[aid].values())
                marks = json.loads((root / ("marks-" + aid)).read_text())
                visible, boundary, parts = [], 0, []
                for row in rows:
                    kind, payload = row["kind"], row["payload"]
                    if kind == "delta":
                        if not visible:
                            visible.append(row)
                        parts.append(payload["text"])
                    if kind == "tool":
                        if boundary % 2 == 0:
                            assert payload["phase"] == "tool_execution_start"
                            assert "".join(parts) == segment(boundary//2)
                            parts.clear()
                        else:
                            assert payload["phase"] == "tool_execution_end" and not parts
                        visible.append(row)
                        boundary += 1
                    if kind == "message" and payload.get("final"):
                        visible.append(row)
                assert boundary == 8 and "".join(parts) == segment(4)
                assert [r["kind"] for r in visible] == [m[0] for m in marks] == ["delta"] + ["tool"]*8 + ["message"]
                posted = [arrivals[aid, row["seq"]] for row in visible]
                from_write = [(at-mark[2])/1e6 for at, mark in zip(posted, marks)]
                assert min(from_write) >= 0
                samples.append(dict(rows=len(rows), posts=len(hub.posts[aid]), from_write_ms=from_write,
                                    from_schedule_ms=[(at-mark[1])/1e6 for at, mark in zip(posted, marks)]))
        record.update(samples=samples, exact=True)


def segment(number):
    return "".join(f"Acme renewal line {i:05} is on track. " for i in range(number*400, (number+1)*400))


if __name__ == "__main__":
    assert os.environ["RUNNER_ENVIRONMENT"] == "github-hosted" and platform.machine() == "x86_64"
    count = int(sys.argv[2])
    assert count in (1, 10, 30)
    row = dict(revision=os.environ["GITHUB_SHA"], run=os.environ["GITHUB_RUN_ID"], turns=count,
               exact=False, binary_bytes=RUNNER.stat().st_size)
    try:
        trial(count, row)
    finally:
        print(json.dumps(row), flush=True)
