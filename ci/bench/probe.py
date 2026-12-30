"""What the runner's own processes use, from /proc and the kernel's fsync tracepoints.

It runs as root, because a runner may hide its files in /proc from its own user.
The stand-in provider is recognised by its program file and kept apart, with
everything it starts: its memory and its processor time are numbers of their own.
PROVIDER_EXE may be several files. One
command a line on stdin: `mark` answers with a full reading, `seen` with
every sample taken since the start, `starts` with every provider the runner
started, and `stop` answers like `seen` and ends."""
import json
import os
from pathlib import Path
import re
import select
import sys
import time

TRACE = Path("/sys/kernel/tracing/instances") / f"bench-{os.getpid()}"
CALLS = ("fsync", "fdatasync", "sync_file_range", "msync")
HIST = "hist:keys=common_pid.execname:size=8192"
TICK = os.sysconf("SC_CLK_TCK")


def read(path):
    try:
        return Path(path).read_text()
    except (OSError, UnicodeDecodeError):
        return ""


def listed(path):
    try:
        return os.listdir(path)
    except OSError:
        return []


def stat(pid):
    """The parent, its own ticks and the ticks of children it has waited for."""
    text = read(f"/proc/{pid}/stat")
    if not text:
        return None
    fields = text.rsplit(")", 1)[1].split()
    return int(fields[1]), int(fields[11]) + int(fields[12]), int(fields[13]) + int(fields[14])


def born(pid):
    # Every runner names the agent like this to what it starts, and not every runner starts it in the agent's folder.
    agent = re.search(r"(?:^|\0)HUB_EMPLOYEE=([^\0]*)", read(f"/proc/{pid}/environ"))
    text = read(f"/proc/{pid}/stat")
    ticks = int(text.rsplit(")", 1)[1].split()[19]) if text else 0
    apart = time.clock_gettime_ns(time.CLOCK_BOOTTIME) - time.monotonic_ns()
    return dict(agent=agent[1] if agent else "", began=ticks * 10 ** 9 // TICK - apart)


class Tree:
    def __init__(self, root, provider):
        self.root, self.provider = root, provider
        self.own, self.providers, self.tids, self.names = [root], [], set(), set()
        # Each provider the runner started, with what it and all it started had used when last seen, and those that ended.
        self.heads, self.started, self.ended_ms = {}, set(), 0
        # The agent of each of `started`, when it began on the clock everyone here uses (to a tick), and when it was last seen.
        self.starts = {}

    def scan(self):
        children, heads = {}, {}
        for name in os.listdir("/proc"):
            row = stat(name) if name.isdigit() else None
            if row:
                children.setdefault(row[0], []).append(int(name))
        own, providers, queue = [], [], [(self.root, 0)]
        while queue:
            pid, lent = queue.pop()  # `lent` is the provider it belongs to
            try:
                if not lent and os.readlink(f"/proc/{pid}/exe") in self.provider:
                    lent, heads[pid] = pid, []
            except OSError:
                pass
            (providers if lent else own).append(pid)
            if lent:
                heads[lent].append(pid)
            queue += [(child, lent) for child in children.get(pid, [])]
        self.own, self.providers = own, providers
        for pid in heads.keys() - self.started:
            if "app-server" in read(f"/proc/{pid}/cmdline"):
                self.started.add(pid)
                self.starts[pid] = born(pid)
        for pid in heads.keys() & self.starts.keys():
            if not self.starts[pid]["agent"]:
                self.starts[pid] = born(pid)  # the first look may have come before it had its variables
            self.starts[pid]["seen"] = time.monotonic_ns()
        self.heads = {pid: (those, self.heads.get(pid, (None, 0))[1]) for pid, those in heads.items()} | {
            pid: held for pid, held in self.heads.items() if pid not in heads}
        self.lent()
        for pid in own:
            for tid in {int(name) for name in listed(f"/proc/{pid}/task")} - self.tids:
                self.names.add(read(f"/proc/{pid}/task/{tid}/comm").strip())
                self.tids.add(tid)

    def lent(self):
        """Milliseconds used by the providers that live. One that ended goes over to its parent's ended children, and
        what it had when last seen to `ended_ms`."""
        for pid, (those, _) in list(self.heads.items()):
            row = stat(pid)
            if row is None:
                self.ended_ms += self.heads.pop(pid)[1]
                continue
            self.heads[pid] = those, sum(used[1] + used[2] for used in map(stat, those) if used) * 1000 / TICK
        return sum(used for _, used in self.heads.values())

    def cpu(self):
        """Milliseconds used by the live processes, and by children that have ended."""
        rows = [row for row in map(stat, self.own) if row]
        return sum(row[1] for row in rows) * 1000 / TICK, sum(row[2] for row in rows) * 1000 / TICK

    def memory(self, pids):
        return sum(int(line.split()[1]) for pid in pids
                   for line in read(f"/proc/{pid}/smaps_rollup").splitlines() if line.startswith("Pss:"))

    def size(self):
        return dict(pss_kib=self.memory(self.own), provider_pss_kib=self.memory(self.providers),
                    descriptors=sum(len(listed(f"/proc/{pid}/fd")) for pid in self.own),
                    threads=sum(len(listed(f"/proc/{pid}/task")) for pid in self.own))

    def full(self):
        self.scan()
        disk = dict(line.split(": ") for line in read(f"/proc/{self.root}/io").splitlines())
        live, gone = self.cpu()
        return dict(at=time.monotonic_ns(), cpu_ms=live, gone_ms=gone, syncs=syncs(self), **self.size(),
                    provider_ms=self.lent(), provider_ended_ms=self.ended_ms, provider_starts=len(self.started),
                    programs=sorted(read(f"/proc/{pid}/comm").strip() for pid in self.own),
                    providers=len(self.providers), written=int(disk.get("write_bytes", 0)),
                    write_calls=int(disk.get("syscw", 0)))


def trace(on):
    try:
        if on:
            TRACE.mkdir()
        for call in CALLS:
            (TRACE / f"events/syscalls/sys_enter_{call}/trigger").write_text(HIST if on else "!" + HIST)
        if not on:
            TRACE.rmdir()
    except OSError as error:
        print(f"fsync calls cannot be counted: {error}", file=sys.stderr)


def syncs(tree):
    """Calls so far by the runner's threads. A thread that came and went between two scans is known by its name."""
    if not TRACE.exists():
        return None
    counts = dict.fromkeys(CALLS, 0)
    for call in CALLS:
        for line in read(TRACE / f"events/syscalls/sys_enter_{call}/hist").splitlines():
            # { common_pid: tokio-runtime-w [       2417] } hitcount:          3
            if "hitcount:" not in line or "common_pid:" not in line:
                continue
            name, _, rest = line.split("common_pid:", 1)[1].rpartition("[")
            if int(rest.split("]")[0]) in tree.tids or name.strip() in tree.names:
                counts[call] += int(line.rsplit("hitcount:", 1)[1])
    return counts


def machine():
    fields = [int(value) for value in read("/proc/stat").splitlines()[0].split()[1:9]]
    return sum(fields) - fields[3] - fields[4], sum(fields)


def main():
    tree, samples, count = Tree(int(sys.argv[1]), sys.argv[2:]), [], 0
    trace(True)
    try:
        tree.scan()
        print("ready", flush=True)
        while True:
            if select.select([sys.stdin], [], [], .1)[0]:
                word = sys.stdin.readline().strip()
                if word == "starts":
                    tree.scan()
                    print(json.dumps([one | dict(pid=pid, used_ms=tree.heads.get(pid, (None, None))[1]) for pid, one in tree.starts.items()]), flush=True)
                    continue
                if word not in ("mark", "seen"):
                    break
                print(json.dumps(tree.full() if word == "mark" else samples), flush=True)
                continue
            count += 1
            if count % 5 == 0:
                tree.scan()
            else:
                tree.lent()
            busy, whole = machine()
            row = dict(at=time.monotonic_ns(), cpu_ms=tree.cpu()[0], busy=busy, whole=whole)
            samples.append(row | (tree.size() if count % 10 == 0 else {}))
        print(json.dumps(samples), flush=True)
    finally:
        trace(False)


main()
