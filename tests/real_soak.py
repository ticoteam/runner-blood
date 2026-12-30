#!/usr/bin/python3 -B
"""Run many short turns at once for a long time and fail if the runner keeps growing.

    real_soak.py RUNNER [--seed N] [--minutes N] [--places N] [--known NAME,NAME] [--connection-files N]
                 [--leak N | --leave NAME] [--plain]

Every ten seconds, or every two in a short run, it reads the memory the runner
holds, its connections, other descriptors, threads and children, and the size of
its state. The first part of the run is warm-up. After it, a measure fails when it
rises through all three thirds of the run and by more than its allowance.

Memory is judged by what the runner has asked for and not given back, counted by
held_memory.c, and by what it has beside its allocator. The size of the process is
shown and not judged: an allocator keeps freed memory, a different amount in each
run. With --leak N one freed block in N is never freed, and the run passes only if
that is found.

Threads are judged by what they are. The runner's own must not grow in number. A
pool (Tokio's, in the Rust runner) makes a thread whenever all it has are at work
and keeps it as long as it gets work every ten seconds, so under load its size is
the most work it ever had at one moment: it creeps up without a leak, and is
judged against its limit. A pool thread that does nothing for longer than that is
held by work that never ends, and those must not grow either. With --leave NAME a
thread of that name is left behind every five seconds, and the run passes only if
that is found.

held_memory.c is loaded into the runner, so this needs one linked against glibc.
The Rust runner is released static, which loads nothing: --plain judges that one
by all but its memory."""
import argparse
from collections import Counter, deque
import json
import os
from pathlib import Path
import random
import statistics
import struct
import subprocess
import tempfile
import time

from faultlab import Hub, Lab, MODEL_KEY, RUNNER_TOKEN, until

# What a measure may rise by from the first third to the last: a share of it and a fixed part.
ALLOWED = dict(held_kb=(.08, 512), beside_kb=(.08, 2048), connections=(0, 4), descriptors=(0, 4), own_threads=(0, 2), held_threads=(0, 2),
               children=(0, 4), database_kb=(.1, 512), state_kb=(.1, 1024), state_files=(.05, 5),
               temporary_files=(0, 3))
SHOWN = ("rss_kb", "heaps_kb", "held_blocks", "leaked_kb", "pool_threads")
# Tokio gives this name to its workers, at most eight in the runner, and to the threads for work that blocks, at most
# 512. One of those ends after ten seconds without work.
POOL, POOL_LIMIT, POOL_IDLE = "tokio-rt-worker", 8 + 512, 10
# The runner's record of its turns grows by design up to five files of 10 MB, so its measure is that limit.
RECORDS, RECORD_LIMIT = "flight.ndjson", 5 * 10 * 1024


def descendants(pid):
    parents = {}
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                fields = (entry / "stat").read_text().rpartition(")")[2].split()
            except OSError:
                continue
            parents.setdefault(int(fields[1]), []).append(int(entry.name))
    found, ahead = 0, [pid]
    while ahead:
        below = parents.get(ahead.pop(), [])
        found += len(below)
        ahead += below
    return found


def sizes(folder, only=""):
    """Bytes and number of files. The runner may remove one while this looks."""
    total = count = 0
    for place, _, names in os.walk(folder):
        for name in names:
            if not name.startswith(only):
                continue
            try:
                total += os.lstat(os.path.join(place, name)).st_size
                count += 1
            except OSError:
                pass
    return total, count


def descriptors(pid, each):
    """The connections, and the descriptors beside them. The number of connections follows the load from second to
    second and each has EACH descriptors, so in one sum they would hide a small leak or look like one."""
    names = []
    for entry in Path(f"/proc/{pid}/fd").iterdir():
        try:
            names.append(os.readlink(entry))
        except OSError:
            pass
    connections = sum(name.startswith("socket:") for name in names)
    return connections, len(names) - each * connections


class Threads:
    """Which threads a process has, and which of its pool have done nothing for longer than an idle one lives."""
    def __init__(self):
        self.looks = deque()

    def look(self, pid):
        now, names, switches = time.monotonic(), {}, {}
        for task in Path(f"/proc/{pid}/task").iterdir():
            try:
                names[task.name] = (task / "comm").read_text().strip()
                switches[task.name] = sum(int(line.split()[1]) for line in (task / "status").read_text().splitlines()
                                          if "ctxt_switches" in line)
            except OSError:
                names.pop(task.name, None)
        self.looks.append((now, switches))
        while len(self.looks) > 1 and now - self.looks[1][0] > POOL_IDLE + 2:
            self.looks.popleft()
        then, before = self.looks[0]
        pool = [task for task, name in names.items() if name == POOL]
        held = [task for task in pool if now - then > POOL_IDLE + 2 and before.get(task) == switches[task]]
        self.names = Counter(names.values())
        return dict(own_threads=len(names) - len(pool), held_threads=len(held), pool_threads=len(pool))


def sample(lab, held, looks, each=3):
    here = Path(f"/proc/{lab.process.pid}")
    status = dict(line.split(":", 1) for line in (here / "status").read_text().splitlines())
    database = 0
    for path in lab.databases():
        database += sum(os.stat(f"{path}{ending}").st_size for ending in ("", "-wal") if os.path.exists(f"{path}{ending}"))
    state, files = sizes(lab.state)
    records, _ = sizes(lab.state, RECORDS)
    connections, others = descriptors(lab.process.pid, each)
    memory = {}
    if held:
        told = held.read_bytes() if held.exists() else b""
        assert len(told) == 32, "the runner did not load held_memory.c: a static one needs --plain"
        size, blocks, heaps, leaked = struct.unpack("4q", told)
        memory = dict(held_kb=size // 1024, beside_kb=int(status["RssAnon"].split()[0]) - heaps // 1024,
                      heaps_kb=heaps // 1024, held_blocks=blocks, leaked_kb=leaked // 1024)
    return dict(**memory, rss_kb=int(status["VmRSS"].split()[0]), connections=connections, descriptors=others,
                **looks.look(lab.process.pid),
                children=descendants(lab.process.pid), database_kb=database // 1024,
                state_kb=(state - records) // 1024, record_kb=records // 1024, state_files=files,
                temporary_files=sizes(lab.root / "tmp")[1])


def growth(samples):
    """The measures that rise through every third by more than they may."""
    third = len(samples) // 3
    parts = [samples[:third], samples[third:2 * third], samples[2 * third:]]
    found, table = [], {}
    for name in (name for name in (*ALLOWED, *SHOWN) if name in samples[0]):
        first, middle, last = (statistics.median(row[name] for row in part) for part in parts)
        table[name] = [first, middle, last, max(row[name] for row in samples)]
        if name in SHOWN:
            continue
        share, fixed = ALLOWED[name]
        if first < middle < last and last - first > max(first * share, fixed):
            found.append(f"{name} rose from {first} to {middle} to {last}")
    record = [row["record_kb"] for row in samples]
    table["record_kb"] = [statistics.median(row["record_kb"] for row in part) for part in parts] + [max(record)]
    if max(record) > RECORD_LIMIT:
        found.append(f"the record of turns reached {max(record)} kB, over its limit of {RECORD_LIMIT}")
    if table["pool_threads"][3] > POOL_LIMIT:
        found.append(f"the pool reached {table['pool_threads'][3]} threads, over its limit of {POOL_LIMIT}")
    return found, table


def main():
    asked = argparse.ArgumentParser()
    asked.add_argument("runner")
    asked.add_argument("--seed", type=int, default=int.from_bytes(os.urandom(4), "big"))
    asked.add_argument("--minutes", type=float, default=30)
    asked.add_argument("--places", type=int, default=16)
    asked.add_argument("--known", default="")
    asked.add_argument("--connection-files", type=int, default=3, help="a libcurl connection has two pipe ends beside its socket")
    asked.add_argument("--leak", type=int, default=0, help="leave one freed block in N alive, and pass only if that is found")
    asked.add_argument("--leave", default="", help="leave a thread of this name behind every five seconds, and pass only if that is found")
    asked.add_argument("--plain", action="store_true", help="load nothing into the runner, and do not judge its memory")
    args = asked.parse_args()
    assert (args.leak > 0) + bool(args.leave) + args.plain < 2, "--leak, --leave and --plain are one run each"
    step = 2 if args.minutes < 10 else 10
    print(f"seed {args.seed}", flush=True)
    dice, found = random.Random(args.seed), {}
    with tempfile.TemporaryDirectory(prefix="runner-soak-", dir="/tmp") as scratch:
        hub = Hub(lanes=args.places, lease=60, places=args.places, keep=400)
        lab = Lab(args.runner, Path(scratch) / "lab", hub)
        held, looks, extra = None, Threads(), {}
        if not args.plain:
            counter, held = Path(scratch) / "held_memory.so", Path(scratch) / "held"
            subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-fPIC", "-shared", "-o", counter,
                            Path(__file__).with_name("held_memory.c"), "-lpthread", "-ldl"], check=True)
            extra = dict(LD_PRELOAD=str(counter), HELD_PROGRAM=str(lab.runner), HELD_FILE=str(held))
            if args.leak:
                extra["HELD_LEAK"] = str(args.leak)
            if args.leave:
                extra["HELD_THREADS"] = args.leave
        try:
            lab.start(**extra)
            began = time.monotonic()
            end, due, samples = began + args.minutes * 60, began + step, []
            while (now := time.monotonic()) < end:
                assert lab.process.poll() is None, f"the runner ended by itself with {lab.process.returncode}: {lab.said()}"
                while hub.waiting() < 2 * args.places:
                    hub.add(dice.randint(3, 40), dice.uniform(.005, .05))
                if now >= due:
                    due += step
                    samples.append(sample(lab, held, looks, args.connection_files))
                    if len(samples) % (60 // step) == 0:
                        print(f"{(now - began) / 60:5.0f} min, {hub.settled} turns, {json.dumps(samples[-1])}", flush=True)
                time.sleep(.05)
            try:
                until(lambda: not hub.open, 120, "")
            except AssertionError:
                found["lost"] = [f"{len(hub.open)} jobs never ended"]
            turns = hub.settled
            time.sleep(15)
            print(f"15 seconds after the last turn: {json.dumps(sample(lab, held, looks, args.connection_files))}", flush=True)
            print("its threads:", ", ".join(f"{count} {name}" for name, count in sorted(looks.names.items())))
            lab.stop()
            grown, table = growth(samples[len(samples) // 5:])
            found["growth"] = grown
            found["rules"] = hub.violations
            twice = [job for job, count in Counter(row["job"] for row in lab.rows("prompt")).items() if count > 1]
            found["twice"] = [f"{job} ran twice" for job in twice]
            found["secrets"] = lab.holding("-attempt-token", MODEL_KEY, RUNNER_TOKEN)
            found["orphans"] = [f"provider {pid} outlived a clean stop" for pid in lab.providers()]
            lab.check_databases()
        finally:
            lab.close()
    print(f"{turns} turns in {args.minutes} minutes, {dict(hub.outcomes)}, {len(hub.stranded)} claims lapsed unstarted")
    print("measure: median of each third after warm-up, then the peak")
    for name, row in table.items():
        print(f"  {name:16}", *(f"{value:12.0f}" for value in row))
    assert turns > args.minutes * 60, "this was not a load"
    known = {name for name in args.known.split(",") if name}
    found = {name: rows for name, rows in found.items() if rows}
    if args.leak or args.leave:
        measure = "held_kb " if args.leak else "held_threads " if args.leave == POOL else "own_threads "
        seen = [row for row in found.get("growth", []) if row.startswith(measure)]
        assert seen, f"what was left behind on purpose did not show in {measure}"
        print("  ", *seen)
        found["growth"] = [row for row in found["growth"] if row not in seen]
        found = {name: rows for name, rows in found.items() if rows}
    for name, rows in sorted(found.items()):
        print(f"{'KNOWN' if name in known else 'FAIL'} {name}: {len(rows)}")
        for row in rows[:12]:
            print("   ", row)
    gone, fresh = known - found.keys(), found.keys() - known
    if gone:
        print("These known failures did not happen, so take them out of --known:", *sorted(gone))
    if gone or fresh:
        print(f"Replay with --seed {args.seed} --minutes {args.minutes} --places {args.places}")
        raise SystemExit(1)
    print("PASS")


if __name__ == "__main__":
    main()
