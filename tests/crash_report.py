"""A runner that crashes tells the hub at its next start: the version and the place, and nothing else."""
import json
from pathlib import Path
import re
import signal
import subprocess
import time

from integration import RUNNER, VERSION, fixture

CANARY = "private-canary"


def configure(hub, idle, **health):
    path = hub.root / "runner.json"
    current = json.loads(path.read_text())
    current.update(synthetic=dict(health=health), idle_exit_ms=idle)
    path.write_text(json.dumps(current))


def listening(hub, answers=()):
    posts, original, answers = [], hub.handle, list(answers)

    def handle(path, data, key):
        if path == "runners/errors":
            posts.append(data)
            return answers.pop(0) if answers else 200, {}
        return original(path, data, key)

    hub.handle = handle
    return posts


def start(hub):
    hub.options["env"]["TOKEN"] = CANARY
    return subprocess.Popen([RUNNER, "run"], **hub.options, stderr=subprocess.PIPE, text=True)


def finished(process):
    said = process.communicate(timeout=35)[1]
    return process.returncode, said


def by_signal():
    with fixture() as hub:
        posts = listening(hub)
        configure(hub, 20000)
        process = start(hub)
        end = time.monotonic() + 20
        while not hub.heartbeat:
            assert time.monotonic() < end and process.poll() is None
            time.sleep(.05)
        process.send_signal(signal.SIGSEGV)
        code, _ = finished(process)
        # Blood's runtime turns the signal into this code on macOS.
        assert code in (-signal.SIGSEGV, 128 + signal.SIGSEGV), code
        assert posts == []
        configure(hub, 400)
        code, _ = finished(start(hub))
        assert code == 0, code
        assert posts == [dict(version=VERSION, panics=[dict(file="", line=0)])], posts


def by_trap():
    with fixture() as hub:
        # The hub refuses the first report, which must not lose it.
        posts = listening(hub, [503])
        configure(hub, 5000, crash_at_ms=300)
        code, said = finished(start(hub))
        print("      ", said.strip()[:300], flush=True)
        assert code not in (0, None) and "blood trap:" in said, (code, said)
        configure(hub, 400)
        assert finished(start(hub))[0] == 0 and finished(start(hub))[0] == 0
        assert len(posts) == 2 and posts[0] == posts[1], posts
        report = posts[0]
        assert set(report) == {"version", "panics"} and report["version"] == VERSION and len(report["panics"]) == 1
        place = report["panics"][0]
        source = Path(__file__).resolve().parent.parent / place["file"]
        assert set(place) == {"file", "line"} and re.fullmatch(r"src/[a-z_/]+\.blood", place["file"]), place
        assert "none[c.planned]" in source.read_text().splitlines()[place["line"] - 1], place
        assert CANARY not in json.dumps(posts) and str(hub.root) not in json.dumps(posts)
        # The same crash again within the hour is not news, and a good start sends nothing.
        configure(hub, 5000, crash_at_ms=300)
        assert finished(start(hub))[0] not in (0, None)
        configure(hub, 400)
        assert finished(start(hub))[0] == 0 and finished(start(hub))[0] == 0
        assert len(posts) == 2, posts


failed = []
for check in (by_signal, by_trap):
    try:
        check()
        print("   ok  ", check.__name__, flush=True)
    except AssertionError as error:
        failed.append(check.__name__)
        print("   FAIL", check.__name__, str(error)[:1000], flush=True)
if failed:
    raise SystemExit("failed: " + ", ".join(failed))
print("PASS crash reports by signal and by trap, retried, once an hour and without anything private")
