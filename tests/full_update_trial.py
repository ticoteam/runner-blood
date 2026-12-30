"""A new version is on trial until it has reached the hub. One that crashes, stays
silent or is cut off by a power failure is undone by the version before it, and a
computer that is only offline keeps both and goes on waiting. The same holds for a version
that the runner fetched by itself, because its hub named it. Every home, hub and release is synthetic."""
from contextlib import contextmanager
import gzip
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import resource
import signal
import subprocess
import sys
import tempfile
import threading
import time

from real_os_disk import volume

RUNNER = Path(sys.argv[1]).resolve()
MAC = sys.platform == "darwin"
OLD, NEW = "0.5.4", "0.5.5"
ASSET = f"tico-runner-{'macos' if MAC else 'linux'}-{'arm64' if platform.machine() in ('arm64', 'aarch64') else 'x86_64'}.gz"
CRASHES = "echo $$ >> \"$HOME/starts\"\nexit 3"
SILENT = "echo $$ >> \"$HOME/starts\"\nexec sleep 600"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}"
        body = json.loads(raw)
        server, status = self.server, 200
        if self.path.startswith("/release/"):
            data = server.files.get(self.path)
            status, data = (404, b"") if data is None else (200, data)
        elif server.deaf and self.path.endswith(("runners/heartbeat", "runners/errors")):
            if self.path.endswith("runners/heartbeat"):
                server.unheard.append(body)
            status, data = 503, b"{}"
        elif server.down:
            status, data = 503, b"{}"
        elif self.path.endswith("runners/errors"):
            server.crashes.append(body)
            data = b"{}"
        else:
            route = self.path[8:]
            if route == "runners/heartbeat":
                server.beats.append(body)
                server.updates.append(raw.count(b'"update":{'))
            known = route.split("?")[0] in ("runners/heartbeat", "runners/desired")
            answer = [] if route == "runners/assignments" else server.desired if route.startswith("runners/desired") else {}
            status = 200 if known or answer == [] else 404
            data = json.dumps(answer).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    do_POST = do_GET


def script(version, run):
    return f"#!/bin/sh\nif [ \"$1\" = --version ]; then echo 'tico-runner {version} (fixture)'; exit 0; fi\n{run}\n".encode()


def good(folder):
    """The same runner under another version."""
    binary = folder / "good"
    binary.write_bytes(RUNNER.read_bytes().replace(OLD.encode(), NEW.encode()))
    binary.chmod(0o755)
    if MAC:
        subprocess.run(["codesign", "--force", "--sign", "-", binary], check=True, capture_output=True)
    return binary.read_bytes()


def until(check, seconds, what):
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, what
        time.sleep(0.05)


class Computer:
    def __init__(self, root, hub, folder=None):
        self.root, self.hub = root, hub
        folder = folder or root / "registration"
        self.state = folder / "state-live-1"
        self.state.mkdir(parents=True, mode=0o700)
        folder.chmod(0o700)
        self.path = folder / "runner.json"
        (root / "work").mkdir()
        self.path.write_text(json.dumps({"runner_id": "live-1", "token": "synthetic-live-token",
                                         "url": hub.url, "projects_dir": str(root / "work")}))
        self.path.chmod(0o600)
        self.bin = root / "bin"
        self.bin.mkdir()
        self.installed = self.bin / "tico-runner"
        self.installed.write_bytes(RUNNER.read_bytes())
        self.installed.chmod(0o755)
        self.old = self.installed.read_bytes()
        self.env = {"HOME": str(root), "PATH": "/usr/bin:/bin", "USER": "tester", "LOGNAME": "tester"}
        self.process = None

    def update(self, *words):
        done = subprocess.run([self.installed, "--config", self.path, "update", *words], env=self.env, cwd=self.root,
                              capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, (done.stdout, done.stderr)
        return json.loads(done.stdout)

    def publish(self, version, body):
        packed = gzip.compress(body, 1)
        base = f"/release/download/v{version}/"
        self.hub.files = {base + ASSET: packed,
                          base + "tico-runner-SHA256SUMS": f"{hashlib.sha256(packed).hexdigest()}  {ASSET}\n".encode()}

    def follow(self, version, body):
        """The hub wants this version, and a service manager starts the runner again."""
        self.publish(version, body)
        self.hub.desired = dict(version=version, features=dict(runner_drain=True))
        self.path.write_text(json.dumps({**json.loads(self.path.read_text()), "releases": self.hub.url + "/release"}))
        self.env["TICO_SUPERVISED"] = "1"

    def apply(self, version, body, settles=2, limit=6):
        self.publish(version, body)
        assert self.update("--target", version, "--releases", self.hub.url + "/release", "--apply")["applied"] is True
        # The real times are 60 and 180 seconds. Nothing runs yet, so they can be shortened here.
        record = self.state / "update-trial.json"
        if record.exists():
            record.write_text(json.dumps({**json.loads(record.read_text()), "settles": settles, "limit": limit}))

    def start(self):
        self.hub.beats.clear()
        with open(self.root / "run.log", "a") as log:
            self.process = subprocess.Popen([self.installed, "--config", self.path, "run"], env=self.env, cwd=self.root,
                                            stdout=log, stderr=log, start_new_session=True)

    def child(self):
        """The version on trial."""
        found = subprocess.run(["pgrep", "-P", str(self.process.pid)], capture_output=True, text=True).stdout.split()
        return int(found[0]) if found else None

    def said(self):
        return (self.root / "run.log").read_text()

    def cut(self):
        """Everything ends at once, as when the power fails."""
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        self.process.wait()

    def stop(self):
        self.process.send_signal(signal.SIGTERM)
        assert self.process.wait(30) == 0

    def starts(self):
        file = self.root / "starts"
        return len(file.read_text().splitlines()) if file.exists() else 0

    def status(self):
        file = self.state / "update-status.json"
        return json.loads(file.read_text()) if file.exists() else {}

    def reports(self, version, seconds=30):
        until(lambda: self.process.poll() is not None or self.hub.beats and self.hub.beats[-1]["version"] == version,
              seconds, f"a heartbeat of {version}")
        assert self.process.poll() is None, f"the runner ended with {self.process.returncode} and nothing undid the update"

    def undone(self, target, why, seconds=40):
        self.reports(OLD, seconds)
        status = self.status()
        assert status["state"] == "rolled_back" and status["target"] == target and why in status["error"], status
        assert self.installed.read_bytes() == self.old
        assert [entry.name for entry in self.bin.iterdir()] == ["tico-runner"]
        assert not list(self.state.glob("update-trial*")) and not (self.state / "update-healthy").exists()
        until(lambda: self.hub.beats[-1].get("update", {}).get("state") == "rolled_back", 90, "the hub hears of it")
        assert self.hub.beats[-1]["update"]["target"] == target


@contextmanager
def computer(folder=None):
    hub = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    hub.beats, hub.unheard, hub.crashes, hub.files, hub.down, hub.deaf = [], [], [], {}, False, False
    hub.desired, hub.updates = {}, []
    hub.url = f"http://127.0.0.1:{hub.server_port}"
    threading.Thread(target=hub.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    with tempfile.TemporaryDirectory(prefix="runner-trial-", ignore_cleanup_errors=True) as scratch:
        this = Computer(Path(scratch).resolve(), hub, folder)
        try:
            yield this
        except BaseException:
            log = this.root / "run.log"
            print(log.read_text()[-3000:] if log.exists() else "no log", this.status(), flush=True)
            raise
        finally:
            if this.process:
                this.cut()
            hub.shutdown()
            hub.server_close()


def crashes_at_once():
    with computer() as this:
        this.apply("9.9.1", script("9.9.1", CRASHES))
        this.start()
        this.undone("9.9.1", "did not last")
        assert this.starts() == 3
        this.stop()


def never_reaches_the_hub():
    with computer() as this:
        this.apply("9.9.2", script("9.9.2", SILENT))
        this.start()
        this.undone("9.9.2", "hub")
        assert this.starts() == 1


def offline_is_no_failure():
    with computer() as this:
        # Up to 30 seconds lie between two heartbeats after an outage, and the hub answers the old version meanwhile. The
        # limit is longer than that, as the real one is, and the outage is longer than the limit.
        this.apply(NEW, good(this.root), limit=35)
        this.hub.down = True
        this.start()
        time.sleep(40)
        assert this.process.poll() is None and this.status()["state"] == "updating", this.status()
        this.hub.down = False
        this.reports(NEW, 90)
        until(lambda: this.status()["state"] == "healthy", 30, "the new version is kept")
        assert this.installed.read_bytes() != this.old


def power_cuts():
    with computer() as this:
        this.apply(NEW, good(this.root), settles=8)
        this.start()
        this.reports(NEW)
        this.cut()
        assert this.installed.read_bytes() == this.old, "a version that was cut off is installed already"
        this.start()
        this.reports(NEW)
        until(lambda: this.status()["state"] == "healthy", 40, "the trial goes on after a power cut")
        this.stop()
        assert sorted(entry.name for entry in this.bin.iterdir()) == ["tico-runner", "tico-runner.previous"]
        assert (this.bin / "tico-runner.previous").read_bytes() == this.old
        assert not (this.state / "update-trial.json").exists()
        this.start()
        this.reports(NEW)
        this.stop()
        this.update("--rollback")
        this.start()
        this.reports(OLD)

    # A version that takes the whole computer down each time.
    with computer() as this:
        this.apply("9.9.3", script("9.9.3", SILENT), settles=60, limit=180)
        for count in (1, 2, 3):
            this.start()
            until(lambda: this.starts() == count, 20, "the new version starts")
            this.cut()
        this.start()
        this.undone("9.9.3", "3 times")
        assert this.starts() == 3


def operator_takes_it_back():
    with computer() as this:
        this.apply("9.9.4", script("9.9.4", SILENT), settles=60, limit=180)
        this.start()
        until(lambda: this.starts() == 1, 20, "the new version starts")
        assert this.update("--rollback")["applied"] is True
        this.undone("9.9.4", "operator")
        this.stop()
        this.apply("9.9.5", script("9.9.5", SILENT))
        assert this.update("--rollback")["applied"] is True
        this.start()
        this.undone("9.9.5", "operator")


def the_hub_names_a_version():
    """The runner follows its hub, tries what it got, undoes a bad one and leaves that alone. The next one is kept."""
    with computer() as this:
        def handed_over(target):
            assert this.process.wait(150) == 0
            assert this.status()["state"] == "updating" and this.status()["target"] == target, this.status()
            assert this.installed.read_bytes() == this.old and (this.state / "update-trial.json").exists()

        def left_alone(target):
            """Longer than the minute after which the runner looks at an update again."""
            time.sleep(70)
            assert this.process.poll() is None and this.status()["state"] == "rolled_back", this.status()
            said = this.hub.beats[-1]
            assert said["version"] == OLD and said["update"]["state"] == "rolled_back" and said["update"]["target"] == target, said
            assert this.installed.read_bytes() == this.old and not (this.state / "update-trial.json").exists()

        this.follow("9.9.1", script("9.9.1", CRASHES))
        this.start()
        handed_over("9.9.1")
        this.start()
        this.undone("9.9.1", "did not last")
        left_alone("9.9.1")
        assert this.starts() == 3, this.starts()

        # What was undone does not stop the runner from following the next one.
        this.follow(NEW, good(this.root))
        handed_over(NEW)
        this.start()
        this.reports(NEW)
        # One that is on trial has what the hub wants.
        until(lambda: this.hub.beats[-1].get("update", {}).get("state") == "idle", 90, "the new version is told of the hub's version")
        assert this.installed.read_bytes() == this.old
        until(lambda: this.status()["state"] == "healthy", 120, "the new version is kept")
        assert this.installed.read_bytes() != this.old and this.process.poll() is None
        this.stop()
        assert sorted(entry.name for entry in this.bin.iterdir()) == ["tico-runner", "tico-runner.previous"]

        # The operator's word holds against the hub's.
        this.update("--rollback")
        this.start()
        this.reports(OLD)
        until(lambda: "update" in this.hub.beats[-1], 90, "the hub hears of the way back")
        left_alone(NEW)
        this.stop()
        assert max(this.hub.updates) == 1, "a heartbeat tells of two updates"


def crash_is_told_after_the_undo():
    """The version that crashed is named, though the one before it does the telling."""
    with computer() as this:
        this.apply(NEW, good(this.root), settles=60, limit=180)
        this.hub.deaf = True
        this.start()
        for count in (1, 2, 3):
            until(lambda: this.hub.unheard and this.hub.unheard[-1]["version"] == NEW, 30, f"start {count} of the new version")
            victim = this.child()
            this.hub.unheard.clear()
            os.kill(victim, signal.SIGSEGV)
            until(lambda: this.child() != victim, 20, "its end")
            this.hub.unheard.clear()
        until(lambda: this.status()["state"] == "rolled_back", 30, "the undo")
        assert this.hub.crashes == []
        this.hub.deaf = False
        this.undone(NEW, "3 times", 90)
        until(lambda: this.hub.crashes, 90, "the report of the crash")
        time.sleep(3)
        assert this.hub.crashes == [dict(version=NEW, panics=[dict(file="", line=0)])], this.hub.crashes


def open_files_stay_as_given():
    """The version before raises its own limit, and the new one must not take that for the service's."""
    with computer() as this:
        this.apply("9.9.6", script("9.9.6", "ulimit -Sn >> \"$HOME/limits\"\n" + CRASHES))
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        resource.setrlimit(resource.RLIMIT_NOFILE, (256, hard))
        try:
            this.start()
        finally:
            resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
        this.undone("9.9.6", "did not last")
        assert (this.root / "limits").read_text().split() == ["256"] * 3, (this.root / "limits").read_text()


@contextmanager
def small_disk():
    """A computer whose registration lies on a disk of 64 MB."""
    with volume("trial-disk-", 64) as disk, computer(disk.path / "registration") as this:
        def fill(reserve=False):
            if not reserve:
                (this.state / "reserve").unlink(missing_ok=True)
            disk.fill()
        this.fill = fill
        this.drain = disk.drain
        yield this


# Waits for a sign before it does anything, so that the disk can fill up first.
GATED = "echo $$ >> \"$HOME/starts\"\nwhile [ ! -e \"$HOME/go\" ]; do sleep 0.1; done\n"


def full_disk_is_no_bad_version():
    """A new version that finds the disk full waits, starts itself afresh when there is room and is kept."""
    with small_disk() as this:
        good(this.root)
        this.apply("9.9.7", script("9.9.7", GATED + "exec \"$HOME/good\" \"$@\""))
        this.hub.down = True
        this.start()
        until(lambda: this.starts() == 1, 20, "the new version starts")
        this.fill()
        (this.root / "go").touch()
        until(lambda: "waiting for room" in this.said(), 30, "it waits for room")
        pid = this.child()
        this.hub.down = False
        # Three times as long as a silent version is given here.
        time.sleep(20)
        assert "was undone" not in this.said() and this.child() == pid, "a full disk counted against the new version"
        this.drain()
        this.reports(NEW, 60)
        assert "there is room again" in this.said() and this.child() == pid and this.starts() == 1
        assert not [beat for beat in this.hub.beats if beat["version"] == OLD]
        until(lambda: this.status()["state"] == "healthy", 90, "the new version is kept")
        assert this.installed.read_bytes() != this.old and this.hub.crashes == []


def full_disk_while_it_runs():
    """The disk fills up after the new version has opened its store and before the hub has heard of it."""
    with small_disk() as this:
        this.apply(NEW, good(this.root), limit=20)
        this.hub.deaf = True
        this.start()
        until(lambda: this.hub.unheard and this.hub.unheard[-1]["version"] == NEW, 30, "the new version runs")
        this.fill()
        this.hub.deaf = False
        time.sleep(35)
        assert "was undone" not in this.said(), "a full disk counted against the new version"
        this.drain()
        this.reports(NEW, 90)
        until(lambda: this.status()["state"] == "healthy", 100, "the new version is kept")


def ends_on_a_full_disk():
    """A version that ends for want of room is not tried again, and not counted, until there is room."""
    with small_disk() as this:
        this.apply("9.9.8", script("9.9.8", GATED + "exit 3"), settles=60, limit=180)
        # What the version before keeps for itself, and leaves when it stops.
        (this.state / "reserve").write_bytes(bytes(16 << 20))
        this.start()
        until(lambda: this.starts() == 1, 20, "the new version starts")
        this.fill(reserve=True)
        (this.root / "go").touch()
        until(lambda: "ended with 3" in this.said(), 20, "its end")
        time.sleep(8)
        assert this.starts() == 1 and "was undone" not in this.said(), "a full disk counted against the new version"
        this.reports(OLD)
        this.cut()
        this.drain()
        this.start()
        this.undone("9.9.8", "3 times")
        assert this.starts() == 4, this.starts()


def crash_on_a_full_disk():
    """The runner's own room holds the line that a crash leaves."""
    with small_disk() as this:
        this.start()
        this.reports(OLD)
        until(lambda: (this.state / "reserve").exists(), 20, "the room it keeps")
        this.fill(reserve=True)
        this.process.send_signal(signal.SIGSEGV)
        this.process.wait(20)
        assert (this.state / "crash.txt").read_text() == f"{OLD}\nsignal 11\n", (this.state / "crash.txt").read_text()
        this.start()
        this.drain()
        until(lambda: this.hub.crashes, 90, "the report of the crash")
        assert this.hub.crashes == [dict(version=OLD, panics=[dict(file="", line=0)])], this.hub.crashes


checks = [crashes_at_once, never_reaches_the_hub, offline_is_no_failure, power_cuts, operator_takes_it_back,
          the_hub_names_a_version, crash_is_told_after_the_undo, open_files_stay_as_given]
if MAC:
    print("a full disk is tried on Linux only")
else:
    checks += [full_disk_is_no_bad_version, full_disk_while_it_runs, ends_on_a_full_disk, crash_on_a_full_disk]
failed = 0
for check in checks:
    try:
        check()
        print("ok", check.__name__, flush=True)
    except Exception as error:
        failed = 1
        print("FAIL", check.__name__, repr(error), flush=True)
sys.exit(failed)
