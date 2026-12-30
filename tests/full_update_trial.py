"""A new version is on trial until it has reached the hub. One that crashes, stays
silent or is cut off by a power failure is undone by the version before it, and a
computer that is only offline keeps both and goes on waiting. Every home, hub and release is synthetic."""
from contextlib import contextmanager
import gzip
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import platform
import signal
import subprocess
import sys
import tempfile
import threading
import time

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
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        server, status = self.server, 200
        if self.path.startswith("/release/"):
            data = server.files.get(self.path)
            status, data = (404, b"") if data is None else (200, data)
        elif server.down:
            status, data = 503, b"{}"
        else:
            route = self.path[8:]
            if route == "runners/heartbeat":
                server.beats.append(body)
            known = route.split("?")[0] in ("runners/heartbeat", "runners/desired")
            answer = [] if route == "runners/assignments" else {}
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
    def __init__(self, root, hub):
        self.root, self.hub = root, hub
        folder = root / "registration"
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

    def apply(self, version, body, settles=2, limit=6):
        packed = gzip.compress(body, 1)
        base = f"/release/download/v{version}/"
        self.hub.files = {base + ASSET: packed,
                          base + "tico-runner-SHA256SUMS": f"{hashlib.sha256(packed).hexdigest()}  {ASSET}\n".encode()}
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
def computer():
    hub = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    hub.beats, hub.files, hub.down = [], {}, False
    hub.url = f"http://127.0.0.1:{hub.server_port}"
    threading.Thread(target=hub.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    with tempfile.TemporaryDirectory(prefix="runner-trial-", ignore_cleanup_errors=True) as scratch:
        this = Computer(Path(scratch).resolve(), hub)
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
        this.apply(NEW, good(this.root))
        this.hub.down = True
        this.start()
        time.sleep(20)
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


failed = 0
for check in (crashes_at_once, never_reaches_the_hub, offline_is_no_failure, power_cuts, operator_takes_it_back):
    try:
        check()
        print("ok", check.__name__, flush=True)
    except Exception as error:
        failed = 1
        print("FAIL", check.__name__, repr(error), flush=True)
sys.exit(failed)
