"""The runner as a real service: installed, crashed, updated, rolled back and stopped.

    python3 tests/real_os_service.py RUNNER [TICO_SOURCE]

systemd's user manager on Linux and launchd on macOS load the definition that
`service install` writes. The releases come from loopback. The Rust runner gets
the same definition, because its own is written by Tico's Python code, and its
updates are not run here for the same reason."""
import gzip
import hashlib
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import subprocess
import threading
import time

from real_os import LINUX, alive, call, eventually, root_call, suite

OLD, NEW = b"0.5.4", b"0.5.5"
ASSET = "tico-runner-linux-x86_64.gz" if LINUX else "tico-runner-macos-arm64.gz"


class Service:
    """The one service of this machine, driven only through its own manager."""

    def __init__(self, bench, blood):
        self.bench, self.blood = bench, blood
        self.home = Path.home()
        self.installed = bench.root / "opt/tico-runner"
        self.installed.parent.mkdir()
        shutil.copy(bench.runner, self.installed)
        self.name = "tico-bot.service" if LINUX else "team.tico.tico-bot"
        self.file = self.home / (f".config/systemd/user/{self.name}" if LINUX else f"Library/LaunchAgents/{self.name}.plist")
        assert not self.file.exists(), f"{self.file} is somebody else's"
        self.log = bench.config.parent / "logs/tico-bot.log"
        user = {"HOME": str(self.home), "USER": os.environ["USER"], "LOGNAME": os.environ["USER"]}
        self.env = bench.environment(**user)

    def run(self, *words, check=True, **extra):
        return call(self.blood, "--config", self.bench.config, *words, check=check, env={**self.env, **extra}, limit=120)

    def install(self):
        done = self.run("service", "install", "--program", str(self.installed))
        assert self.file.stat().st_mode & 0o777 == 0o600 and self.installed.as_posix() in self.file.read_text()
        if self.bench.tico:
            self.extend(TICO_ROOT=self.bench.tico, TICO_RUNNER_PYTHON="/usr/bin/python3")
        # The operator's own step, exactly as it was printed.
        line = next(row for row in done.stdout.splitlines() if row.startswith("Load it with: "))
        self.shell(line.removeprefix("Load it with: "))

    def extend(self, **settings):
        rows = "".join(f'Environment="{key}={value}"\n' for key, value in settings.items())
        text = self.file.read_text()
        self.file.write_text(text.replace("[Service]\n", "[Service]\n" + rows))

    def shell(self, line, check=True):
        return call("/bin/bash", "-c", line, check=check, limit=200)

    def shown(self):
        if LINUX:
            rows = self.shell(f"systemctl --user show {self.name} -p MainPID -p NRestarts -p ActiveState -p Result").stdout
            return dict(row.split("=", 1) for row in rows.splitlines())
        rows = self.shell(f"launchctl print gui/$(id -u)/{self.name}", check=False).stdout
        found = {}
        for row in rows.splitlines():
            key, _, value = row.strip().partition(" = ")
            found.setdefault(key, value)
        return found

    def pid(self, not_this=0, limit=60):
        def found():
            pid = int(self.shown().get("MainPID" if LINUX else "pid") or 0)
            return pid if pid and pid != not_this and alive(pid) else 0
        return eventually(found, limit, "the service's process")

    def stop(self):
        self.shell(f"systemctl --user disable --now {self.name}" if LINUX else f"launchctl bootout gui/$(id -u)/{self.name}")

    def clear(self):
        self.shell(f"systemctl --user disable --now {self.name}; systemctl --user reset-failed {self.name}" if LINUX
                   else f"launchctl bootout gui/$(id -u)/{self.name}", check=False)
        self.file.unlink(missing_ok=True)
        if self.log.exists():
            print("      service log", self.log.read_text()[-3000:].replace("\n", "\n        "), flush=True)


def running(suite, blood, check, desired=None, **settings):
    """Runs one check with the service loaded, and leaves the machine without it."""
    with suite.bench() as bench:
        bench.desired = desired
        bench.config.write_text(json.dumps({**json.loads(bench.config.read_text()), **settings}))
        service = Service(bench, blood)
        try:
            service.install()
            bench.beat(90)
            return check(service, bench)
        finally:
            service.clear()


def lifecycle(suite):
    """Loaded as printed, started again after a crash without the old turn's processes, and stopped for good."""
    def check(service, bench):
        first = service.pid()
        bench.script("say", "echo fine\n")
        assert bench.ran("say")["out"] == "fine\n"
        bench.script("hang-here", "@/bin/stray @/pids/soft soft keep\n@/bin/stray @/pids/hard hard keep\nwhile :; do sleep 60; done\n")
        bench.send("hang-here")
        mine = [bench.pid("soft"), bench.pid("hard")]
        began = time.monotonic()
        os.kill(first, signal.SIGKILL)
        second = service.pid(first, 200)
        took = time.monotonic() - began
        print(f"       a new process after {took:.1f} s", service.shown() if LINUX else "", flush=True)
        bench.beat(60)
        assert bench.ran("say")["out"] == "fine\n"
        end = time.monotonic() + 30
        while any(map(alive, mine)) and time.monotonic() < end:
            time.sleep(.2)
        suite.expect(not any(map(alive, mine)), "a turn's processes outlive a killed service")
        assert 8 < took < 40, f"the service was away for {took:.0f} s after a crash"

        # A stop in the middle of a turn ends the turn, and nothing comes back.
        bench.script("hang-more", "@/bin/stray @/pids/more hard keep\nwhile :; do sleep 60; done\n")
        bench.send("hang-more")
        more = bench.pid("more")
        began = time.monotonic()
        service.stop()
        eventually(lambda: not alive(second), 60, "the runner to stop")
        print(f"       stopped after {time.monotonic() - began:.1f} s", flush=True)
        eventually(lambda: not alive(more), 10, "the stopped turn's process to end")
        assert time.monotonic() - began < 60, "stopping took a minute"
        beats = len(bench.beats)
        time.sleep(15)
        assert len(bench.beats) == beats and not service.shown().get("MainPID" if LINUX else "pid", "0").strip("0")
    return running(suite, suite.blood, check)


def release(folder, runner):
    """The same runner under another version, packed as a release."""
    binary = folder / "tico-runner-new"
    data = Path(runner).read_bytes()
    assert OLD in data
    binary.write_bytes(data.replace(OLD, NEW))
    binary.chmod(0o755)
    if not LINUX:
        call("codesign", "--force", "--sign", "-", binary)
    said = call(binary, "--version").stdout
    assert said.startswith(f"tico-runner {NEW.decode()} "), said
    return gzip.compress(binary.read_bytes(), 1)


@contextmanager
def published(served):
    """A release server on loopback with only these files."""
    class Releases(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            body = served.get(self.path)
            self.send_response(200 if body is not None else 404)
            self.send_header("Content-Length", str(len(body or b"")))
            self.end_headers()
            self.wfile.write(body or b"")

    server = HTTPServer(("127.0.0.1", 0), Releases)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


def following(suite):
    """The release that the hub names is proved during a turn and tried after it, and the next turn runs on it."""
    served = {}

    def check(service, bench):
        packed = release(bench.root / "opt", suite.runner)
        before, first = service.installed.read_bytes(), service.pid()

        def told():
            return bench.beats[-1].get("update", {}) if bench.beats else {}

        # A release that is not there yet stops nothing.
        eventually(lambda: told().get("state") == "failed", 120, "the word about a missing release")
        assert "cannot download the checksums" in told()["error"] and told()["target"] == NEW.decode(), told()
        bench.script("say", "echo fine\n")
        assert bench.ran("say")["out"] == "fine\n" and service.pid() == first

        base = f"/download/v{NEW.decode()}/"
        served[base + ASSET] = packed
        served[base + "tico-runner-SHA256SUMS"] = f"{hashlib.sha256(packed).hexdigest()}  {ASSET}\n".encode()
        bench.script("slow", "sleep 170\necho done\n")
        slow = bench.send("slow")
        bench.wait(lambda: slow in bench.started, 60, "the slow turn")
        eventually(lambda: told().get("state") == "waiting", 160, "the wait for the running turn")
        time.sleep(5)
        late = bench.send("say")
        time.sleep(10)
        assert any(turn["id"] == late for turn in bench.turns) and slow not in bench.completions, "new work began during the wait"
        assert service.installed.read_bytes() == before and service.pid() == first
        assert bench.ended(slow, 200)["outcome"] == "completed" and "done" in (bench.root / "journal/slow").read_text()
        second = service.pid(first, 120)
        eventually(lambda: bench.beats[-1]["version"] == NEW.decode(), 60, "the new version's heartbeat")
        assert bench.ended(late, 90)["outcome"] == "completed"
        # It took that turn while it was on trial, and is installed after a minute.
        eventually(lambda: json.loads((bench.state / "update-status.json").read_text())["state"] == "healthy", 120, "the end of the trial")
        assert service.installed.read_bytes() != before and Path(f"{service.installed}.previous").read_bytes() == before
        # It is the version that was asked for, so it stays.
        time.sleep(20)
        assert service.pid() == second and told().get("state") == "idle", told()
        service.stop()

    with published(served) as source:
        return running(suite, suite.blood, check, desired=dict(version=NEW.decode(), features=dict(runner_drain=True)),
                       releases=source)


def updating(suite):
    """A checked release replaces the running binary, its supervisor starts it, and a rollback brings the old one back."""
    served = {}

    def check(service, bench):
        packed = release(bench.root / "opt", suite.runner)
        base = f"/download/v{NEW.decode()}/"
        words = ("update", "--target", NEW.decode(), "--releases", source,
                 "--install", str(service.installed))
        before = service.installed.read_bytes()
        first = service.pid()
        assert bench.beats[-1]["version"] == OLD.decode()

        def refused(why, *more):
            done = service.run(*words, *more, check=False)
            assert done.returncode == 1 and why in done.stderr, (why, done)
            assert service.installed.read_bytes() == before and service.pid() == first
            assert sorted(path.name for path in service.installed.parent.iterdir()) == ["tico-runner", "tico-runner-new"]

        refused("cannot download the checksums", "--apply")
        served[base + "tico-runner-SHA256SUMS"] = f"{hashlib.sha256(packed).hexdigest()}  {ASSET}\n".encode()
        refused("cannot download", "--apply")
        served[base + ASSET] = packed[:-1000]
        refused("does not match its checksum", "--apply")
        # A good checksum on something that is no runner.
        served[base + ASSET] = gzip.compress(b"#!/bin/sh\necho tico-runner 9.9.9\n")
        served[base + "tico-runner-SHA256SUMS"] = f"{hashlib.sha256(served[base + ASSET]).hexdigest()}  {ASSET}\n".encode()
        refused("does not start as version", "--apply")

        served[base + ASSET] = packed
        served[base + "tico-runner-SHA256SUMS"] = f"{hashlib.sha256(packed).hexdigest()}  {ASSET}\n".encode()
        assert json.loads(service.run(*words).stdout)["applied"] is False
        assert service.installed.read_bytes() == before, "a dry run changed the binary"

        # The turn that runs while the binary is replaced ends in peace.
        bench.script("slow", "@/bin/stray @/pids/slow soft keep\nsleep 12\necho done\n")
        attempt = bench.send("slow", leave=True)
        left = bench.pid("slow")
        assert json.loads(service.run(*words, "--apply").stdout)["applied"] is True
        done = bench.ended(attempt, 60)
        assert done["outcome"] == "completed" and "slow ended with 0" in json.dumps(done), done
        second = service.pid(first, 90)
        eventually(lambda: bench.beats[-1]["version"] == NEW.decode(), 60, "the new version's heartbeat")
        # It is installed once it has reached the hub and lasted for a minute.
        assert service.installed.read_bytes() == before
        eventually(lambda: json.loads((bench.state / "update-status.json").read_text())["state"] == "healthy", 120, "the end of the trial")
        assert service.installed.read_bytes() != before
        assert Path(f"{service.installed}.previous").read_bytes() == before
        eventually(lambda: not alive(left), 60, "what the last turn of the old binary left")
        assert not (bench.state / "update-handoff.json").exists()
        assert bench.ran("slow", leave=True)["code"] == 0

        assert json.loads(service.run("update", "--rollback", "--install", str(service.installed)).stdout)["applied"] is True
        third = service.pid(second, 90)
        eventually(lambda: bench.beats[-1]["version"] == OLD.decode(), 60, "the old version's heartbeat")
        assert service.installed.read_bytes() == before and third != second
        if LINUX:
            assert service.shown()["Result"] == "success", service.shown()
        # A version that is pinned stays, whatever an operator's script asks.
        assert "pinned" in service.run(*words, "--apply", check=False, TICO_RUNNER_PINNED="1").stderr
        service.stop()

    with published(served) as source:
        return running(suite, suite.blood, check)


if __name__ == "__main__":
    if LINUX:
        root_call("loginctl", "enable-linger", str(os.getuid()))
        os.environ.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
        eventually(lambda: subprocess.run(["systemctl", "--user", "is-system-running"], capture_output=True,
                                          text=True).stdout.strip() in ("running", "degraded"), 60, "the user's systemd")
    else:
        assert platform.machine() == "arm64"
    this = suite()
    this.blood = Path(os.environ["BLOOD_RUNNER"]).resolve()
    this.run(*([lifecycle] if this.rust else [lifecycle, updating, following]))
