"""Observe anonymous process counts and RSS totals for a timed Linux job step."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted" or sys.platform != "linux":
    sys.exit("requires hosted Linux")

# Use only numeric process information. A child can leave between reads.
# RSS may double-count shared mappings and a 100 ms sample can miss peaks.
def observe(root):
    pending, seen, rss = [root], set(), 0
    while pending:
        pid = pending.pop()
        if pid in seen:
            continue
        seen.add(pid)
        base = Path("/proc") / str(pid)
        try:
            rss += int((base / "statm").read_text().split()[1])
            for thread in (base / "task").iterdir():
                pending.extend(int(child) for child in (thread / "children").read_text().split())
        except (OSError, IndexError):
            continue
    return rss * (os.sysconf("SC_PAGE_SIZE") // 1024), len(seen)


label = sys.argv[1]
child = subprocess.Popen(sys.argv[2:])
peak, count, samples = 0, 0, 0
while child.poll() is None:
    size, number = observe(child.pid)
    samples += 1
    if size > peak:
        peak, count = size, number
    time.sleep(.1)
row = dict(phase=label, samples=samples, peak_tree_rss_kib=peak, count_at_peak=count)
print(json.dumps(row))
with (Path(os.environ["RUNNER_TEMP"]) / "samples.jsonl").open("a") as out:
    print(json.dumps(row), file=out)
sys.exit(child.returncode)
