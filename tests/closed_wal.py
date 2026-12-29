"""Observe a clean shutdown with the pinned URI before opening any other connection."""
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

from integration import fixture, in_flight, run, RUNNER


def check(root, expected):
    sidecars = [suffix for suffix in ("wal", "shm") if (root / ("runner.sqlite-" + suffix)).exists()]
    print("clean-close reader", sqlite3.sqlite_version, "sidecars", sidecars, "expected", expected, flush=True)
    if sys.platform == "darwin" and not (root / "control.sqlite").exists():
        assert sidecars == ["wal", "shm"]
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

# Control copy of a checkpointed database. Never remove sidecars from a
# database, since they can contain committed work. No read-write connection
# is opened on the independent copy before the read-only compatibility probe.
from contextlib import closing
import shutil

with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as directory:
    root = Path(directory)
    source = root / "control.sqlite"
    with closing(sqlite3.connect(source)) as db:
        assert db.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        db.execute("CREATE TABLE attempts(phase TEXT)")
        db.execute("INSERT INTO attempts VALUES('running')")
        db.commit()
        assert db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone() == (0, 0, 0)
    shutil.copyfile(source, root / "runner.sqlite")
    try:
        check(root, 1)
    except sqlite3.OperationalError as error:
        # This is a diagnostic of an outside reader. Every real runner
        # database above must pass, including on this SQLite version.
        print("LIMITATION checkpoint-only copy", type(error).__name__,
              getattr(error, "sqlite_errorname", "no-extended-code"), flush=True)
    else:
        print("PASS checkpoint-only copy", flush=True)
