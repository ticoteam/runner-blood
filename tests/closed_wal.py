"""Observe a clean shutdown with the pinned URI before opening any other connection."""
from pathlib import Path
import sqlite3
import subprocess
import tempfile

from integration import fixture, in_flight, run, RUNNER


def check(root, expected):
    sidecars = [suffix for suffix in ("wal", "shm") if (root / ("runner.sqlite-" + suffix)).exists()]
    print("clean-close reader", sqlite3.sqlite_version, "sidecars", sidecars, "expected", expected, flush=True)
    assert in_flight(root) == expected


with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as directory:
    root = Path(directory)
    (root / ".synthetic").touch()
    for count in (1, 0):
        subprocess.run([RUNNER, "storage-fixture"], cwd=root, check=True, stdout=subprocess.DEVNULL,
                       env={"HOME": directory, "PATH": "/usr/bin:/bin"}, timeout=30)
        check(root, count)

with fixture(["completed"]) as hub:
    run(hub)
    assert hub.completions["a1"]["outcome"] == "completed"
    check(hub.root, 0)
print("PASS updater query after clean close, interrupted recovery and completed turn")
