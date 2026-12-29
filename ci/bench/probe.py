"""What the runner's own processes use, from /proc and the kernel's fsync tracepoints.

It runs as root, because a runner may hide its files in /proc from its own user.
The stand-in provider is recognised by its program file and kept apart, with
everything it starts: only its memory is reported, in a number of its own. One
command a line on stdin: `mark` answers with a full reading, `seen` with
every sample taken since the start, and `stop` does the same and ends."""
import json
import os
from pathlib import Path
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


class Tree:
    def __init__(self, root, provider):
        self.root, self.provider = root, provider
        self.own, self.providers, self.tids, self.names = [root], [], set(), set()

    def scan(self):
        children = {}
        for name in os.listdir("/proc"):
            row = stat(name) if name.isdigit() else None
            if row:
                children.setdefault(row[0], []).append(int(name))
        own, providers, queue = [], [], [(self.root, False)]
        while queue:
            pid, lent = queue.pop()
            try:
                lent = lent or os.readlink(f"/proc/{pid}/exe") == self.provider
            except OSError:
                pass
            (providers if lent else own).append(pid)
            queue += [(child, lent) for child in children.get(pid, [])]
        self.own, self.providers = own, providers
        for pid in own:
            for tid in {int(name) for name in listed(f"/proc/{pid}/task")} - self.tids:
                self.names.add(read(f"/proc/{pid}/task/{tid}/comm").strip())
                self.tids.add(tid)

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
    tree, samples, count = Tree(int(sys.argv[1]), sys.argv[2]), [], 0
    trace(True)
    try:
        tree.scan()
        print("ready", flush=True)
        while True:
            if select.select([sys.stdin], [], [], .1)[0]:
                word = sys.stdin.readline().strip()
                if word not in ("mark", "seen"):
                    break
                print(json.dumps(tree.full() if word == "mark" else samples), flush=True)
                continue
            count += 1
            if count % 5 == 0:
                tree.scan()
            busy, whole = machine()
            row = dict(at=time.monotonic_ns(), cpu_ms=tree.cpu()[0], busy=busy, whole=whole)
            samples.append(row | (tree.size() if count % 10 == 0 else {}))
        print(json.dumps(samples), flush=True)
    finally:
        trace(False)


main()
