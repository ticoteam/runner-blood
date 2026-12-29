"""The soak with a sample each second, and the descriptors by kind. Usage: files.py OUT RUNNER [soak options]."""
from pathlib import Path
from collections import Counter
import json
import os
import sys
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
import real_soak  # noqa: E402

out = open(sys.argv.pop(1), "a")
runs, start = [], real_soak.Lab.start


def kinds(pid):
    found = Counter()
    for name in os.listdir(f"/proc/{pid}/fd"):
        try:
            found[os.readlink(f"/proc/{pid}/fd/{name}").partition(":")[0].rpartition("/")[2][:24]] += 1
        except OSError:
            pass
    return found


def watch(lab, rows):
    begin = time.monotonic()
    while lab.process.poll() is None:
        try:
            rows.append(dict(at=round(time.monotonic() - begin, 1), children=real_soak.descendants(lab.process.pid), **kinds(lab.process.pid)))
        except OSError:
            break
        time.sleep(1)


def begun(lab, *rest, **named):
    done = start(lab, *rest, **named)
    rows = []
    runs.append(rows)
    threading.Thread(target=watch, args=(lab, rows), daemon=True).start()
    return done


real_soak.Lab.start = begun
try:
    real_soak.main()
finally:
    for rows in runs:
        out.write(json.dumps(rows) + "\n")
    out.close()
