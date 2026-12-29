"""Simultaneous child process memory. Only for trusted GitHub-hosted Linux x64."""
from collections import Counter
from contextlib import closing
import json
import os
from pathlib import Path
import platform
import resource
import sqlite3
import subprocess
import sys
import time

from integration import fixture, RUNNER, in_flight


# One fresh process per independent bot. No external commands, providers or sockets.
PROVIDER = '''#!/usr/bin/python3 -B
import json, os, re, sys, time
assert os.environ["TICO_SYNTHETIC"] == "1" and sys.argv[1:4] == ["pi", "--mode", "rpc"]
def emit(**data):
    print(json.dumps(data), flush=True)
for raw in sys.stdin:
    msg = json.loads(raw)
    assert msg["type"] == "prompt"
    key = re.search("overlap-(a[0-9]+)", msg["message"]).group(1)
    assert key.startswith("a") and key[1:].isdigit()
    emit(type="response", id=msg["id"], success=True, command="prompt")
    with open("waiting-" + key, "x") as marker:
        marker.write(str(os.getpid()))
    end = time.monotonic() + 60
    while not os.path.exists("release"):
        assert time.monotonic() < end
        time.sleep(.005)
    for part in ["done-", key, "-ok"]:
        emit(type="message_update", assistantMessageEvent={"type": "text_delta", "delta": part})
    emit(type="message_end", message={"role": "assistant", "content": [{"type": "text", "text": "done-"+key+"-ok"}],
                                      "usage": {"input": 10, "output": 4}})
    emit(type="agent_settled")
'''


def memory(pid):
    fields = {}
    for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines():
        if line.startswith(("Rss:", "Pss:")):
            fields[line.split(":")[0]] = int(line.split()[1])
    return fields["Rss"], fields["Pss"]


def children(pid):
    return {int(n) for n in Path(f"/proc/{pid}/task/{pid}/children").read_text().split()}


def exit_cpu(proc):
    # Keep the Linux zombie readable until per-role accounting is captured.
    # utime/stime include the runner's threads, cutime/cstime waited children.
    deadline = time.monotonic() + 45
    while not os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
        assert time.monotonic() < deadline, "exit timeout"
        time.sleep(.002)
    stat = Path(f"/proc/{proc.pid}/stat").read_text().rsplit(")", 1)[1].split()
    assert stat[0] == "Z"
    user, system, child_user, child_system = map(int, stat[11:15])
    ticks = os.sysconf("SC_CLK_TCK")
    assert ticks > 0 and min(user, system, child_user, child_system) >= 0
    return dict(ticks_per_s=ticks, runner_user_ticks=user, runner_system_ticks=system,
                children_user_ticks=child_user, children_system_ticks=child_system,
                runner_cpu_s=(user+system)/ticks, children_cpu_s=(child_user+child_system)/ticks)


def trial(n, row):
    aids = [f"a{i}" for i in range(1, n + 1)]
    with fixture(["overlap-" + aid for aid in aids]) as hub:
        cfg = hub.root / "runner.json"
        cfg.write_text(json.dumps(dict(json.loads(cfg.read_text()), capacity=n, turns_at_once=n)))
        (hub.root / "fake-provider").write_text(PROVIDER)
        normal, started, completed = hub.handle, Counter(), Counter()

        def handle(path, data, key):
            if path.endswith("/start-place"):
                assert not data.get("waiting")
                return 200, {"reserved": True}
            if path.endswith("/started"):
                started[path.split("/")[1]] += 1
            if path.endswith("/complete"):
                completed[path.split("/")[1]] += 1
            status, answer = normal(path, data, key)
            if path == "runners/heartbeat":
                assert data["capacity"] == n
                answer.update(turns_at_once=n, start_places=True)
            if path == "jobs/claim" and answer["attempt"]:
                a = answer["attempt"]
                a["start_reservation_seconds"] = 180
                a["message"]["from_actor"] = "human:fixture"
            return status, answer

        hub.handle = handle
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        hub_before = resource.getrusage(resource.RUSAGE_SELF)
        begin = time.monotonic_ns()
        with subprocess.Popen([RUNNER, "run"], **hub.options, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
            try:
                markers = [hub.root / ("waiting-" + aid) for aid in aids]
                while not all(p.is_file() and p.stat().st_size for p in markers):
                    row["present"] = sum(p.exists() for p in markers)
                    assert proc.poll() is None and time.monotonic_ns() - begin < 45_000_000_000
                    time.sleep(.005)
                ready = time.monotonic_ns()
                peers = {int(p.read_text()) for p in markers}
                assert len(peers) == n and children(proc.pid) == peers
                assert in_flight(hub.root) == n and not completed and started == Counter(aids)
                stamp = time.monotonic_ns()
                runner_rss, runner_pss = memory(proc.pid)
                snapshots = [memory(pid) for pid in sorted(peers)]
                hub_rss, hub_pss = memory(os.getpid())
                end = time.monotonic_ns()
                assert children(proc.pid) == peers and in_flight(hub.root) == n
                row.update(present=n, runner_kib=runner_rss, children_kib=sum(x[0] for x in snapshots),
                           runner_pss_kib=runner_pss, children_pss_kib=sum(x[1] for x in snapshots),
                           hub_kib=hub_rss, hub_pss_kib=hub_pss, child_kib=[x[0] for x in snapshots],
                           sample_us=(end-stamp)//1000, ready_us=(ready-begin)//1000)
                (hub.root / "release").touch()
                row.update(exit_cpu(proc))
                assert proc.wait(timeout=45) == 0
            finally:
                if proc.poll() is None:
                    (hub.root / "release").touch()
                    proc.terminate()
                    proc.wait(timeout=10)
        elapsed = (time.monotonic_ns()-begin)/1e9
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        hub_after = resource.getrusage(resource.RUSAGE_SELF)
        hub_user = hub_after.ru_utime - hub_before.ru_utime
        hub_system = hub_after.ru_stime - hub_before.ru_stime
        row.update(hub_user_s=hub_user, hub_system_s=hub_system, hub_cpu_s=hub_user+hub_system)
        user = after.ru_utime - before.ru_utime
        system = after.ru_stime - before.ru_stime
        error = user + system - row["runner_cpu_s"] - row["children_cpu_s"]
        row["cpu_rounding_s"] = error
        assert abs(error) <= 4/row["ticks_per_s"], "role CPU does not reconcile"
        row.update(user_s=user, system_s=system, cpu_s=user+system, avg_cores=(user+system)/elapsed,
                   wall_s=elapsed, starts=sum(started.values()), completed=sum(completed.values()))
        for field in ("inblock", "oublock", "nvcsw", "nivcsw"):
            row[field] = getattr(after, "ru_"+field) - getattr(before, "ru_"+field)
        assert started == completed == Counter(aids) and hub.claims == n and in_flight(hub.root) == 0
        total = 0
        pieces = 0
        with closing(sqlite3.connect(hub.root / "runner.sqlite")) as db:
            for aid in aids:
                answer = hub.completions[aid]
                assert answer["outcome"] == "completed" and answer["text"] == f"done-{aid}-ok"
                phase, ack, body = db.execute("SELECT phase,ack,completion FROM attempts WHERE id=?", (aid,)).fetchone()
                records = db.execute("SELECT seq,kind,payload FROM events WHERE attempt_id=? ORDER BY seq", (aid,))
                events = [dict(seq=i, kind=k, payload=json.loads(p)) for i, k, p in records]
                assert phase == "synced" and answer == json.loads(body) and ack == len(events) == answer["last_seq"]
                assert events == list(hub.events[aid].values())
                # Three writes per child, same barrier and payload as the
                # frozen cohorts. A delayed child may span a gather deadline.
                text = [e["payload"]["text"] for e in events if e["kind"] == "delta"]
                assert text in ([f"done-{aid}-ok"], ["done-" + aid, "-ok"],
                                ["done-", aid + "-ok"], ["done-", aid, "-ok"])
                pieces += len(text)
                total += len(events)
        row.update(events=total, delta_rows=pieces, emitted_fragments=3*n, exact=True)


if __name__ == "__main__":
    assert platform.machine() == "x86_64" and os.environ["RUNNER_ENVIRONMENT"] == "github-hosted"
    n = int(sys.argv[2])
    cpu = next(x.split(":", 1)[-1].strip() for x in Path("/proc/cpuinfo").read_text().splitlines()
               if x.startswith("model name"))
    for sample in range(1, 6):
        result = dict(turns=n, sample=sample, revision=os.environ["GITHUB_SHA"], run=os.environ["GITHUB_RUN_ID"],
                      cpu=cpu, binary_bytes=RUNNER.stat().st_size, exact=False)
        try:
            trial(n, result)
        finally:
            print(json.dumps(result, sort_keys=True), flush=True)
