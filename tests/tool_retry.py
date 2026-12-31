"""Which Pi controls share the request when the first tool upload loses its reply?"""
from collections import Counter, defaultdict
from contextlib import closing
import json
import math
import os
import sqlite3
import subprocess
import sys
import time

from integration import Hub, RUNNER, fixture

# Independent implementation of the common pilot's 2,000-delta peer cadence.
# Gated mode changes only the first tool end, waiting for a kernel shutdown
# of the hub's reply direction before writing it. No runner test clock.
PEER = r'''#!/usr/bin/python3 -B
import json, os, re, signal, sys, time
from pathlib import Path
signal.alarm(80)
assert os.environ["TICO_SYNTHETIC"] == "1" and sys.argv[1:4] == ["pi", "--mode", "rpc"]
def write(**obj):
    print(json.dumps(obj, separators=(",", ":")), flush=True)
prompt = json.loads(sys.stdin.readline())
aid = re.search(r"control-(a\d+)", prompt["message"])[1]
write(type="response", command="prompt", id=prompt["id"], success=True)
gated = Path("gated").exists()
pieces = [f"pi{int(aid[1:])-1:02d}/{i:04d}." for i in range(2000)]
Path("waiting-" + aid).touch()
while not Path("go").exists():
    time.sleep(.002)
zero = int(Path("go").read_text())
marks = []
for index, piece in enumerate(pieces):
    pause = zero + index*10_000_000 - time.monotonic_ns()
    if pause > 0:
        time.sleep(pause / 1e9)
    if index in (400, 800, 1200, 1600):
        for phase in ("start", "end"):
            if gated and index == 400 and phase == "end":
                while not Path("closed-" + aid).exists():
                    time.sleep(.001)
            marks.append(time.monotonic_ns())
            write(type="tool_execution_" + phase, toolName=f"read_{index}",
                  toolCallId=f"pi{int(aid[1:])-1:02d}-{index}")
    write(type="message_update", assistantMessageEvent=dict(type="text_delta", delta=piece))
Path("control-" + aid).write_text(json.dumps(marks))
write(type="message_end", message=dict(role="assistant", stopReason="stop",
      content=[dict(type="text", text="".join(pieces))]))
write(type="agent_end")
write(type="agent_settled")
for _ in sys.stdin:
    raise AssertionError("unexpected request")
'''


def p95(values):
    return round(sorted(values)[math.ceil(.95*len(values))-1], 3)


def trial(count, gated):
    ids = [f"a{i+1}" for i in range(count)]
    Hub.request_queue_size = 256
    with fixture(["control-" + aid for aid in ids]) as hub:
        root = hub.root
        settings = root / "runner.json"
        settings.write_text(json.dumps(dict(json.loads(settings.read_text()), capacity=count, turns_at_once=count)))
        (root / "fake-provider").write_text(PEER)
        if gated:
            (root / "gated").touch()
        normal = hub.handle
        captured = defaultdict(list)
        lost, closed = {}, {}
        starts, ends = Counter(), Counter()

        def observe(path, key, raw, data, at):
            captured[path.split("/")[1]].append((key, raw, data["events"], at))

        def lost_reply(path):
            aid = path.split("/")[1]
            closed[aid] = time.monotonic_ns()
            (root / ("closed-" + aid)).touch()

        def handle(path, data, key):
            if path.endswith("/start-place"):
                return 200, {"reserved": True}
            status, answer = normal(path, data, key)
            if path == "runners/heartbeat":
                answer.update(turns_at_once=count, start_places=True)
            if path == "jobs/claim" and answer["attempt"]:
                answer["attempt"]["start_reservation_seconds"] = 180
                answer["attempt"]["message"]["from_actor"] = "human:fixture"
            if path.endswith("/started"):
                starts[path.split("/")[1]] += 1
            if path.endswith("/complete"):
                ends[path.split("/")[1]] += 1
            if path.endswith("/events"):
                aid = path.split("/")[1]
                if aid not in lost and any(row["kind"] == "tool" for row in data["events"]):
                    lost[aid] = len(captured[aid])-1
                    return None, None
            return status, answer

        hub.event_probe, hub.handle, hub.lost_reply = observe, handle, lost_reply
        with subprocess.Popen([RUNNER, "run"], **hub.options) as proc:
            try:
                deadline = time.monotonic()+25
                while not all((root / ("waiting-" + aid)).exists() for aid in ids):
                    assert proc.poll() is None and time.monotonic() < deadline
                    time.sleep(.005)
                (root / "time").write_text(str(time.monotonic_ns()+200_000_000))
                (root / "time").rename(root / "go")
                assert proc.wait(timeout=45) == 0
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    proc.wait(timeout=10)
        assert not hub.errors and starts == ends == Counter(ids)
        assert set(lost) == set(closed) == set(ids)
        together = 0
        tools, retry, start, end, after = [], [], [], [], []
        with closing(sqlite3.connect((root / "runner.sqlite").as_uri()+"?mode=ro", uri=True)) as db:
            for i, aid in enumerate(ids):
                seen = captured[aid]
                pos = lost[aid]
                first, replay = seen[pos:pos+2]
                # The retry repeats those rows and also carries what was written since.
                assert replay[2][:len(first[2])] == first[2]
                delay = (replay[3]-first[3])/1e6
                assert delay >= 995, "default retry changed"
                retry.append(delay)
                stamps = json.loads((root / ("control-"+aid)).read_text())
                timeline = {}
                for j, (_, _, events, at) in enumerate(seen):
                    for row in events:
                        if row["kind"] == "tool":
                            timeline.setdefault(row["seq"], (at, j))
                assert len(stamps) == len(timeline) == 8
                times = list(timeline.values())
                assert times[0][1] == pos
                together += times[1][1] == pos
                if gated:
                    assert stamps[1] >= closed[aid] and times[1][1] > pos
                latencies = [(t-s)/1e6 for s, (t, _) in zip(stamps, times)]
                assert min(latencies) >= 0
                tools.extend(latencies)
                start.append(latencies[0])
                end.append(latencies[1])
                after.extend(latencies[2:])
                local = [dict(seq=n, kind=k, payload=json.loads(p)) for n, k, p in db.execute(
                    "SELECT seq,kind,payload FROM events WHERE attempt_id=? ORDER BY seq", (aid,))]
                assert local == list(hub.events[aid].values())
                assert db.execute("SELECT phase,ack FROM attempts WHERE id=?", (aid,)).fetchone() == ("synced", len(local))
                text = ""
                controls = []
                for row in local:
                    payload = row["payload"]
                    if row["kind"] == "delta":
                        text += payload["text"]
                    elif row["kind"] == "tool":
                        controls.append((len(text), payload["name"], payload["phase"]))
                assert controls == [(n*10, f"read_{n}", "tool_execution_"+p)
                                    for n in range(400, 2000, 400) for p in ("start", "end")]
                assert text == hub.completions[aid]["text"] == "".join(f"pi{i:02d}/{n:04d}." for n in range(2000))
        print(json.dumps(dict(revision=os.environ["GITHUB_SHA"], turns=count, gated=gated, first_pair_shared=together,
                              tools_p95_ms=p95(tools), start_p95_ms=p95(start), end_p95_ms=p95(end),
                              later_p95_ms=p95(after), retry_p95_ms=p95(retry), repeated=len(retry))), flush=True)


if __name__ == "__main__":
    assert os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
    for delayed in (False, True):
        trial(int(sys.argv[2]), delayed)
